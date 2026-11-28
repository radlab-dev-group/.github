**Radar Informacji**

A reader-friendly web application for browsing daily news summaries. Data is fetched from the RADLAB backend via an internal API.

The UI is a single-column "daily edition" layout designed for reading: a masthead with the date and a one-sentence
summary of the day, a mood bar (share of positive / neutral / negative coverage), a two-tier table of contents
(the few most-covered topics as a numbered list, the remaining ~30 as compact collapsible chips), and each topic
rendered as an article with comfortable typography. Sources (grouped by site), related days and technical details
are collapsed under each article so they don't distract from the text. Dark mode, bookmarks, search and a
sentiment filter are available.

## Structure

```
radar/
├── app.py              # Main Flask application (API + pages)
├── run.sh              # Startup script
├── requirements.txt    # Python dependencies
├── cache/              # Runtime cache of daily editions (gzip, safe to delete)
├── config/
│   └── config.json     # Backend API configuration
├── templates/
│   ├── base.html       # Base template (navigation, footer)
│   ├── index.html      # Home page (date selector)
│   ├── date.html       # Page dedicated to a specific date
│   └── algorithm.html  # Technical algorithm description
└── static/
    ├── css/
    │   └── style.css   # Reader-edition CSS (light + dark theme)
    └── js/
        └── app.js      # Front‑end logic (API calls, rendering)
```

## Running the Application

```shell script
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure the API (optional)
# Edit config/config.json – by default it points to:
#   host: http://192.168.100.79:8567
#   endpoint: api/public/articles_summary_of_day

# 3. Start the app
./run.sh

# Or run directly:
python3 -m flask --app app run --port 5100
```

## Configuration

In `config/config.json`:

```json
{
  "news_browser": {
    "host": "http://192.168.100.79:8567",
    "endpoint": "api/public/articles_summary_of_day"
  }
}
```

## Environment Variables

| Variable               | Default       | Description                                          |
|------|-----------------|----|------------------------------------------------------|
| `PORT`                 | `5100`        | Flask server port                                    |
| `FLASK_DEBUG`          | `0`           | Debug mode flag (uses the Flask dev server)          |
| `CONFIG_PATH`          | path          | Path to the configuration file                       |
| `RADAR_CACHE_DIR`      | `cache/`      | Directory with cached daily editions                 |
| `RADAR_CACHE_TTL_DAYS` | `7`           | How long archived (immutable) editions are cached    |
| `RADAR_CACHE_FRESH_TTL`| `900`         | TTL in seconds for yesterday/today (seconds)         |
| `RADAR_CACHE_EMPTY_TTL`| `600`         | Retry interval for a day without an edition (seconds)|
| `RADAR_READ_TIMEOUT`   | `60`          | Backend read timeout (seconds)                       |
| `RADAR_CONNECT_TIMEOUT`| `5`           | Backend connect timeout (seconds)                    |
| `RADAR_GZIP_MIN_BYTES` | `1024`        | Responses above this size are gzipped                |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` | `4` / `8` / `120` | Gunicorn sizing (see `run.sh`) |

`GUNICORN_TIMEOUT` has to stay larger than `RADAR_READ_TIMEOUT`, otherwise
Gunicorn kills a worker that is still legitimately waiting for the backend.

## Performance & Caching

A daily edition is generated once, so re-fetching it from the backend on every
visit is what made a day load slowly. `app.py` now serves editions from a cache:

- **Two-level cache** — LRU in the worker process plus gzip-compressed JSON files
  in `cache/` (survives restarts and is shared by all Gunicorn workers).
- **Smart TTLs** — archived editions are immutable and cached for
  `RADAR_CACHE_TTL_DAYS`; yesterday/today may still be rewritten by the generator,
  so they use `RADAR_CACHE_FRESH_TTL` and are refreshed in the background
  (revalidate-on-hit: the reader never waits for the backend). A day without an
  edition is retried after `RADAR_CACHE_EMPTY_TTL`.
- **Single-flight** — parallel requests for the same day trigger exactly one
  backend call; the others wait for it.
- **Warm-up** — opening `/` or `/date/<date>` already primes the cache for the
  `/api/summary` call the browser makes right after.
- **Transport** — one reused `requests.Session` (keep-alive + connection pool),
  gzip for large responses, `ETag` + `Cache-Control`, so reloads and repeat visits
  cost a cheap `304` instead of re-sending the whole edition. Static assets are
  versioned (`?v=`) and cached for a year; HTML revalidates with an ETag.

Clear the cache by deleting files in `cache/` (a removed file invalidates the
in-process copy too). Useful response headers for checking behaviour:
`X-Summary-Cache: hit|miss`, `X-Response-Time-Ms`, `ETag`, `Content-Encoding`,
and `/api/status` reports the cache directory and the cached dates.

## Page Routes

| Endpoint                        | Description                                 |
|------                            |----|
| `/`                             | Home page — date selector                  |
| `/date/YYYY-MM-DD`              | Page dedicated to a specific date          |
| `/algorithm`                    | Technical algorithm description            |

## Internal API

| Endpoint                           | Description                                          |
|------                               |----|
| `GET /api/status`                  | Service status and cache info                       |
| `GET /api/dates`                   | Available dates with summaries (both days in parallel)|
| `GET /api/summary?date=YYYY-MM-DD` | Retrieve the news summary for a given date           |

All API responses support `ETag`/`If-None-Match` and gzip compression.

## RADLAB Backend

The application communicates with the RADLAB backend through the endpoint:

```
{host}/{endpoint}
```

with the query parameter `date` (ISO format).

The response contains a list of summaries (`summaries`), each consisting of:

- `info` – metadata (clustering method, generation date)
- `clusters` – list of topics, each with:
    - `label_str` – topic title
    - `article_text` – summary text
    - `stats` – statistics (number of articles, polarity)
    - `news_urls` – list of source URLs
    - `similarity` – similar days
