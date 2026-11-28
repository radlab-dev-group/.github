"""
Radar Informacji — Przeglądarka informacji
Flask application that serves as a bridge to the external news aggregation API.

Komunikacja z backendem RADLAB jest zgodna z implementacją z official/
— używa `data=` (form-encoded body) w GET, a nie `params=` (query string).
Odpowiedź backendu ma strukturę:
    {"status": true, "body": {"summaries": [...], ...}}

Wydajność: wydanie dnia jest generowane raz, więc każde zapytanie obsługujemy
z cache (pamięć procesu + plik gzip na dysku) zamiast z nowego wywołania
backendu. Backend odpytujemy pojedynczo na datę (single-flight), odpowiedzi
mają ETag i są pakowane gzipem, więc odświeżenie strony nie przesyła
ponownie megabajtów JSON.
"""

import datetime
import gzip
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import (
    Flask,
    Response,
    abort,
    g,
    render_template,
    request,
)

# ===================== App & Config =====================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("CONFIG_PATH") or os.path.join(BASE_DIR, "config", "config.json")

app = Flask(__name__, template_folder="templates", static_folder="static")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("radar-informacji")


def load_config(path: str | None = None) -> dict:
    """Load the API configuration JSON."""
    cfg_path = path or CONFIG_PATH
    with open(cfg_path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def build_api_config(path: str | None = None) -> dict:
    """Return a normalised api_config dict (host + endpoint + full_url)."""
    cfg = load_config(path)
    nb = cfg["news_browser"]
    host = nb["host"].rstrip("/")
    ep = nb["endpoint"].lstrip("/")
    full_url = f"{host}/{ep}"
    return {"host": host, "endpoint": ep, "url": full_url}


api_config = build_api_config()


# ===================== Ustawienia wydajności =====================


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


# Timeout backendu to para (nawiązanie połączenia, odczyt) — brak padania
# na wieszającym się hoście przez pełny minutowy limit.
BACKEND_TIMEOUT = (_env_int("RADAR_CONNECT_TIMEOUT", 5), _env_int("RADAR_READ_TIMEOUT", 60))
# Wydania archiwalne są niezmienne — tyle dni trzymamy w cache.
CACHE_TTL_DAYS = max(1, _env_int("RADAR_CACHE_TTL_DAYS", 7))
# Wczoraj/dziś potrafią zostać nadpisane przez generator — krótki TTL.
CACHE_FRESH_TTL = max(30, _env_int("RADAR_CACHE_FRESH_TTL", 900))
# Dzień bez wydania odpytujemy częściej (generator rusza dopiero rano).
CACHE_EMPTY_TTL = max(30, _env_int("RADAR_CACHE_EMPTY_TTL", 600))
CACHE_DIR = os.environ.get("RADAR_CACHE_DIR") or os.path.join(BASE_DIR, "cache")
GZIP_MIN_BYTES = max(0, _env_int("RADAR_GZIP_MIN_BYTES", 1024))
GZIP_LEVEL = min(9, max(1, _env_int("RADAR_GZIP_LEVEL", 6)))

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SummaryCache:
    """Cache wydań dnia: LRU w pamięci procesu + pliki gzip na dysku.

    Wydanie archiwalne jest niezmienne, więc trafia do cache na CACHE_TTL_DAYS.
    Wydanie „świeże” (wczoraj i dziś) oraz wydanie puste mają krótki TTL i są
    odświeżane w tle (revalidate-on-hit), dzięki czemu odpowiedź nigdy nie
    czeka na backend.
    """

    def __init__(
        self,
        directory: str,
        ttl_days: int = CACHE_TTL_DAYS,
        fresh_ttl: int = CACHE_FRESH_TTL,
        empty_ttl: int = CACHE_EMPTY_TTL,
        max_memory_entries: int = 7,
    ):
        self.directory = directory
        self.ttl_days = ttl_days
        self.fresh_ttl = fresh_ttl
        self.empty_ttl = empty_ttl
        self.max_memory_entries = max_memory_entries
        self._mem: dict[str, dict] = {}
        self._mem_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._warming: set[str] = set()
        self._state_guard = threading.Lock()
        os.makedirs(self.directory, exist_ok=True)
        self.purge_expired()

    # ---------- TTL ----------

    @staticmethod
    def is_mutable(iso_date: str) -> bool:
        """Wczoraj i dziś generator jeszcze może nadpisać."""
        today = datetime.date.today()
        return iso_date >= (today - datetime.timedelta(days=1)).isoformat()

    def ttl_for(self, iso_date: str, has_data: bool = True) -> int:
        if not has_data:
            return self.empty_ttl
        return self.fresh_ttl if self.is_mutable(iso_date) else self.ttl_days * 86400

    # ---------- pliki ----------

    def _path(self, iso_date: str) -> str:
        return os.path.join(self.directory, f"{iso_date}.json.gz")

    def _load_file(self, iso_date: str) -> dict | None:
        try:
            with gzip.open(self._path(iso_date), "rt", encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, EOFError, zlib.error, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(entry, dict) or "summaries" not in entry:
            return None
        return entry

    def _store_file(self, iso_date: str, entry: dict) -> None:
        fd, tmp_path = tempfile.mkstemp(dir=self.directory, prefix=".tmp-", suffix=".gz")
        os.close(fd)
        try:
            with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=GZIP_LEVEL) as fh:
                json.dump(entry, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_path, self._path(iso_date))
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def purge_expired(self) -> int:
        """Usuwa przeterminowane wpisy — wywoływane przy starcie procesu."""
        removed = 0
        max_ttl = self.ttl_days * 86400
        now = time.time()
        try:
            names = os.listdir(self.directory)
        except OSError:
            return removed
        for name in names:
            if not name.endswith(".json.gz"):
                continue
            iso_date = name[: -len(".json.gz")]
            if not _ISO_DATE_RE.match(iso_date):
                continue
            path = self._path(iso_date)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            age = now - mtime
            # Szybka ścieżka: nic nie może przeżyć najwyższego TTL.
            if age > max_ttl:
                self._remove(path)
                removed += 1
                continue
            entry = self._load_file(iso_date)
            if entry is None:
                self._remove(path)
                removed += 1
                continue
            try:
                ts = float(entry.get("_ts", mtime))
                ttl = float(entry.get("_ttl", max_ttl))
            except (TypeError, ValueError):
                ts, ttl = 0.0, 0.0
            if now - ts > ttl:
                self._remove(path)
                removed += 1
        return removed

    @staticmethod
    def _remove(path: str) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass

    # ---------- wpis / odczyt ----------

    def _is_valid(self, entry: dict | None) -> bool:
        if not entry:
            return False
        try:
            return time.time() - float(entry["_ts"]) <= float(entry.get("_ttl", self.fresh_ttl))
        except (KeyError, TypeError, ValueError):
            return False

    def _mtime(self, iso_date: str) -> float | None:
        try:
            return os.path.getmtime(self._path(iso_date))
        except OSError:
            return None

    def _remember(self, iso_date: str, entry: dict) -> None:
        with self._mem_guard:
            self._mem[iso_date] = (entry, self._mtime(iso_date))
            while len(self._mem) > self.max_memory_entries:
                self._mem.pop(next(iter(self._mem)), None)

    def get(self, iso_date: str) -> dict | None:
        """Wpis z pamięci procesu, z pliku, albo None (jeśli trzeba pobrać)."""
        with self._mem_guard:
            hit = self._mem.get(iso_date)
        if hit is not None:
            entry, stamp = hit
            # Zmiana albo usunięcie pliku unieważnia kopię w pamięci.
            if self._is_valid(entry) and self._mtime(iso_date) == stamp:
                return entry
        entry = self._load_file(iso_date)
        if not self._is_valid(entry):
            return None
        self._remember(iso_date, entry)
        return entry

    def set(self, iso_date: str, payload: dict) -> dict:
        """Zapisuje wydanie (payload = {"summaries": [...], "stats": {...}})."""
        summaries = payload.get("summaries") or []
        entry = {
            "summaries": summaries,
            "stats": payload.get("stats"),
            "_ts": time.time(),
            "_ttl": self.ttl_for(iso_date, bool(summaries)),
        }
        self._store_file(iso_date, entry)
        self._remember(iso_date, entry)
        return entry

    # ---------- blokady i odświeżanie ----------

    def _lock_for(self, iso_date: str) -> threading.Lock:
        with self._state_guard:
            return self._locks.setdefault(iso_date, threading.Lock())

    def get_or_fetch(self, iso_date: str, fetch) -> tuple[dict, bool]:
        """Zwraca (wpis, czy_z_cache). `fetch(iso_date)` woła backend raz na datę."""
        entry = self.get(iso_date)
        if entry is not None:
            return entry, True
        with self._lock_for(iso_date):
            entry = self.get(iso_date)
            if entry is not None:
                return entry, True
            return self.set(iso_date, fetch(iso_date)), False

    def revalidate(self, iso_date: str, fetch) -> None:
        """Revalidate-on-hit: odświeża w tle tylko wydania „świeże”."""
        entry = self.get(iso_date)
        if entry is None or not self.is_mutable(iso_date):
            return
        if time.time() - float(entry.get("_ts", 0)) < self.fresh_ttl / 2:
            return
        lock = self._lock_for(iso_date)

        def _refresh() -> None:
            if not lock.acquire(blocking=False):
                return  # trwa już pobieranie tego dnia
            try:
                self.set(iso_date, fetch(iso_date))
            except Exception as exc:  # tło: nie psujemy odpowiedzi dla czytelnika
                logger.warning("Odświeżenie cache dla %s nie powiodło się: %s", iso_date, exc)
            finally:
                lock.release()

        threading.Thread(target=_refresh, name=f"radar-revalidate-{iso_date}", daemon=True).start()

    def warm(self, iso_date: str, fetch) -> None:
        """Uzupełnia cache w tle — np. w momencie wejścia na stronę dnia."""
        if self.get(iso_date) is not None:
            return
        with self._state_guard:
            if iso_date in self._warming:
                return
            self._warming.add(iso_date)

        def _heat() -> None:
            try:
                self.get_or_fetch(iso_date, fetch)
            except Exception as exc:
                logger.warning("Podgrzanie cache dla %s nie powiodło się: %s", iso_date, exc)
            finally:
                with self._state_guard:
                    self._warming.discard(iso_date)

        threading.Thread(target=_heat, name=f"radar-warm-{iso_date}", daemon=True).start()

    def cached_dates(self) -> list[str]:
        try:
            names = os.listdir(self.directory)
        except OSError:
            return []
        dates = [name[: -len(".json.gz")] for name in names if name.endswith(".json.gz")]
        return sorted(d for d in dates if _ISO_DATE_RE.match(d))


SUMMARY_CACHE = SummaryCache(CACHE_DIR)


# ===================== Helpers =====================


def _unwrap_response(raw: dict) -> dict:
    """Rozpakowanie odpowiedzi backendu: {status, body} -> body."""
    if not isinstance(raw, dict):
        return {"status": False, "response": str(raw)}
    if raw.get("status") is True:
        return raw.get("body", {})
    return raw


# Session = keep-alive i pula połączeń zamiast nowego TCP+TLS na każde żądanie.
_HTTP = requests.Session()
_HTTP.headers["User-Agent"] = "radar-informacji/1.0 (+https://radar.apps.radlab.dev)"

try:  # adapter z pulą połączeń; bez tego requests i tak działa (domyślnie)
    _adapter = requests.adapters.HTTPAdapter(
        pool_connections=4,
        pool_maxsize=16,
        pool_block=False,
    )
    _HTTP.mount("http://", _adapter)
    _HTTP.mount("https://", _adapter)
except Exception:  # pragma: no cover
    logger.warning("Nie udało się skonfigurować puli połączeń requests")


def _call_backend(form_data: dict | None = None) -> dict:
    """GET do backendu z body form-encoded (ZGODNIE Z OFFICIAL)."""
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if form_data else {}
    resp = _HTTP.get(
        api_config["url"],
        params=None,
        data=form_data,
        headers=headers,
        timeout=BACKEND_TIMEOUT,
    )
    resp.raise_for_status()
    return _unwrap_response(resp.json())


def _build_day_payload(iso_date: str) -> dict:
    """Pobiera wydanie z backendu i od razu liczy statystyki dnia."""
    result = _call_backend(form_data={"date": iso_date})
    summaries = result.get("summaries", []) if result else []
    return {
        "summaries": summaries,
        "stats": _compute_daily_stats(summaries) if summaries else None,
    }


def _load_day(iso_date: str) -> tuple[dict, bool]:
    """Wydanie z cache lub z backendu; zwraca (wpis, czy_z_cache)."""
    entry, from_cache = SUMMARY_CACHE.get_or_fetch(iso_date, _build_day_payload)
    if from_cache:
        SUMMARY_CACHE.revalidate(iso_date, _build_day_payload)
    return entry, from_cache


def _parse_date(date_str: str) -> datetime.date | None:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue
    return None


def _compute_daily_stats(summaries: list) -> dict:
    """Oblicz statystyki dnia na podstawie wszystkich podsumowań."""
    total_articles = 0
    total_clusters = 0
    polarity_overall = {"positive": 0, "negative": 0, "ambivalent": 0}
    lang_overall = {}
    source_overall = {}
    source_domains_overall = set()
    pli_values = []

    for summary in summaries:
        for cluster in summary.get("clusters", []):
            stats = cluster.get("stats", {})
            n = stats.get("num_of_texts", 0)
            total_articles += n
            total_clusters += 1

            for k, v in stats.get("polarity_3c", {}).items():
                if k in polarity_overall:
                    polarity_overall[k] += v

            for lang, count in stats.get("language", {}).items():
                lang_overall[lang] = lang_overall.get(lang, 0) + count

            for src, count in stats.get("source", {}).items():
                source_overall[src] = source_overall.get(src, 0) + count
                try:
                    source_domains_overall.add(urllib.parse.urlparse(src).hostname)
                except Exception:
                    pass

            if "pli_value" in stats:
                pli_values.append(stats["pli_value"])

    avg_pli = sum(pli_values) / len(pli_values) if pli_values else 0

    # Clustering info
    clustering_info = {}
    if summaries and summaries[0].get("info"):
        cl = summaries[0]["info"].get("clustering", {})
        clustering_info = {
            "method": cl.get("clustering_method", "—"),
            "reducer": cl.get("reducer_method", "—"),
            "optimizer": cl.get("reducer_optimizer", "—"),
            "label_model": cl.get("genai_labels_model", "—"),
            "article_model": cl.get("genai_article_model", "—"),
        }

    # Top sources
    top_sources = sorted(source_overall.items(), key=lambda x: x[1], reverse=True)[
        :10
    ]

    today = datetime.date.today()
    yesterday = today - datetime.timedelta(days=1)

    return {
        "total_articles": total_articles,
        "total_clusters": total_clusters,
        "total_summaries": len(summaries),
        "polarity": polarity_overall,
        "languages": lang_overall,
        "top_sources": top_sources,
        "unique_domains": len(source_domains_overall),
        "avg_polarity_index": round(avg_pli, 3),
        "clustering": clustering_info,
        "available_dates": {
            "today": today.isoformat(),
            "yesterday": yesterday.isoformat(),
        },
    }


# ===================== Odpowiedzi: gzip, ETag, cache =====================


def _accepts_gzip() -> bool:
    return "gzip" in (request.headers.get("Accept-Encoding") or "").lower()


def _entity_tag(raw: bytes) -> str:
    return f'"{hashlib.blake2b(raw, digest_size=16).hexdigest()}"'


def _if_none_match(entity_tag: str) -> bool:
    header = request.headers.get("If-None-Match", "")
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = entity_tag.strip('"')
    for part in header.split(","):
        candidate = part.strip().removeprefix("W/").strip('"')
        if candidate == wanted:
            return True
    return False


def _json_payload(body: dict, max_age: int = 0, public: bool = False, status: int = 200) -> Response:
    """JSON z ETagiem i Cache-Control; gzip dla dużych odpowiedzi i 304 dla If-None-Match.

    Wydanie dnia to kilkaset kilobajtów do kilku megabajtów JSON-a — bez tego
    każda wizyta i każdy powrót na stronę przesyła pełny payload.
    """
    raw = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
    entity_tag = _entity_tag(raw)
    headers = {
        "ETag": entity_tag,
        "Cache-Control": f"{'public' if public else 'private'}, max-age={max_age}",
        "Vary": "Accept-Encoding",
    }
    # Odpowiedzi błędów nie biorą udziału w warunkowym GET (status != 200).
    if status == 200 and _if_none_match(entity_tag):
        return Response(status=304, headers=headers)

    payload = raw
    if _accepts_gzip() and len(raw) >= GZIP_MIN_BYTES:
        payload = gzip.compress(raw, GZIP_LEVEL)
        headers["Content-Encoding"] = "gzip"
    return Response(payload, status=status, headers=headers, content_type="application/json")


@app.before_request
def _start_timer() -> None:
    g.started_at = time.perf_counter()


@app.after_request
def _finish_response(response: Response) -> Response:
    """Czasy odpowiedzi + kompresja i cache dla stron/plików statycznych."""
    started = getattr(g, "started_at", None)
    if started is not None:
        response.headers["X-Response-Time-Ms"] = f"{(time.perf_counter() - started) * 1000:.1f}"

    # /api/* ma własne nagłówki (patrz _json_payload).
    if request.path.startswith("/api/") or response.status_code != 200:
        return response
    if request.method not in ("GET", "HEAD") or response.headers.get("Content-Encoding"):
        return response

    mimetype = response.mimetype or ""
    textual = mimetype.startswith("text/") or mimetype in (
        "application/javascript",
        "image/svg+xml",
    )

    if request.path.startswith(app.static_url_path):
        # URL-e statyków są wersjonowane (asset_url), więc można cache'ować na lata.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif "Cache-Control" not in response.headers:
        # HTML z ETagiem: przeglądarka odpytuje i dostaje 304 zamiast pełnej strony.
        response.headers["Cache-Control"] = "no-cache"

    # Obrazy itp. nie potrzebują ni ETaga, ni gzipa — wystarczy nagłówek cache.
    if not textual:
        return response

    # Pliki statyczne są wysyłane w trybie direct passthrough — żeby policzyć
    # ETag i spakować odpowiedź, trzeba je najpierw materializować.
    response.direct_passthrough = False
    raw = response.get_data()

    entity_tag = _entity_tag(raw)
    response.headers["ETag"] = entity_tag
    if _if_none_match(entity_tag):
        cached = Response(status=304, headers={"ETag": entity_tag})
        cached.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-cache")
        cached.headers["Vary"] = "Accept-Encoding"
        return cached

    if _accepts_gzip() and len(raw) >= GZIP_MIN_BYTES:
        response.set_data(gzip.compress(raw, GZIP_LEVEL))
        response.headers["Content-Encoding"] = "gzip"
        response.headers["Vary"] = "Accept-Encoding"
    return response


@app.template_global()
def asset_url(filename: str) -> str:
    """Ścieżka do pliku statycznego z wersją (mtime) — do cache 'immutable'."""
    try:
        version = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
    except OSError:
        version = 0
    return f"{app.static_url_path}/{filename}?v={version}"


# ===================== API Routes =====================


@app.route("/api/status")
def api_status():
    """Health-check / info endpoint."""
    return _json_payload(
        {
            "service": "radar-informacji",
            "version": "1.0.0",
            "api_host": api_config["host"],
            "api_endpoint": api_config["endpoint"],
            "timestamp": datetime.datetime.now().isoformat(),
            "cache": {
                "directory": CACHE_DIR,
                "ttl_days": CACHE_TTL_DAYS,
                "fresh_ttl_seconds": CACHE_FRESH_TTL,
                "empty_ttl_seconds": CACHE_EMPTY_TTL,
                "cached_dates": SUMMARY_CACHE.cached_dates(),
            },
        },
        max_age=0,
    )


# Oba dni odpytujemy równolegle — wcześniej każdy był pełnym, synchronicznym
# pobraniem wydania (tylko po to, żeby sprawdzić, czy cokolwiek wróciło).
_DATES_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="radar-dates")


