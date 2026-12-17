#!/usr/bin/env python3
"""Reel daily check.

Finds movies and TV shows that have newly appeared on your streaming services
(in each of your countries), looks up their IMDb rating via OMDb, and when a
title is rated MIN_IMDB or higher it sends a push notification through ntfy and
adds it to data/new.json, which the Reel app shows under "New for you".

The first run in each country only records what is already there, so you are
not flooded with the whole catalogue. Notifications start from the second run.

Settings come from environment variables (GitHub secrets / workflow env):
  TMDB_KEY     TMDB API key or read access token (required)
  OMDB_KEY     OMDb API key (required)
  NTFY_TOPIC   your private ntfy topic name (no notifications if empty)
  APP_URL      your Reel web address, so tapping a notification opens the title
  REGIONS      default US,GB,AU,IS
  SERVICES     default netflix,disney,max,prime,appletv
  MIN_IMDB     default 6.8
  MIN_VOTES    default 300 (IMDb votes needed before a rating counts)
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(ROOT, "state", "state.json"))
FEED_FILE = os.path.join(DATA, "new.json")

TMDB_KEY = os.environ.get("TMDB_KEY", "").strip()
OMDB_KEY = os.environ.get("OMDB_KEY", "").strip()
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
APP_URL = os.environ.get("APP_URL", "").strip()
REGIONS = [r.strip().upper() for r in os.environ.get("REGIONS", "US,GB,AU,IS").split(",") if r.strip()]
WANTED = [s.strip().lower() for s in os.environ.get("SERVICES", "netflix,disney,max,prime,appletv").split(",") if s.strip()]
MIN_IMDB = float(os.environ.get("MIN_IMDB") or 6.8)
MIN_VOTES = int(os.environ.get("MIN_VOTES") or 300)
MAX_PAGES = int(os.environ.get("MAX_PAGES") or 80)      # catalogue crawl depth per country & type
RECENT_PAGES = int(os.environ.get("RECENT_PAGES") or 15)
PENDING_DAYS = 45      # keep re-checking a new title's rating for this long
OMDB_BUDGET = 700      # OMDb free tier allows 1,000 calls a day
FEED_MAX = 150
API = os.environ.get("TMDB_API", "https://api.themoviedb.org/3")
OMDB_API = os.environ.get("OMDB_API", "https://www.omdbapi.com/")

SERVICES = {
    "netflix": ("Netflix", {8, 1796}, {"netflix", "netflix basic with ads", "netflix standard with ads"}),
    "disney": ("Disney+", {337}, {"disney plus", "disney+"}),
    "max": ("Max", {1899, 384}, {"max", "hbo max"}),
    "prime": ("Prime Video", {9, 119, 2100}, {"amazon prime video", "amazon prime video with ads", "prime video"}),
    "appletv": ("Apple TV+", {350}, {"apple tv plus", "apple tv+"}),
}
REGION_NAMES = {"US": "USA", "GB": "UK", "AU": "Australia", "IS": "Iceland"}

TODAY = dt.datetime.now(dt.timezone.utc).date()


def log(*a):
    print(*a, flush=True)


def http_json(url, headers=None, data=None, tries=4):
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                time.sleep(2 * (i + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if i < tries - 1:
                time.sleep(2 * (i + 1))
                continue
            raise


def tmdb(path, **params):
    headers = {"accept": "application/json"}
    if len(TMDB_KEY) > 40:
        headers["Authorization"] = "Bearer " + TMDB_KEY
    else:
        params["api_key"] = TMDB_KEY
    return http_json(API + path + "?" + urllib.parse.urlencode(params), headers)


def service_of(pid, name):
    n = (name or "").lower().strip()
    for sid, (_, ids, names) in SERVICES.items():
        if pid in ids or n in names:
            return sid
    return None


def provider_ids(region):
    ids = set()
    for t in ("movie", "tv"):
        for p in tmdb(f"/watch/providers/{t}", watch_region=region).get("results", []):
            if service_of(p["provider_id"], p["provider_name"]) in WANTED:
                ids.add(p["provider_id"])
    return ids


def crawl(region, mtype, ids):
    """Every title (movie or tv) on your services in one country, as {key: info}."""
    out = {}
    base = {
        "watch_region": region,
        "with_watch_providers": "|".join(str(i) for i in sorted(ids)),
        "with_watch_monetization_types": "flatrate|ads|free",
        "include_adult": "false",
        "sort_by": "popularity.desc",
    }
    date_field = "primary_release_date" if mtype == "movie" else "first_air_date"
    passes = [
        (dict(base, **{"vote_count.gte": 15, "vote_average.gte": 5.5}), MAX_PAGES),
        (dict(base, **{date_field + ".gte": str(TODAY - dt.timedelta(days=150))}), RECENT_PAGES),
    ]

    def add(results):
        for r in results:
            k = ("m" if mtype == "movie" else "t") + str(r["id"])
            out[k] = {
                "type": mtype,
                "id": r["id"],
                "title": r.get("title") or r.get("name") or "",
                "year": (r.get("release_date") or r.get("first_air_date") or "")[:4],
                "poster": r.get("poster_path") or "",
            }

    for params, maxp in passes:
        first = tmdb(f"/discover/{mtype}", page=1, **params)
        add(first.get("results", []))
        pages = min(first.get("total_pages", 1), maxp, 500)
        with ThreadPoolExecutor(6) as ex:
            for res in ex.map(lambda p: tmdb(f"/discover/{mtype}", page=p, **params).get("results", []), range(2, pages + 1)):
                add(res)
    return out


class Omdb:
    def __init__(self):
        self.calls = 0
        self.dead = not OMDB_KEY

    def get(self, imdb_id):
        if self.dead or self.calls >= OMDB_BUDGET:
            return None
        self.calls += 1
        try:
            d = http_json(OMDB_API + "?" + urllib.parse.urlencode({"i": imdb_id, "apikey": OMDB_KEY}))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                log("OMDb refused the key or the daily limit is reached; stopping OMDb lookups for today.")
                self.dead = True
            return None
        except Exception as e:  # network trouble: try again tomorrow
            log("OMDb error:", e)
            return None
        if d.get("Response") == "False":
            if "limit" in (d.get("Error") or "").lower() or "invalid api key" in (d.get("Error") or "").lower():
                log("OMDb:", d.get("Error"))
                self.dead = True
            return None
        na = lambda v: None if v in (None, "N/A", "") else v
        rt = next((x["Value"] for x in d.get("Ratings", []) if x.get("Source") == "Rotten Tomatoes"), None)
        try:
            votes = int((na(d.get("imdbVotes")) or "0").replace(",", ""))
        except ValueError:
            votes = 0
        r = na(d.get("imdbRating"))
        return {"imdb": float(r) if r else None, "votes": votes, "rt": rt}


def notify(item):
    if not NTFY_TOPIC:
        return
    where = {}
    for w in item["where"]:
        where.setdefault(w["service"], []).append(REGION_NAMES.get(w["region"], w["region"]))
    msg = f"IMDb {item['imdb']}" + (f" · RT {item['rt']}" if item.get("rt") else "")
    msg += "\n" + " · ".join(f"{s} ({', '.join(r)})" for s, r in where.items())
    kind = "Movie" if item["type"] == "movie" else "TV series"
    click = (APP_URL.split("#")[0] + f"#{item['type']}-{item['id']}") if APP_URL else f"https://www.imdb.com/title/{item['imdb_id']}/"
    body = {
        "topic": NTFY_TOPIC,
        "title": f"New: {item['title']} ({item['year'] or kind})",
        "message": msg,
        "click": click,
        "tags": ["clapper" if item["type"] == "movie" else "tv"],
    }
    if item.get("poster"):
        body["attach"] = "https://image.tmdb.org/t/p/w342" + item["poster"]
    try:
        http_json(NTFY_SERVER, {"Content-Type": "application/json"}, json.dumps(body).encode("utf-8"), tries=2)
    except Exception as e:
        log("ntfy error:", e)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def main():
    if not TMDB_KEY:
        sys.exit("TMDB_KEY is missing. Add it under Settings → Secrets and variables → Actions.")
    state = load(STATE_FILE, {})
    known = {r: set(v) for r, v in state.get("known", {}).items()}
    pending = state.get("pending", {})
    notified = state.get("notified", {})
    feed = load(FEED_FILE, {})
    feed_items = feed.get("items", []) if isinstance(feed, dict) else []

    # 1. Find titles that are new in each country
    for region in REGIONS:
        try:
            ids = provider_ids(region)
            if not ids:
                log(f"{region}: none of your services found here, skipping")
                continue
            now = {}
            for mtype in ("movie", "tv"):
                now.update(crawl(region, mtype, ids))
        except Exception as e:
            log(f"{region}: check failed ({e}); will try again next run")
            continue
        seen_before = known.get(region)
        if seen_before is None:
            known[region] = set(now)
            log(f"{region}: first run, recorded {len(now)} titles already on your services")
            continue
        fresh = [k for k in now if k not in seen_before]
        seen_before.update(now)
        log(f"{region}: {len(now)} titles, {len(fresh)} new")
        for k in fresh:
            if k in notified:
                continue
            p = pending.setdefault(k, dict(now[k], regions=[], first=str(TODAY), checked=None))
            if region not in p["regions"]:
                p["regions"].append(region)

    # 2. Check ratings of new titles; notify the good ones
    om = Omdb()
    sent = []
    order = sorted(pending.items(), key=lambda kv: kv[1].get("checked") or "")
    for k, p in order:
        age = (TODAY - dt.date.fromisoformat(p["first"])).days
        if age > PENDING_DAYS:
            pending.pop(k, None)
            continue
        if p.get("checked") and (TODAY - dt.date.fromisoformat(p["checked"])).days < 2:
            continue
        if om.dead or om.calls >= OMDB_BUDGET:
            break
        try:
            d = tmdb(f"/{p['type']}/{p['id']}", append_to_response="external_ids,watch/providers")
        except Exception as e:
            log("TMDB detail error", k, e)
            continue
        imdb_id = d.get("imdb_id") or (d.get("external_ids") or {}).get("imdb_id")
        provs = (d.get("watch/providers") or {}).get("results", {})
        where = []
        for region in p["regions"]:
            rp = provs.get(region, {})
            names = set()
            for s in rp.get("flatrate", []) + rp.get("ads", []) + rp.get("free", []):
                sid = service_of(s["provider_id"], s["provider_name"])
                if sid in WANTED:
                    names.add(SERVICES[sid][0])
            where += [{"region": region, "service": n} for n in sorted(names)]
        p["checked"] = str(TODAY)
        if not where:
            continue
        if not imdb_id:
            continue
        r = om.get(imdb_id)
        if not r or r["imdb"] is None or r["votes"] < MIN_VOTES:
            continue
        if r["imdb"] < MIN_IMDB:
            if r["votes"] >= 5000:  # settled rating, stop checking
                pending.pop(k, None)
            continue
        item = {
            "type": p["type"], "id": p["id"], "title": d.get("title") or d.get("name") or p["title"],
            "year": p["year"], "poster": d.get("poster_path") or p["poster"], "imdb": f"{r['imdb']:.1f}",
            "votes": r["votes"], "rt": r["rt"], "imdb_id": imdb_id, "where": where, "found": str(TODAY),
        }
        sent.append(item)
        notified[k] = str(TODAY)
        pending.pop(k, None)

    sent.sort(key=lambda x: -float(x["imdb"]))
    for i, item in enumerate(sent):
        if i < 8:
            notify(item)
    if len(sent) > 8 and NTFY_TOPIC:
        rest = sent[8:]
        try:
            http_json(NTFY_SERVER, {"Content-Type": "application/json"}, json.dumps({
                "topic": NTFY_TOPIC,
                "title": f"…and {len(rest)} more new titles rated {MIN_IMDB}+",
                "message": ", ".join(x["title"] for x in rest[:15]) + ("…" if len(rest) > 15 else ""),
                "tags": ["popcorn"],
                **({"click": APP_URL.split("#")[0] + "#new"} if APP_URL else {}),
            }).encode("utf-8"), tries=2)
        except Exception as e:
            log("ntfy error:", e)
    log(f"OMDb lookups: {om.calls}. New titles rated {MIN_IMDB}+: {len(sent)}. Still waiting on ratings: {len(pending)}")

    # 3. Save
    state = {"known": {r: sorted(v) for r, v in known.items()}, "pending": pending, "notified": notified}
    dump(STATE_FILE, state)
    new_feed = {"updated": str(TODAY), "min": MIN_IMDB, "items": (sent + [x for x in feed_items if f"{x['type'][0]}{x['id']}" not in {f"{s['type'][0]}{s['id']}" for s in sent}])[:FEED_MAX]}
    dump(FEED_FILE, new_feed)


if __name__ == "__main__":
    main()
