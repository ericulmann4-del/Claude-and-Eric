# Grok Bot Web App — Deploy Guide (Plan B)

The web app is a static PWA. It reads JSON written by the desk into a secret folder.
No server-side code is required on the host.

## Files
```
web/
  index.html
  app.js
  app.css
  chart.js
  sw.js
  manifest.json
  icons/
```

## Secret data path
The desk writes state to:
```
data/<DATA_PATH>/state.json
data/<DATA_PATH>/coin/<mint>.json
```
`DATA_PATH` and `APP_TOKEN` are in the desk’s `.env`.

## Netlify deploy (recommended)

1. Create a new site on Netlify.
2. Drag-and-drop the `web/` folder (or connect a git repo that contains it).
3. Netlify will use the included `netlify.toml` and `_redirects`.
4. After the first deploy, upload or sync the secret data folder so it is available at:
   ```
   https://your-site.netlify.app/d/<DATA_PATH>/state.json
   ```
   (You can use Netlify’s large media / external storage + a rewrite, or simply
   place the JSON files inside the published folder under `/d/<DATA_PATH>/`.)
5. Open on iPhone:
   ```
   https://your-site.netlify.app/#t=<APP_TOKEN>&d=<DATA_PATH>
   ```
6. Add to Home Screen.

The app reads `DATA_PATH` from the `#d=` fragment (or localStorage) and expects
JSON at `/d/<DATA_PATH>/state.json`.

### Continuous updates
The desk must keep writing fresh JSON. Options:
- Run the desk on a VPS and rsync/scp the data folder to Netlify (via the API or a build hook).
- Or host the JSON on any public URL and change `BASE` in `app.js`.

## Other hosts
- Cloudflare Pages
- Vercel (static)
- Any VPS with nginx / Caddy

## Security
- Never put `TYPESAFE_API_KEY`, `TG_TOKEN`, or `VAPID_PRIVATE_KEY` in the web files.
- `APP_TOKEN` is only in the `#t=` fragment.
- Paths without the correct `DATA_PATH` should return 404.

## Quick local test
```bash
cd desk
python3 -m http.server 8080
# then open http://localhost:8080/web/#t=YOUR_APP_TOKEN
```
(The JSON writer must be running and the data folder must be accessible.)