@app.route("/api/dates")
def api_dates():
    """Zwraca dostępne daty z podsumowaniami."""
    today = datetime.date.today()
    candidates = [
        (today - datetime.timedelta(days=1)).isoformat(),
        today.isoformat(),
    ]
    futures = [(iso, _DATES_POOL.submit(_load_day, iso)) for iso in candidates]

    dates = []
    for iso, future in futures:
        try:
            entry, _ = future.result()
        except Exception as exc:
            logger.warning("api/dates: brak danych dla %s: %s", iso, exc)
            continue
        if entry.get("summaries"):
            dates.append(iso)
    return _json_payload({"dates": sorted(dates)}, max_age=60)


@app.route("/api/summary")
def api_summary():
    """
    Pobierz podsumowanie dnia.

    Frontend -> Flask: GET /api/summary?date=YYYY-MM-DD
    Flask -> Backend:  GET {host}/{ep} z data={"date": ...} (form body)

    Wydanie serwujemy z cache — pełny zrzut dnia to duży payload, którego
    backend nie jest w stanie oddać natychmiast przy każdym wejściu na dzień.
    """
    date_str = request.args.get("date")
    if not date_str:
        return _json_payload({"error": "Brak parametru 'date'"}, status=400)

    d = _parse_date(date_str)
    if d is None:
        return _json_payload(
            {"error": "Błędny format daty. Użyj YYYY-MM-DD lub DD.MM.YY."}, status=400
        )

    iso = d.isoformat()
    try:
        entry, from_cache = _load_day(iso)
    except requests.RequestException as exc:
        logger.warning("api/summary: błąd backendu dla %s: %s", iso, exc)
        return _json_payload({"error": f"Błąd połączenia z API: {exc}"}, status=502)
    except Exception as exc:  # zaskakująca odpowiedź backendu nie powinna robic 500
        logger.exception("api/summary: nieoczekiwany błąd dla %s", iso)
        return _json_payload({"error": f"Błąd przetwarzania odpowiedzi: {exc}"}, status=502)

    summaries = entry.get("summaries") or []
    if not summaries:
        response = _json_payload(
            {
                "date": iso,
                "summaries": [],
                "stats": None,
                "message": "Brak podsumowań dla tej daty.",
            },
            max_age=min(CACHE_EMPTY_TTL, 30),
        )
        response.headers["X-Summary-Cache"] = "hit" if from_cache else "miss"
        return response

    ttl = int(entry.get("_ttl", CACHE_FRESH_TTL))
    immutable = not SUMMARY_CACHE.is_mutable(iso)
    response = _json_payload(
        {
            "date": iso,
            "summaries": summaries,
            "stats": entry.get("stats"),
        },
        max_age=min(ttl, 86400) if immutable else min(ttl, 60),
        public=immutable,
    )
    response.headers["X-Summary-Cache"] = "hit" if from_cache else "miss"
    return response


