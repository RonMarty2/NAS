"""Capa de base de datos (SQLite, sin ORM para mantenerlo simple)."""
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

DB_PATH = os.environ.get("NAS_DB_PATH", os.path.join(os.path.dirname(__file__), "..", "data", "nas.db"))
DB_TIMEOUT_SECONDS = int(os.environ.get("NAS_DB_TIMEOUT_SECONDS", "60"))
DB_BUSY_TIMEOUT_MS = int(os.environ.get("NAS_DB_BUSY_TIMEOUT_MS", str(DB_TIMEOUT_SECONDS * 1000)))

_lock = threading.RLock()
_wal_lock = threading.Lock()
_wal_configured = False


def _ensure_dir():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)


def is_locked_error(exc):
    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and (
        "database is locked" in text or "database table is locked" in text
    )


def _retry_sqlite(fn, attempts=4):
    delay = 0.25
    for attempt in range(attempts):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not is_locked_error(exc) or attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 2.0)


class _RetryingConnection:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, *args, **kwargs):
        return _retry_sqlite(lambda: self._conn.execute(*args, **kwargs))

    def executemany(self, *args, **kwargs):
        return _retry_sqlite(lambda: self._conn.executemany(*args, **kwargs))

    def executescript(self, *args, **kwargs):
        return _retry_sqlite(lambda: self._conn.executescript(*args, **kwargs))

    def commit(self):
        return _retry_sqlite(self._conn.commit)

    def rollback(self):
        return self._conn.rollback()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _configure_wal(conn):
    global _wal_configured
    if _wal_configured:
        return
    with _wal_lock:
        if _wal_configured:
            return
        conn.execute("PRAGMA journal_mode=WAL")
        _wal_configured = True


@contextmanager
def get_conn():
    """Devuelve una conexión SQLite con filas tipo dict.

    Modo WAL: permite leer (cambiar de pestaña) mientras el vigilante escribe,
    así la web no se queda esperando. busy_timeout evita errores 'database locked'.
    """
    _ensure_dir()
    conn = sqlite3.connect(DB_PATH, timeout=DB_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    wrapped = _RetryingConnection(conn)
    wrapped.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
    wrapped.execute("PRAGMA synchronous=NORMAL")
    try:
        yield wrapped
        wrapped.commit()
    except Exception:
        wrapped.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    original_path  TEXT NOT NULL,
    filename       TEXT NOT NULL,
    size_bytes     INTEGER DEFAULT 0,
    media_type     TEXT DEFAULT 'unknown',   -- movie | series | music | unknown
    status         TEXT DEFAULT 'pending',   -- pending | done | skipped | error
    detected_title TEXT,
    detected_year  INTEGER,
    season         INTEGER,
    episode        INTEGER,
    tmdb_id        INTEGER,
    chosen_title   TEXT,
    chosen_year    INTEGER,
    poster_url     TEXT,
    overview       TEXT,
    -- Campos específicos de música
    artist         TEXT,
    album          TEXT,
    track_no       TEXT,
    media_info     TEXT,            -- resumen JSON de calidad/idioma/códecs
    file_hash      TEXT,            -- SHA-256 para duplicados exactos
    file_hash_size INTEGER,
    dest_folder    TEXT,            -- carpeta base elegida por el usuario
    dest_path      TEXT,
    error          TEXT,
    created_at     TEXT DEFAULT (datetime('now')),
    processed_at   TEXT,
    UNIQUE(original_path)
);

-- Índices para que filtrar por estado/tipo no recorra toda la tabla. Importa
-- conforme crece el historial (cientos/miles de filas) en NAS modestos.
CREATE INDEX IF NOT EXISTS idx_items_status      ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_status_type ON items(status, media_type);
CREATE INDEX IF NOT EXISTS idx_items_processed_at ON items(status, processed_at DESC);

CREATE TABLE IF NOT EXISTS catalog_cache (
    cache_key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS catalog_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    size_bytes INTEGER DEFAULT 0,
    mtime_ns INTEGER DEFAULT 0,
    media_type TEXT DEFAULT 'movie',
    tmdb_id INTEGER,
    title TEXT,
    year INTEGER,
    poster_url TEXT,
    overview TEXT,
    quality TEXT,
    langs TEXT,
    last_seen REAL DEFAULT 0,
    missing INTEGER DEFAULT 0,
    source TEXT DEFAULT 'scan'
);

