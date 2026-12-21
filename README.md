# Reel: your movie & TV app

An iPhone web app for looking up any movie or show, checking its ratings (IMDb, Rotten Tomatoes, Metacritic and TMDB) and seeing where to stream it in the USA, UK, Australia and Iceland. You can mark titles as seen, rate them 1–10, write notes and keep a watchlist. You can also filter by genre, rating, year, actor or director, and share a link to a title or to the app. A daily check notifies you when a title rated 6.8+ on IMDb shows up on Netflix, Disney+, Max, Prime Video or Apple TV+.

## What's in this folder

| File | What it does |
|---|---|
| `index.html`, `manifest.json`, `icons/` | The app itself |
| `data/new.json` | The "New for you" list. The daily check fills it in. |
| `notifier/check.py` | The daily check |
| `notifier/daily-check.yml` | Runs that check every day on GitHub |

## One-time setup (about 10 minutes)

1. **TMDB key (free).** Create an account at themoviedb.org, then go to Settings → API and request a key (choose *Developer*, personal use). Copy the **API Key**.
2. **OMDb key (free).** At omdbapi.com/apikey.aspx choose *FREE (1,000 daily)*, then click the activation link in the email they send you. Copy the key.
3. **Put the app online.** Sign up at github.com, then click **New repository**, name it `reel`, choose **Public** and create it. Click *uploading an existing file* and drag in everything **inside** this folder (not the folder itself). Commit.
4. **Turn on hosting.** In the repository, go to Settings → Pages → *Deploy from a branch* → `main` / `(root)` → Save. A minute later the app is live at `https://YOUR-USERNAME.github.io/reel/`.
5. **Notifications app.** Install **ntfy** from the App Store and allow notifications. Tap **+** and subscribe to a topic name nobody could guess, like `reel-anna-7q4k9z`. Anyone who knows the name can read the topic, so keep it private.
6. **Secrets.** In the repository, go to Settings → Secrets and variables → Actions → *New repository secret* and add four secrets:
   - `TMDB_KEY`: your TMDB key
   - `OMDB_KEY`: your OMDb key
   - `NTFY_TOPIC`: your topic name from step 5
   - `APP_URL`: your app's address from step 4
7. **Daily check.** In the repository, click Add file → *Create new file*. Name it exactly `.github/workflows/daily-check.yml`, paste in everything from `notifier/daily-check.yml` and commit. Then open the **Actions** tab → *Daily new-title check* → **Run workflow**.
   The first run only records what's already on your services, so you don't get a notification for every title. From the next day on, you'll be notified about new arrivals.
8. **Add it to your iPhone.** Open your app address in **Safari**, tap Share → **Add to Home Screen**. Open Reel, go to **Settings**, paste both keys and tap Save.

## Good to know

- Your seen list and ratings are stored on your phone. Use **Settings → Save backup file** now and then.
- Your keys never go into the repository. They're kept only in GitHub Secrets and on your phone.
- A title counts once it has at least 300 IMDb votes. Very new titles are re-checked every two days for up to 45 days, so a notification may come a few days after a title arrives.
- To change the rating limit, countries or services, edit `MIN_IMDB`, `REGIONS` or `SERVICES` in `.github/workflows/daily-check.yml`.
- If GitHub ever pauses the daily check (it can do that after long inactivity), re-enable it from the Actions tab.

This product uses the TMDB API but is not endorsed or certified by TMDB. Streaming data comes from JustWatch via TMDB, and IMDb and Rotten Tomatoes scores come via OMDb.