# ===================== Page Routes =====================


@app.route("/")
def index():
    """Główna strona — wybór daty."""
    today = datetime.date.today()
    yesterday = today - datetime.timedelta(days=1)
    # Strona od razu prosi o wczorajsze wydanie — podgrzewamy jego cache.
    SUMMARY_CACHE.warm(yesterday.isoformat(), _build_day_payload)
    return render_template(
        "index.html",
        today=today.isoformat(),
        yesterday=yesterday.isoformat(),
        api_host=api_config["host"],
    )


@app.route("/date/<date_str>")
def show_date(date_str):
    """Strona dedykowana dla konkretnej daty."""
    d = _parse_date(date_str)
    if d is None:
        abort(404, description="Błędny format daty.")
    # Przeglądarka zaraz poprosi o to samo przez /api/summary — niech trafi
    # w ciepły cache zamiast czekać na backend.
    SUMMARY_CACHE.warm(d.isoformat(), _build_day_payload)
    return render_template(
        "date.html",
        date_str=date_str,
        date_obj=d,
        api_host=api_config["host"],
    )


@app.route("/algorithm")
def algorithm():
    """Podstrona z opisem algorytmu generowania podsumowań."""
    return render_template("algorithm.html")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5100))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="0.0.0.0", port=port, debug=debug)