CREATE INDEX IF NOT EXISTS idx_catalog_files_tmdb ON catalog_files(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_catalog_files_missing ON catalog_files(missing);

CREATE TABLE IF NOT EXISTS wishlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id INTEGER NOT NULL,
    media_type TEXT DEFAULT 'movie',
    title TEXT,
    year INTEGER,
    poster_url TEXT,
    overview TEXT,
    added_at TEXT DEFAULT (datetime('now')),
    UNIQUE(tmdb_id, media_type)
);

-- Lo que se manda a descargar desde la app (Faltantes / Deseos).
CREATE TABLE IF NOT EXISTS descargas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT DEFAULT 'series',
    tmdb_id INTEGER,
    title TEXT,
    season INTEGER,
    episode INTEGER,
    release TEXT,
    quality TEXT,
    audio TEXT,
    size INTEGER,
    link TEXT,
    page TEXT,
    status TEXT DEFAULT 'enviado',
    message TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

# Columnas añadidas después de la primera versión (migración para BD existentes).
# Versión del plan de consultas (downloads.query_plan). Se sube cuando cambia
# CÓMO se busca: así lo que falló con la versión vieja no cuenta para la nueva.
# 2 = consultas por fuente con SxxExx y título original (04-12-2026).
PLAN_VERSION = 2

_DL_MIGRATIONS = {
    "plan": "INTEGER DEFAULT 0",
}

_MIGRATIONS = {
    "artist": "TEXT",
    "album": "TEXT",
    "track_no": "TEXT",
    "media_info": "TEXT",
    "file_hash": "TEXT",
    "file_hash_size": "INTEGER",
    "dest_folder": "TEXT",
    "quality": "TEXT",
    "langs": "TEXT",
    "match_attempts": "INTEGER",
    "cover_attempts": "INTEGER",
}


def init_db():
    with _lock, get_conn() as conn:
        _configure_wal(conn)
        conn.executescript(SCHEMA)
        # Migración: añade columnas que falten en bases de datos antiguas.
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        for col, coltype in _MIGRATIONS.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE items ADD COLUMN {col} {coltype}")
        # La tabla de descargas también crece: se le añaden columnas sin perder
        # nada. `plan` dice con qué versión de las consultas se buscó: lo que
        # falló con la app vieja no puede seguir bloqueando a la nueva.
        existing_dl = {r["name"] for r in conn.execute("PRAGMA table_info(descargas)").fetchall()}
        for col, coltype in _DL_MIGRATIONS.items():
            if col not in existing_dl:
                conn.execute(f"ALTER TABLE descargas ADD COLUMN {col} {coltype}")
        existing_catalog = {r["name"] for r in conn.execute("PRAGMA table_info(catalog_files)").fetchall()}
        catalog_migrations = {
            "quality": "TEXT",
            "langs": "TEXT",
            "last_seen": "REAL DEFAULT 0",
            "missing": "INTEGER DEFAULT 0",
            "source": "TEXT DEFAULT 'scan'",
            "match_attempts": "INTEGER DEFAULT 0",
            "import_root": "TEXT",
            "season": "INTEGER",
            "episode": "INTEGER",
            "media_info": "TEXT",
        }
        for col, coltype in catalog_migrations.items():
            if col not in existing_catalog:
                conn.execute(f"ALTER TABLE catalog_files ADD COLUMN {col} {coltype}")


# ---------------- Ajustes (settings) ----------------

def get_setting(key, default=None):
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with _lock, get_conn() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, "" if value is None else str(value)),
        )


def all_settings():
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


# ---------------- Cache del catalogo ----------------

def get_catalog_cache(cache_key):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value, updated_at FROM catalog_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
        return row


def get_catalog_cache_many(cache_keys):
    keys = [k for k in dict.fromkeys(cache_keys) if k]
    if not keys:
        return {}
    out = {}
    with get_conn() as conn:
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT cache_key, value, updated_at FROM catalog_cache WHERE cache_key IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                out[row["cache_key"]] = row
    return out


def list_catalog_cache_keys():
    with get_conn() as conn:
        return [r["cache_key"] for r in conn.execute("SELECT cache_key FROM catalog_cache").fetchall()]


def delete_catalog_cache_keys(keys):
    """Borra entradas de caché en lotes (limpieza de datos ya sin uso)."""
    keys = list(keys)
    if not keys:
        return 0
    with _lock, get_conn() as conn:
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM catalog_cache WHERE cache_key IN ({placeholders})", chunk)
    return len(keys)


