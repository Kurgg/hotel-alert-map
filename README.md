# Hotel Alert Map

A Flask-based hotel price scanner UI that uses SerpApi's Google Hotels engine, OpenStreetMap/Leaflet for area selection, and optional email/webhook alerts.

## Features

- Search hotels by text query with SerpApi
- Draw a rectangle on the map and post-filter hotel GPS coordinates into that area
- Filter by nightly price range
- Save persistent watches in SQLite
- Background polling loop for new matches and price drops
- Browser notifications, optional SMTP email, optional webhook notifications

## Quick start

1. Create and activate a virtual environment.
2. Install dependencies.
3. Copy `.env.example` to `.env`.
4. Put your `SERPAPI_API_KEY` into `.env`.
5. Run `python app.py`.
6. Open `http://127.0.0.1:5000`.

## Commands

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
python app.py
```

## Environment variables

- `SERPAPI_API_KEY` - required
- `APP_HOST`, `APP_PORT` - optional Flask binding
- `POLL_LOOP_SECONDS` - fallback server polling cadence
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` - optional email notifications
- `DEFAULT_WEBHOOK_URL` - optional webhook URL
- `APP_CONTACT_EMAIL` - optional contact string for the geocoder User-Agent

## Important notes

- The selected rectangle is used as a **post-filter** on returned hotel coordinates.
- The app stores watches and seen prices in `watcher.db`.
- For production, put the Flask app behind Gunicorn or another WSGI server.
- For heavier usage, replace public Nominatim geocoding with your own proxy or commercial/self-hosted geocoder.


## Docker

Build and run locally:

```bash
docker build -t hotel-alert-map .
docker run --rm -p 8080:8080 --env-file .env -v $(pwd)/data:/data -e DB_PATH=/data/watcher.db hotel-alert-map
```

## Railway deployment

- Push the project to GitHub.
- Create a Railway project from the repo.
- Add a volume mounted at `/data`.
- Set `DB_PATH=/data/watcher.db`.
- Set `SERPAPI_API_KEY` and any email/webhook variables.
- Keep one web replica / one Gunicorn worker so the built-in watcher runs only once.

## Optional separate worker mode

If you want the polling loop isolated from the web server, set `RUN_WATCHER=0` on the web service and run `python worker.py` in a separate service that shares the same database path.