def set_catalog_cache(cache_key, value, updated_at=None):
    if updated_at is None:
        updated_at = time.time()
    with _lock, get_conn() as conn:
        conn.execute(
            "INSERT INTO catalog_cache(cache_key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(cache_key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (cache_key, value, updated_at),
        )


def upsert_catalog_file(path, filename, size_bytes=0, mtime_ns=0, **fields):
    allowed = {
        "media_type", "tmdb_id", "title", "year", "poster_url", "overview",
        "quality", "langs", "last_seen", "missing", "source", "import_root",
        "season", "episode", "media_info",
    }
    data = {k: v for k, v in fields.items() if k in allowed}
    data.setdefault("last_seen", time.time())
    data.setdefault("missing", 0)
    data.setdefault("source", "scan")
    cols = ["path", "filename", "size_bytes", "mtime_ns"] + list(data.keys())
    vals = [path, filename, size_bytes, mtime_ns] + list(data.values())
    updates = ", ".join(f"{col}=excluded.{col}" for col in cols if col != "path")
    placeholders = ",".join("?" for _ in cols)
    with _lock, get_conn() as conn:
        conn.execute(
            f"INSERT INTO catalog_files({','.join(cols)}) VALUES({placeholders}) "
            f"ON CONFLICT(path) DO UPDATE SET {updates}",
            vals,
        )


def update_catalog_file(path, **fields):
    """Actualiza campos concretos de una fila del catálogo (por ruta)."""
    allowed = {"media_type", "tmdb_id", "title", "year", "poster_url", "overview",
               "quality", "langs", "missing", "source", "match_attempts", "season", "episode", "media_info"}
    data = {k: v for k, v in fields.items() if k in allowed}
    if not data:
        return
    cols = ", ".join(f"{k}=?" for k in data)
    vals = list(data.values()) + [path]
    with _lock, get_conn() as conn:
        conn.execute(f"UPDATE catalog_files SET {cols} WHERE path=?", vals)


def set_catalog_episode_numbers(rows):
    """Guarda (season, episode) para muchas rutas en una transacción.
    `rows` = lista de tuplas (season, episode, path)."""
    rows = list(rows)
    if not rows:
        return 0
    with _lock, get_conn() as conn:
        conn.executemany(
            "UPDATE catalog_files SET season=?, episode=? WHERE path=?", rows)
    return len(rows)


def touch_catalog_files_bulk(paths, last_seen, import_root=None):
    """Como touch_catalog_file pero para MUCHAS rutas en una transacción.

    En un re-escaneo, cada archivo sin cambios se 'tocaba' con su propia
    transacción: 2400 archivos = 2400 commits (minutos en un NAS modesto).
    En lote son un puñado de transacciones."""
    paths = list(paths)
    if not paths:
        return
    with _lock, get_conn() as conn:
        conn.executemany(
            "UPDATE catalog_files SET last_seen=?, missing=0, "
            "import_root=COALESCE(import_root, ?) WHERE path=?",
            [(last_seen, import_root, p) for p in paths],
        )


def update_catalog_files_bulk(paths, **fields):
    """Actualiza los mismos campos en MUCHAS filas en una sola transacción.

    Corregir una serie de 276 episodios hacía 276 escrituras separadas (una
    conexión+transacción cada una): minutos en un NAS modesto y el navegador
    parecía colgado. En lote es una sola transacción (<1s)."""
    allowed = {"media_type", "tmdb_id", "title", "year", "poster_url", "overview",
               "quality", "langs", "missing", "source", "match_attempts", "season", "episode", "media_info"}
    data = {k: v for k, v in fields.items() if k in allowed}
    paths = list(paths)
    if not data or not paths:
        return 0
    cols = ", ".join(f"{k}=?" for k in data)
    vals = list(data.values())
    with _lock, get_conn() as conn:
        conn.executemany(
            f"UPDATE catalog_files SET {cols} WHERE path=?",
            [(*vals, p) for p in paths],
        )
    return len(paths)


def find_existing_library_paths(media_type, tmdb_id, season=None, episode=None):
    """Devuelve las rutas de biblioteca ya registradas (catalog_files o items
    movidos) que corresponden a la misma película o episodio de serie."""
    try:
        tid = int(tmdb_id or 0)
    except (TypeError, ValueError):
        tid = 0
    if not tid or media_type not in ("movie", "series"):
        return []
    paths = []
    seen = set()
    with get_conn() as conn:
        if media_type == "movie":
            rows_c = conn.execute(
                "SELECT path FROM catalog_files WHERE media_type='movie' AND tmdb_id=? AND missing=0",
                (tid,),
            ).fetchall()
            rows_i = conn.execute(
                "SELECT dest_path FROM items WHERE status='done' AND media_type='movie' AND tmdb_id=?",
                (tid,),
            ).fetchall()
        else:
            try:
                s = int(season or 1)
                e = int(episode or 1)
            except (TypeError, ValueError):
                return []
            rows_c = conn.execute(
                "SELECT path FROM catalog_files WHERE media_type='series' AND tmdb_id=? AND season=? AND episode=? AND missing=0",
                (tid, s, e),
            ).fetchall()
            rows_i = conn.execute(
                "SELECT dest_path FROM items WHERE status='done' AND media_type='series' AND tmdb_id=? AND season=? AND episode=?",
                (tid, s, e),
            ).fetchall()
    for r in rows_c:
        p = r["path"]
        if p and p not in seen:
            seen.add(p)
            paths.append(p)
    for r in rows_i:
        p = r["dest_path"]
        if p and p not in seen:
            seen.add(p)
            paths.append(p)
    return paths


def bump_catalog_match_attempts(paths):
    """Suma 1 al contador de intentos de muchas filas, en una sola transacción."""
    paths = list(paths)
    if not paths:
        return
    with _lock, get_conn() as conn:
        conn.executemany(
            "UPDATE catalog_files SET match_attempts=COALESCE(match_attempts,0)+1 WHERE path=?",
            [(p,) for p in paths],
        )


def delete_catalog_file(path):
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM catalog_files WHERE path=?", (path,))


def get_catalog_file_by_path(path):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM catalog_files WHERE path=?", (path,)).fetchone()


def touch_catalog_file(path, last_seen=None, import_root=None):
    """Refresca un archivo ya catalogado (visto de nuevo en un re-escaneo sin
    cambios). Si trae import_root y el archivo aún no tenía uno guardado, lo
    rellena aquí: si no, los re-escaneos nunca corrigen archivos antiguos
    (se saltan por 'sin cambios' antes de llegar a guardar la carpeta)."""
    if last_seen is None:
        last_seen = time.time()
    with _lock, get_conn() as conn:
        if import_root:
            conn.execute(
                "UPDATE catalog_files SET last_seen=?, missing=0, "
                "import_root=COALESCE(import_root, ?) WHERE path=?",
                (last_seen, import_root, path),
            )
        else:
            conn.execute(
                "UPDATE catalog_files SET last_seen=?, missing=0 WHERE path=?",
                (last_seen, path),
            )


def list_catalog_files(missing=None):
    q = "SELECT * FROM catalog_files WHERE 1=1"
    args = []
    if missing is not None:
        q += " AND missing=?"
        args.append(1 if missing else 0)
    q += " ORDER BY title COLLATE NOCASE, year"
    with get_conn() as conn:
        return conn.execute(q, args).fetchall()


def mark_catalog_missing_before(scan_ts):
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE catalog_files SET missing=1 WHERE source='scan' AND last_seen<?",
            (scan_ts,),
        )


def mark_catalog_missing_under_root(root, scan_ts):
    root = os.path.normpath(root or "")
    if not root:
        return
    prefixes = {root.rstrip("/\\") + os.sep}
    prefixes.add(root.rstrip("/\\") + ("/" if os.sep == "\\" else "\\"))
    clauses = ["path=?"]
    args = [scan_ts, root]
    for prefix in sorted(prefixes):
        clauses.append("substr(path,1,?)=?")
        args.extend([len(prefix), prefix])
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE catalog_files SET missing=1 "
            "WHERE source='scan' AND last_seen<? AND (" + " OR ".join(clauses) + ")",
            args,
        )


# ---------------- Lista de deseos ----------------

def list_wishlist():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM wishlist ORDER BY added_at DESC").fetchall()


def add_wishlist_item(tmdb_id, media_type, title, year, poster_url, overview):
    with _lock, get_conn() as conn:
        conn.execute(
            "INSERT INTO wishlist(tmdb_id, media_type, title, year, poster_url, overview) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(tmdb_id, media_type) DO NOTHING",
            (tmdb_id, media_type, title, year, poster_url, overview),
        )


def remove_wishlist_item(item_id):
    with _lock, get_conn() as conn:  # noqa: F841 - contexto de conexión
        conn.execute("DELETE FROM wishlist WHERE id=?", (item_id,))


def add_download(kind="series", tmdb_id=None, title=None, season=None, episode=None,
                 release=None, quality=None, audio=None, size=None, link=None, page=None,
                 status="enviado", message=None, plan=None):
    """Anota una descarga enviada (para mostrarla y no mandarla dos veces)."""
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO descargas(kind, tmdb_id, title, season, episode, release, quality,"
            " audio, size, link, page, status, message, plan) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (kind, tmdb_id, title, season, episode, release, quality, audio, size, link, page,
             status, message, plan))
        return cur.lastrowid


def list_downloads(limit=40):
    """Últimas descargas enviadas (lo más nuevo primero)."""
    with _lock, get_conn() as conn:
        return conn.execute(
            "SELECT * FROM descargas ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def download_in_flight(tmdb_id, season, episode):
    """¿Ya se mandó este capítulo? Devuelve la fila o None."""
    with _lock, get_conn() as conn:
        return conn.execute(
            "SELECT * FROM descargas WHERE tmdb_id=? AND season=? AND episode=?"
            " AND status IN ('enviado','bajando') ORDER BY id DESC LIMIT 1",
            (tmdb_id, season, episode)).fetchone()


def limpiar_marcas_viejas(dias_sin_opciones=0):
    """Borra las marcas que estorban de versiones anteriores (limpieza de raíz).

    Qué limpia, y por qué:
    - «sin_opciones» con plan viejo: fallaron porque se preguntaba mal. Ya no
      cuentan (download_not_found filtra por PLAN_VERSION), pero se marcan
      «viejo» para que se vean en la lista por lo que fueron.
    - «enviado» que qBittorrent no tiene: el motor era JDownloader y no había
      carpeta. Se marcan «perdido».
    Devuelve cuántas de cada una.
    """
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "UPDATE descargas SET status='viejo',"
            " message=COALESCE(message,'') || ' (búsqueda de una versión anterior)'"
            " WHERE status='sin_opciones' AND COALESCE(plan, 0) <> ?",
            (PLAN_VERSION,))
        viejas = cur.rowcount or 0
    return {"viejas": viejas}


def marcar_perdidas(hashes):
    """Marca «perdido» todo lo anotado «enviado» que qBittorrent no tiene.

    `hashes` = los infoHash que el motor SÍ tiene. Se compara en Python porque
    el hash vive dentro del imán (columna `link`).
    """
    hashes = {h.lower() for h in (hashes or [])}
    marcadas = 0
    with _lock, get_conn() as conn:
        filas = conn.execute(
            "SELECT id, link FROM descargas WHERE status IN ('enviado','bajando')").fetchall()
        for fila in filas:
            m = re.search(r"btih:([0-9a-fA-F]{40})", fila["link"] or "")
            if not m:
                continue
            if m.group(1).lower() in hashes:
                continue
            conn.execute("UPDATE descargas SET status='perdido',"
                         " message='Se anotó enviado pero qBittorrent no lo tiene.'"
                         " WHERE id=?", (fila["id"],))
            marcadas += 1
    return marcadas


def set_download_status(download_id, status, message=None):
    """Cambia el estado de una descarga enviada (p.ej. «reemplazado»)."""
    with _lock, get_conn() as conn:
        conn.execute("UPDATE descargas SET status=?, message=? WHERE id=?",
                     (status, message, download_id))


def download_not_found(tmdb_id, season, episode, days=7):
    """¿Se buscó hace poco y no había nada? (para no repetir la misma búsqueda).

    `days` = 0 dice «vuelve a buscar siempre». Un «no encontré» no es para
    siempre: el capítulo puede aparecer, así que se reintenta a los N días.
    """
    days = int(days or 0)
    if days <= 0:
        return False
    with _lock, get_conn() as conn:
        # Solo cuenta lo buscado con las consultas de AHORA: un «sin_opciones» de
        # la versión anterior (que preguntaba «Título 5x22» y daba 0) no debe
        # bloquear el capítulo durante días.
        row = conn.execute(
            "SELECT id FROM descargas WHERE tmdb_id=? AND season=? AND episode=?"
            " AND status='sin_opciones' AND COALESCE(plan, 0)=?"
            " AND created_at >= datetime('now', ?)"
            " ORDER BY id DESC LIMIT 1",
            (tmdb_id, season, episode, PLAN_VERSION, f"-{days} days")).fetchone()
        return row is not None


# ---------------- Items (cola y historial) ----------------

def add_item(original_path, filename, size_bytes=0):
    """Inserta un archivo nuevo o reactiva uno viejo que volvio a aparecer.

    Si el usuario descarga otra vez el mismo nombre/ruta, SQLite ve el
    original_path repetido. Antes se ignoraba para siempre aunque el archivo
    estuviera realmente en descargas; por eso algunos videos no reaparecian.
    """
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO items(original_path, filename, size_bytes) VALUES(?,?,?)",
            (original_path, filename, size_bytes),
        )
        if cur.rowcount:
            return cur.lastrowid

        row = conn.execute(
            "SELECT id, status FROM items WHERE original_path=?",
            (original_path,),
        ).fetchone()
        if not row or row["status"] not in ("done", "error"):
            return None

        conn.execute(
            """
            UPDATE items SET
                filename=?,
                size_bytes=?,
                media_type='unknown',
                status='pending',
                detected_title=NULL,
                detected_year=NULL,
                season=NULL,
                episode=NULL,
                tmdb_id=NULL,
                chosen_title=NULL,
                chosen_year=NULL,
                poster_url=NULL,
                overview=NULL,
                artist=NULL,
                album=NULL,
                track_no=NULL,
                media_info=NULL,
                file_hash=NULL,
                file_hash_size=NULL,
                dest_folder=NULL,
                dest_path=NULL,
                error=NULL,
                created_at=datetime('now'),
                processed_at=NULL,
                quality=NULL,
                langs=NULL,
                match_attempts=0,
                cover_attempts=0
            WHERE id=?
            """,
            (filename, size_bytes, row["id"]),
        )
        return row["id"]


def get_item(item_id):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()


def update_item(item_id, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [item_id]
    with _lock, get_conn() as conn:
        conn.execute(f"UPDATE items SET {cols} WHERE id=?", vals)


def list_items(status=None, media_type=None):
    q = "SELECT * FROM items WHERE 1=1"
    args = []
    if status:
        q += " AND status=?"
        args.append(status)
    if media_type:
        q += " AND media_type=?"
        args.append(media_type)
    q += " ORDER BY created_at DESC, id DESC"
    with get_conn() as conn:
        return conn.execute(q, args).fetchall()


def list_recent_done(limit=15):
    """Últimos items movidos, para 'Agregado recientemente' del dashboard.

    Usa LIMIT en SQL (con el índice de processed_at) en vez de traer todo el
    historial a memoria y ordenar en Python: importa en NAS modestos conforme
    crece el historial."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM items WHERE status='done' AND processed_at IS NOT NULL "
            "ORDER BY processed_at DESC LIMIT ?",
            (limit,),
        ).fetchall()


def delete_item(item_id):
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM items WHERE id=?", (item_id,))


def reset_processing():
    """Devuelve a 'pending' los items que quedaron 'processing' (p.ej. si el
    contenedor se reinició a mitad de un movimiento). Evita que se queden
    'Moviendo…' para siempre y que la página se recargue sin parar."""
    with _lock, get_conn() as conn:
        conn.execute("UPDATE items SET status='pending' WHERE status='processing'")


def count_processing():
    """Nº de items moviéndose ahora mismo (para saber si seguir sondeando)."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM items WHERE status='processing'"
        ).fetchone()["c"]


def pending_counts():
    """Devuelve {media_type: nº pendientes} para mostrar contadores en las pestañas."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT media_type, COUNT(*) AS c FROM items WHERE status='pending' "
            "GROUP BY media_type"
        ).fetchall()
        return {r["media_type"]: r["c"] for r in rows}


def reset_match_attempts():
    """Reinicia el contador de intentos de TMDB para lo pendiente. Se llama al
    guardar ajustes (p.ej. al poner la API key) para que se vuelva a intentar."""
    with _lock, get_conn() as conn:
        conn.execute("UPDATE items SET match_attempts=0 WHERE status='pending'")


def reset_catalog_match_attempts():
    """Reinicia el contador de intentos de TMDB del Catálogo (solo lo que sigue
    sin reconocer). Útil tras mejorar la lógica de búsqueda: lo que falló con
    la lógica vieja se había quedado sin reintentar nunca más."""
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE catalog_files SET match_attempts=0 WHERE tmdb_id IS NULL AND match_attempts>0"
        )
