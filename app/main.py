"""Aplicación web (FastAPI) — bandeja de revisión de descargas para Jellyfin."""
import asyncio
import base64
import json
import html
import os
import queue
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import catalog, comparator, config, dashboard, db, ddl, dota, downloads, duplicates, filemeta, folders, health, identify, jellyfin, organizer, sources, targets, video_dl, watcher, wishlist
from .metadata import music as music_meta
from .metadata import tmdb

BASE_DIR = os.path.dirname(__file__)
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

app = FastAPI(title="NAS Organizer")

# Estado del refresco automático de la biblioteca (ver _maybe_refresh_library).
_LIB_REFRESH_LOCK = threading.Lock()
_lib_refresh = {"running": False, "last": 0.0, "message": ""}
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")


@app.middleware("http")
async def _clave(request: Request, call_next):
    """Login opcional (Ajustes → Usuario y contraseña).

    Sin contraseña configurada no cambia nada (como siempre). Con contraseña,
    el navegador la pide una vez y la manda sola; el agente del PC la manda en
    la cabecera. Antes cualquiera en la red podía mandar descargas.
    """
    clave = (config.get("app_pass") or "").strip()
    if not clave:
        return await call_next(request)
    usuario = (config.get("app_user") or "").strip()
    cabecera = request.headers.get("authorization") or ""
    if cabecera.lower().startswith("basic "):
        try:
            datos = base64.b64decode(cabecera[6:]).decode("utf-8")
            quien, _, cual = datos.partition(":")
        except Exception:  # noqa: BLE001 - cabecera rota = sin clave
            quien = cual = ""
        if cual == clave and (not usuario or quien == usuario):
            return await call_next(request)
    return Response("Necesita contraseña", status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="NAS Organizer"'})

TABS = [
    ("movie", "Películas"),
    ("series", "Series"),
    ("music", "Música"),
]

DEDUP_STATUS_KEY = "dedup_status"
DEDUP_LOCK = threading.Lock()
DELETE_DUP_STATUS_KEY = "delete_dup_status"
DELETE_DUP_LOCK = threading.Lock()
SCAN_STATUS_KEY = "scan_status"
SCAN_LOCK = threading.Lock()
LOCAL_METADATA_STATUS_KEY = "local_metadata_status"
LOCAL_METADATA_LOCK = threading.Lock()
CATALOG_LOCK = threading.Lock()
HEALTH_LOCK = threading.Lock()
IO_LOCK = threading.Lock()
MOVE_QUEUE = queue.Queue()
MOVE_LOCK = threading.Lock()
MOVE_QUEUED = set()
MOVE_WORKER_STARTED = False
JELLYFIN_REFRESH_DELAY_SECONDS = int(os.environ.get("NAS_JELLYFIN_REFRESH_DELAY_SECONDS", "45"))
JELLYFIN_REFRESH_LOCK = threading.Lock()
JELLYFIN_REFRESH_TIMER = None
RECONCILE_LOCK = threading.Lock()
RECONCILE_LAST = 0.0
RECONCILE_INTERVAL_SECONDS = int(os.environ.get("NAS_RECONCILE_INTERVAL_SECONDS", "20"))


def _refresh_series_lists(ids=None):
    """Pide en segundo plano las listas de capítulos que falten. Nunca falla
    la acción que la llama; devuelve cuántas se están pidiendo (0 si falla)."""
    try:
        return catalog.ensure_series_details(ids)
    except Exception:
        return 0


@app.on_event("startup")
def _startup():
    db.init_db()
    db.reset_processing()  # recupera movimientos que quedaron a medias
    try:
        watcher.reconcile_pending_moves()
    except Exception:
        pass
    try:
        organizer.cleanup_temp_copies(
            roots=_temp_cleanup_dirs_from_db(),
            delete_all=True,
            recursive=False,
        )
    except Exception:
        pass
    _set_dedup_state({})
    _set_delete_dup_state({})
    _recover_scan_state()
    _recover_local_metadata_state()
    _recover_catalog_state()
    _recover_health_state()
    comparator.init_db()
    comparator.recover_state()
    _start_move_worker()
    watcher.start_background()
    auto_move_pending = getattr(watcher, "auto_move_pending", None)
    if auto_move_pending:
        threading.Thread(target=auto_move_pending, name="nas-auto-move", daemon=True).start()
    dota.start_background()
    _start_rescate()
    try:
        # Al arrancar se limpian las marcas de la versión vieja (no encontrados que
        # se buscaron mal y envíos que nunca llegaron). Sin esto, un capítulo ya
        # mandado seguía bloqueado y el panel decía «ya iba».
        downloads.limpiar()
    except Exception:  # noqa: BLE001 - arrancar nunca debe depender de esto
        pass
    _refresh_series_lists()


def _temp_cleanup_dirs_from_db():
    """Carpetas concretas donde pudo quedar un temporal de copia.

    Evita caminar toda la biblioteca en cada arranque del NAS.
    """
    dirs = set()
    for status in ("pending", "processing", "error", "done"):
        for item in db.list_items(status=status):
            for path in (item["dest_path"], _expected_dest_for_item(item)):
                if path:
                    dirs.add(os.path.dirname(path))
    return sorted(dirs)


def _expected_dest_for_item(item):
    try:
        return organizer.build_dest(item)
    except Exception:
        return None


def _maybe_reconcile_pending_moves():
    global RECONCILE_LAST
    now = time.time()
    if now - RECONCILE_LAST < RECONCILE_INTERVAL_SECONDS:
        return
    if not RECONCILE_LOCK.acquire(blocking=False):
        return
    try:
        now = time.time()
        if now - RECONCILE_LAST < RECONCILE_INTERVAL_SECONDS:
            return
        watcher.reconcile_pending_moves()
        RECONCILE_LAST = now
    except Exception:
        RECONCILE_LAST = now
    finally:
        RECONCILE_LOCK.release()


# ---------------- Vistas principales ----------------

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "dashboard.html", {
        "request": request,
        "tabs": TABS,
        "active": "dashboard",
        "page": "dashboard",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "dash": dashboard.build(),
    })


# Service worker en la raíz (necesario para que la PWA tenga ámbito "/").
_SW_JS = """
self.addEventListener('install', function (e) { self.skipWaiting(); });
self.addEventListener('activate', function (e) { self.clients.claim(); });
self.addEventListener('fetch', function (e) { /* passthrough: red primero */ });
"""


@app.get("/sw.js")
def service_worker():
    return Response(content=_SW_JS, media_type="application/javascript")


@app.get("/music-covers/{cover_name}")
def music_cover(cover_name: str):
    path = music_meta.cached_cover_path(cover_name)
    if not path:
        return Response(status_code=404)
    media_type = "image/jpeg"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        media_type = "image/png"
    elif ext == ".webp":
        media_type = "image/webp"
    elif ext == ".bmp":
        media_type = "image/bmp"
    return FileResponse(path, media_type=media_type)


def _series_folder_hint(path):
    """Extrae el nombre de la subcarpeta de serie bajo descargas (saltando
    carpetas tipo 'Temporada 1' / 'Season 01' / 'T1') para agrupar episodios
    cuyos nombres de archivo solo tienen el título del capítulo."""
    if not path:
        return ""
    dl_dir = os.path.abspath((config.get("downloads_dir") or "").strip()) if config.get("downloads_dir") else ""
    if not dl_dir:
        return ""
    cur = os.path.dirname(os.path.abspath(path))
    if not cur.startswith(dl_dir + os.sep):
        return ""
    rel = os.path.relpath(cur, dl_dir)
    parts = [p for p in rel.split(os.sep) if p and p != "."]
    if not parts:
        return ""
    # La primera subcarpeta bajo descargas suele ser el nombre de la serie/paquete.
    return identify.clean_folder_name(parts[0]) or parts[0]


def _group_series(items):
    """Agrupa los episodios pendientes por serie (una tarjeta por serie).

    Si los episodios aún no fueron reconocidos por TMDB pero vienen dentro de una
    subcarpeta en descargas (p. ej. /descargas/MiSerie/Temporada 1/07 cap.mkv),
    los agrupa por esa subcarpeta en vez de crear una tarjeta suelta por capítulo.
    """
    groups = {}
    for it in items:
        tmdb_id = it["tmdb_id"]
        folder_hint = "" if tmdb_id else _series_folder_hint(it["original_path"])
        if tmdb_id:
            key = ("tmdb", tmdb_id)
            display_title = it["chosen_title"] or it["detected_title"] or "¿?"
        elif folder_hint:
            key = ("folder", folder_hint.lower())
            display_title = folder_hint
        else:
            raw_t = it["chosen_title"] or it["detected_title"] or "¿?"
            key = ("title", raw_t.lower())
            display_title = raw_t
        g = groups.get(key)
        if not g:
            g = {
                "gid": "g%d" % len(groups),
                "title": display_title,
                "year": it["chosen_year"],
                "poster_url": it["poster_url"],
                "overview": it["overview"],
                "default_base": it["dest_folder"] or organizer.default_base("series"),
                "episodes": [],
            }
            groups[key] = g
        # Conservamos el primer póster/sinopsis que aparezca
        if not g["poster_url"] and it["poster_url"]:
            g["poster_url"] = it["poster_url"]
        if not g["overview"] and it["overview"]:
            g["overview"] = it["overview"]
        g["episodes"].append(it)
    result = list(groups.values())
    for g in result:
        g["episodes"].sort(key=lambda x: ((x["season"] or 0), (x["episode"] or 0), (x["filename"] or "").lower()))
        g["count"] = len(g["episodes"])
        g["processing"] = any(e["status"] == "processing" for e in g["episodes"])
        g["unnamed"] = any(e["chosen_title"] == identify.NO_SERIES_TITLE for e in g["episodes"])
        numbers = [(e["season"], e["episode"]) for e in g["episodes"]]
        g["repeated"] = len(numbers) != len(set(numbers))
        g["confirmed"] = all(e["tmdb_id"] for e in g["episodes"])
    result.sort(key=lambda g: g["title"].lower())
    return result


def _file_meta_map(items):
    return {it["id"]: filemeta.display_info(it) for it in items}


def _target_map(items, defaults):
    cache = {}  # memoiza listados de carpeta para no re-listar la misma N veces
    return {it["id"]: targets.inspect(it, defaults[it["id"]], _folder_cache=cache)
            for it in items}


def _dedup_state():
    raw = db.get_setting(DEDUP_STATUS_KEY, "")
    if not raw:
        return {}
    try:
        state = json.loads(raw)
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _dedup_notice():
    state = _dedup_state()
    if not state:
        return {
            "visible": False,
            "running": False,
            "deleted": 0,
            "errors": 0,
            "done": 0,
            "total": 0,
            "groups_total": 0,
            "groups_done": 0,
            "skipped_groups": 0,
            "current": "",
            "last_error": "",
        }

    running = bool(state.get("running"))
    visible = running or bool(state.get("message"))

    state["running"] = running
    state["visible"] = visible
    state.setdefault("deleted", 0)
    state.setdefault("errors", 0)
    state.setdefault("done", 0)
    state.setdefault("total", 0)
    state.setdefault("groups_total", 0)
    state.setdefault("groups_done", 0)
    state.setdefault("skipped_groups", 0)
    state.setdefault("current", "")
    state.setdefault("last_error", "")
    return state


def _set_dedup_state(state):
    db.set_setting(DEDUP_STATUS_KEY, json.dumps(state or {}, ensure_ascii=False))


def _delete_dup_state():
    raw = db.get_setting(DELETE_DUP_STATUS_KEY, "")
    if not raw:
        return {}
    try:
        state = json.loads(raw)
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _delete_dup_notice():
    state = _delete_dup_state()
    if not state:
        return {"visible": False, "running": False}

    running = bool(state.get("running"))
    state["running"] = running
    state["visible"] = running or bool(state.get("message"))
    return state


def _set_delete_dup_state(state):
    db.set_setting(DELETE_DUP_STATUS_KEY, json.dumps(state or {}, ensure_ascii=False))


def _scan_state():
    raw = db.get_setting(SCAN_STATUS_KEY, "")
    if not raw:
        return {}
    try:
        state = json.loads(raw)
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _scan_notice():
    state = _scan_state()
    if not state:
        return {"visible": False, "running": False}
    running = bool(state.get("running"))
    state["running"] = running
    state["visible"] = running or bool(state.get("message"))
    state.setdefault("message", "")
    state.setdefault("seen", 0)
    state.setdefault("new_pending", 0)
    return state


def _set_scan_state(state):
    db.set_setting(SCAN_STATUS_KEY, json.dumps(state or {}, ensure_ascii=False))


def _recover_scan_state():
    state = _scan_state()
    if state.get("running"):
        state.update({
            "running": False,
            "finished_at": _now(),
            "message": "El escaneo anterior se interrumpio al reiniciar la app. Pulsa Buscar ahora para intentarlo de nuevo.",
        })
        _set_scan_state(state)


def _recover_catalog_state():
    """Si el contenedor se reinició a mitad de una importación/actualización
    del catálogo, el aviso 'Actualizando catálogo...' se quedaba pegado para
    siempre (CATALOG_LOCK es nuevo en cada arranque, pero el mensaje guardado
    seguía diciendo 'running'). Lo limpiamos al arrancar."""
    state = catalog.status()
    if state.get("running"):
        catalog.set_status({
            "running": False,
            "message": "La actualización anterior se interrumpió al reiniciar la app. Vuelve a pulsar el botón para intentarlo de nuevo.",
        })


def _recover_health_state():
    """Igual que _recover_catalog_state pero para el análisis de Salud."""
    state = health.status()
    if state.get("running"):
        health.set_status({
            "running": False,
            "message": "El análisis anterior se interrumpió al reiniciar la app. Vuelve a pulsar Analizar.",
        })


def _base_context():
    scan_notice = _scan_notice()
    local_metadata_notice = _local_metadata_notice()
    catalog_notice = catalog.status()
    return {
        "scan_notice": scan_notice,
        "scan_running": bool(scan_notice.get("running")),
        "local_metadata_notice": local_metadata_notice,
        "local_metadata_running": bool(local_metadata_notice.get("running")),
        "catalog_notice": catalog_notice,
        "catalog_running": bool(catalog_notice.get("running")),
        "activity": _activity(scan_notice, local_metadata_notice, catalog_notice),
    }


def _activity(scan_notice=None, local_metadata_notice=None, catalog_notice=None):
    """Resumen barato del estado para que la página sondee en vez de recargarse
    entera cada pocos segundos. `active` indica si hay algo en curso (y por tanto
    conviene seguir mirando); `sig` cambia solo cuando algo relevante cambió, de
    modo que el navegador recarga una vez (al terminar) y no en cada tick."""
    scan_notice = scan_notice if scan_notice is not None else _scan_notice()
    local_notice = local_metadata_notice if local_metadata_notice is not None else _local_metadata_notice()
    catalog_notice = catalog_notice if catalog_notice is not None else catalog.status()
    dedup = _dedup_notice()
    delete_dup = _delete_dup_notice()
    processing = db.count_processing()
    counts = db.pending_counts()

    health_notice = health.status()
    comp_notice = comparator.status()
    running_jobs = []
    if processing:
        running_jobs.append("moviendo archivos")
    if dedup.get("running"):
        running_jobs.append("limpiando duplicados")
    if delete_dup.get("running"):
        running_jobs.append("verificando duplicado")
    if scan_notice.get("running"):
        running_jobs.append("buscando descargas nuevas")
    if local_notice.get("running"):
        running_jobs.append("generando metadata local")
    if catalog_notice.get("running"):
        running_jobs.append("actualizando catálogo")
    if health_notice.get("running"):
        running_jobs.append("analizando biblioteca")
    if comp_notice.get("running"):
        running_jobs.append("escaneando en Comparador")
    active = bool(running_jobs)
    sig = "|".join(str(x) for x in [
        processing, sum(counts.values()),
        dedup.get("running"), dedup.get("done"), dedup.get("deleted"), dedup.get("errors"),
        delete_dup.get("running"), delete_dup.get("message"),
        scan_notice.get("running"), scan_notice.get("message"),
        local_notice.get("running"), local_notice.get("done"), local_notice.get("errors"),
        catalog_notice.get("running"), catalog_notice.get("done"), catalog_notice.get("message"),
        health_notice.get("running"), health_notice.get("message"),
    ])
    return {
        "active": active,
        "sig": sig,
        # Varias tareas pesadas corriendo a la vez compiten por el CPU/disco
        # modesto del NAS. No las bloqueamos (a veces es legítimo), pero
        # avisamos con claridad para que el usuario sepa por qué todo se
        # siente lento y pueda esperar a que termine una antes de la otra.
        "running_jobs": running_jobs,
        "multiple_running": len(running_jobs) > 1,
    }


@app.get("/api/status")
def api_status():
    """Estado ligero para el sondeo del front (no renderiza HTML pesado)."""
    _maybe_reconcile_pending_moves()
    return _activity()


def _start_scan_job():
    started_at = _now()
    with SCAN_LOCK:
        current = _scan_state()
        if current.get("running"):
            return False
        before_counts = db.pending_counts()
        before_total = sum(before_counts.values())
        state = {
            "running": True,
            "started_at": started_at,
            "message": "Buscando archivos nuevos en la carpeta de descargas...",
            "seen": 0,
            "new_pending": 0,
        }
        _set_scan_state(state)

    def worker():
        try:
            seen = watcher.scan_once()
            _refresh_series_lists()
            after_counts = db.pending_counts()
            after_total = sum(after_counts.values())
            new_pending = max(0, after_total - before_total)
            if new_pending:
                message = f"Escaneo terminado: {new_pending} pendiente(s) nuevo(s). Revise {seen} archivo(s)."
            else:
                message = f"Escaneo terminado: revise {seen} archivo(s). No encontre pendientes nuevos."
            _set_scan_state({
                "running": False,
                "started_at": started_at,
                "finished_at": _now(),
                "message": message,
                "seen": seen,
                "new_pending": new_pending,
            })
        except Exception as exc:
            _set_scan_state({
                "running": False,
                "started_at": started_at,
                "finished_at": _now(),
                "message": f"No se pudo completar el escaneo: {exc}",
                "error": str(exc),
            })

    threading.Thread(target=worker, daemon=True).start()
    return True


def _local_metadata_state():
    raw = db.get_setting(LOCAL_METADATA_STATUS_KEY, "")
    if not raw:
        return {}
    try:
        state = json.loads(raw)
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _local_metadata_notice():
    state = _local_metadata_state()
    if not state:
        return {"visible": False, "running": False}
    running = bool(state.get("running"))
    state["running"] = running
    state["visible"] = running or bool(state.get("message"))
    state.setdefault("message", "")
    state.setdefault("done", 0)
    state.setdefault("total", 0)
    state.setdefault("errors", 0)
    state.setdefault("current", "")
    return state


def _set_local_metadata_state(state):
    db.set_setting(LOCAL_METADATA_STATUS_KEY, json.dumps(state or {}, ensure_ascii=False))


def _recover_local_metadata_state():
    state = _local_metadata_state()
    if state.get("running"):
        state.update({
            "running": False,
            "finished_at": _now(),
            "message": "La generacion anterior de metadata local se interrumpio al reiniciar la app.",
        })
        _set_local_metadata_state(state)


def _start_local_metadata_job():
    started_at = _now()
    with LOCAL_METADATA_LOCK:
        current = _local_metadata_state()
        if current.get("running"):
            return False
        items = [
            it for it in db.list_items(status="done")
            if it["media_type"] in ("movie", "series") and it["dest_path"]
        ]
        state = {
            "running": True,
            "started_at": started_at,
            "message": "Generando .nfo, posters y miniaturas locales para lo ya movido...",
            "done": 0,
            "total": len(items),
            "errors": 0,
            "current": "",
        }
        _set_local_metadata_state(state)

    def worker():
        done = 0
        errors = 0
        _set_local_metadata_state({
            "running": True,
            "started_at": started_at,
            "message": "Esperando turno: el NAS solo hara una tarea pesada a la vez.",
            "done": done,
            "total": len(items),
            "errors": errors,
            "current": "",
        })
        _wait_for_move_queue_to_clear()
        with IO_LOCK:
            for item in items:
                current = item["dest_path"] or item["filename"]
                try:
                    if item["dest_path"] and os.path.exists(item["dest_path"]):
                        organizer.write_metadata(item, item["dest_path"])
                    else:
                        errors += 1
                except Exception:
                    errors += 1
                done += 1
                _set_local_metadata_state({
                    "running": True,
                    "started_at": started_at,
                    "message": "Generando metadata local...",
                    "done": done,
                    "total": len(items),
                    "errors": errors,
                    "current": current,
                })

        _set_local_metadata_state({
            "running": False,
            "started_at": started_at,
            "finished_at": _now(),
            "message": (
                f"Metadata local terminada: {done - errors} archivo(s) procesado(s), "
                f"{errors} con problema."
            ),
            "done": done,
            "total": len(items),
            "errors": errors,
            "current": "",
        })

    threading.Thread(target=worker, daemon=True).start()
    return True


def _start_dedup_job(item_ids, scope):
    started_at = _now()
    scope_label = "de esta serie" if scope == "series" else "de toda la biblioteca pendiente"
    with DEDUP_LOCK:
        current = _dedup_state()
        if current.get("running"):
            return False
        state = {
            "running": True,
            "scope": scope,
            "started_at": started_at,
            "item_count": len(item_ids),
            "message": (
                f"Preparando el borrado de duplicados idénticos {scope_label}. "
                "Se irá mostrando el avance mientras calcula SHA-256."
            ),
            "deleted": 0,
            "errors": 0,
            "done": 0,
            "total": 0,
            "groups_total": 0,
            "groups_done": 0,
            "skipped_groups": 0,
            "current": "",
            "last_error": "",
        }
        _set_dedup_state(state)

    def worker():
        def push(update):
            state.update(update or {})
            _set_dedup_state(dict(state))

        try:
            state.update({
                "message": "Esperando turno: el NAS solo hara una tarea pesada a la vez.",
                "phase": "waiting",
            })
            _set_dedup_state(dict(state))
            _wait_for_move_queue_to_clear()
            with IO_LOCK:
                result = duplicates.delete_all_exact_duplicates(item_ids, progress=push)
            state.update({
                "running": False,
                "scope": scope,
                "started_at": started_at,
                "finished_at": _now(),
                "item_count": len(item_ids),
                "deleted": result.get("deleted", 0),
                "errors": result.get("errors", 0),
                "done": result.get("done", 0),
                "total": result.get("total", 0),
                "groups_total": result.get("groups_total", 0),
                "groups_done": result.get("groups_done", result.get("groups_total", 0)),
                "skipped_groups": result.get("skipped_groups", 0),
                "last_error": result.get("last_error", ""),
                "message": result.get("message", "Limpieza terminada."),
                "phase": result.get("phase", "done"),
            })
            _set_dedup_state(dict(state))
        except Exception as exc:
            state.update({
                "running": False,
                "scope": scope,
                "started_at": started_at,
                "finished_at": _now(),
                "item_count": len(item_ids),
                "deleted": state.get("deleted", 0),
                "message": f"No se pudo limpiar duplicados: {exc}",
                "last_error": str(exc),
                "phase": "error",
            })
            _set_dedup_state(dict(state))

    threading.Thread(target=worker, daemon=True).start()
    return True


def _start_delete_dup_job(item_id):
    started_at = _now()
    with DELETE_DUP_LOCK:
        current = _delete_dup_state()
        if current.get("running"):
            return False
        item = db.get_item(item_id)
        if item:
            db.update_item(item_id, error=None)
        _set_delete_dup_state({
            "running": True,
            "item_id": item_id,
            "started_at": started_at,
            "message": "Verificando SHA-256 y borrando solo si es un duplicado idéntico.",
        })

    def worker():
        try:
            _set_delete_dup_state({
                "running": True,
                "item_id": item_id,
                "started_at": started_at,
                "message": "Esperando turno: el NAS solo hara una tarea pesada a la vez.",
            })
            _wait_for_move_queue_to_clear()
            with IO_LOCK:
                ok, message = duplicates.delete_exact_duplicate(item_id)
            item = db.get_item(item_id)
            if not ok and item:
                db.update_item(item_id, error=message)
            _set_delete_dup_state({
                "running": False,
                "item_id": item_id,
                "started_at": started_at,
                "finished_at": _now(),
                "ok": ok,
                "message": message,
            })
        except Exception as exc:
            item = db.get_item(item_id)
            if item:
                db.update_item(item_id, error=f"No se pudo borrar el duplicado: {exc}")
            _set_delete_dup_state({
                "running": False,
                "item_id": item_id,
                "started_at": started_at,
                "finished_at": _now(),
                "ok": False,
                "message": f"No se pudo borrar el duplicado: {exc}",
            })

    threading.Thread(target=worker, daemon=True).start()
    return True


@app.get("/tab/{media_type}", response_class=HTMLResponse)
def tab(request: Request, media_type: str, dedup: int = 0):
    _maybe_reconcile_pending_moves()
    # Mostramos lo pendiente y lo que se está moviendo (para ver el progreso).
    processing = db.list_items(status="processing", media_type=media_type)
    pending = db.list_items(status="pending", media_type=media_type)
    items = processing + pending
    dedup_notice = _dedup_notice()
    delete_dup_notice = _delete_dup_notice()

    if media_type == "series":
        # Series: una tarjeta por serie, expandible con sus episodios.
        groups = _group_series(items)
        _refresh_series_lists([e["tmdb_id"] for g in groups for e in g["episodes"] if e["tmdb_id"]])
        owned_map = catalog.owned_episode_map() if groups else {}
        for g in groups:
            # Cómo quedará la serie al mover: solo si está confirmada y tiene nombre.
            g["gaps"] = (catalog.pending_gaps(g["episodes"][0]["tmdb_id"], g["episodes"], owned_map)
                         if g["confirmed"] and not g["unnamed"] else None)
        target_map = {}
        for g in groups:
            g["target"] = targets.inspect_many(g["episodes"], g["default_base"])
            g["duplicate_groups"] = duplicates.comparison_groups(g["episodes"])
            g["target_exact_pending_ids"] = []
            g["target_unsafe_exact_count"] = 0
            _folder_cache = {}
            for ep in g["episodes"]:
                target = targets.inspect(ep, g["default_base"], _folder_cache=_folder_cache)
                target_map[ep["id"]] = target
                if ep["status"] == "pending" and target["exact_exists"]:
                    if target["safe_to_delete_pending"]:
                        g["target_exact_pending_ids"].append(ep["id"])
                    else:
                        g["target_unsafe_exact_count"] += 1
        return templates.TemplateResponse(request, "series.html", {
            "request": request, "tabs": TABS, "active": media_type, "page": "tabs",
            "groups": groups, "has_processing": bool(processing),
            **_base_context(),
            "dedup_notice": dedup_notice,
            "delete_dup_notice": delete_dup_notice,
            "dedup_running": bool(dedup_notice.get("running")),
            "delete_dup_running": bool(delete_dup_notice.get("running")),
            "deduping": bool(dedup), "tab_counts": db.pending_counts(),
            "file_meta": _file_meta_map(items), "duplicate_map": duplicates.analyze(items),
            "target_map": target_map,
        })

    leaves = {it["id"]: organizer.leaf_path(it) for it in items}
    defaults = {it["id"]: (it["dest_folder"] or organizer.default_base(it["media_type"]))
                for it in items}
    return templates.TemplateResponse(request, "index.html", {
        "request": request, "tabs": TABS, "active": media_type,
        "items": items, "page": "tabs", "tab_counts": db.pending_counts(),
        **_base_context(),
        "leaves": leaves, "defaults": defaults,
        "file_meta": _file_meta_map(items), "duplicate_map": duplicates.analyze(items),
        "duplicate_groups": duplicates.comparison_groups(items),
        "target_map": _target_map(items, defaults),
        "has_processing": bool(processing),
        "dedup_notice": dedup_notice,
        "dedup_running": bool(dedup_notice.get("running")),
        "delete_dup_notice": delete_dup_notice,
        "delete_dup_running": bool(delete_dup_notice.get("running")),
    })


@app.get("/api/folders")
def api_folders(path: str = ""):
    """Devuelve las subcarpetas de `path` para el navegador de carpetas (árbol)."""
    return folders.browse(path)


@app.get("/api/target-check")
def api_target_check(ids: str = "", dest_folder: str = ""):
    """Comprueba si el destino elegido ya tiene archivos sin mover nada."""
    base = dest_folder.strip()
    item_ids = []
    for raw in ids.split(","):
        raw = raw.strip()
        if raw.isdigit():
            item_ids.append(int(raw))
    items = [db.get_item(item_id) for item_id in item_ids]
    items = [it for it in items if it]
    if not base or not items:
        return {"ok": False, "html": ""}
    if not folders.within_roots(base):
        return {"ok": False, "html": "<div class=\"target-warning target-warning-strong\"><strong>Destino no permitido</strong><span>La carpeta está fuera de las raíces configuradas.</span></div>"}
    summary = targets.inspect_many(items, base)
    return {"ok": True, "html": _target_check_html(summary)}


def _target_check_html(summary):
    examples = html.escape(", ".join(summary["examples"]))
    if summary["exact_count"]:
        plural = "s" if summary["exact_count"] != 1 else ""
        if summary.get("unsafe_exact_count"):
            unsafe_plural = "s" if summary["unsafe_exact_count"] != 1 else ""
            return (
                '<div class="target-warning target-warning-strong">'
                '<strong>Destino sospechoso</strong>'
                f'<span>{summary["unsafe_exact_count"]} archivo{unsafe_plural} final{unsafe_plural} existe{"" if summary["unsafe_exact_count"] == 1 else "n"}, '
                'pero no se pudo confirmar que sea igual al pendiente. No borres el pendiente hasta comparar.'
                + (f' Ejemplo: {examples}.' if examples else '')
                + '</span></div>'
            )
        return (
            '<div class="target-info">'
            '<strong>Ya hay copia igual en biblioteca</strong>'
            f'<span>{summary["exact_count"]} archivo{plural} final{plural} ya existe{"" if summary["exact_count"] == 1 else "n"}. '
            'Puedes comparar o borrar solo la copia pendiente de descargas.'
            + (f' Ejemplo: {examples}.' if examples else '')
            + '</span></div>'
        )
    if summary["folder_count"]:
        plural = "s" if summary["folder_count"] != 1 else ""
        return (
            '<div class="target-warning">'
            '<strong>Ya hay contenido en esa carpeta</strong>'
            f'<span>{summary["folder_count"]} destino{plural} tiene{"" if summary["folder_count"] == 1 else "n"} archivos de medios. '
            + (f'Ejemplo: {examples}.' if examples else 'Revisa antes de mover.')
            + '</span></div>'
        )
    return ""


CATALOG_VIEWS = ("series", "peliculas", "sagas", "revisar", "descubrir", "carpetas")


@app.get("/catalog", response_class=HTMLResponse)
def catalog_page(request: Request, view: str = "series", q: str = ""):
    """Catálogo: lo que tienes, por pestañas."""
    _maybe_refresh_library()
    # Solo se arma la pestaña abierta: las demás no se cargan.
    view = view if view in CATALOG_VIEWS else "series"
    dedup_notice = _dedup_notice()
    delete_dup_notice = _delete_dup_notice()
    cat = catalog.build_catalog()
    return templates.TemplateResponse(request, "catalog.html", {
        "request": request,
        "tabs": TABS,
        "active": "catalog",
        "page": "catalog",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "view": view,
        "q": q,
        "results": catalog.search(q),
        "checking": _refresh_series_lists(),
        "catalog": cat,
        "discover": catalog.build_discover() if view == "descubrir" else None,
        # library_dups y by_folder ahora vienen del mismo catalog_rows que
        # build_catalog() ya leyó (comparten su caché de 15s) en vez de
        # recorrer la tabla de nuevo en cada carga de la página.
        "library_dups": cat.get("library_dups", []),
        "by_folder": cat.get("by_folder", []),
        "suggested_roots": catalog.suggested_roots(),
        "dedup_running": bool(dedup_notice.get("running")),
        "delete_dup_running": bool(delete_dup_notice.get("running")),
    })


@app.get("/catalog/search", response_class=HTMLResponse)
def catalog_search(request: Request, q: str = ""):
    """Fragmento del buscador: se pide mientras se escribe."""
    return templates.TemplateResponse(request, "search_panel.html", {
        "request": request,
        "results": catalog.search(q),
    })


@app.post("/catalog/series/check")
def catalog_series_check(tmdb_id: int = Form(0)):
    """«Revisar ahora»: pide la lista de capítulos de una serie a TMDB."""
    aviso = ""
    if tmdb_id:
        if not tmdb.configured():
            aviso = "&aviso=sin_clave"
        elif not catalog.fetch_series_detail(tmdb_id):
            aviso = "&aviso=sin_respuesta"
    return RedirectResponse(f"/catalog/series?tmdb_id={tmdb_id}{aviso}", status_code=303)


@app.get("/faltantes", response_class=HTMLResponse)
def missing_page(request: Request):
    """Lista de compras: todas las películas y episodios que faltan, juntos."""
    _maybe_refresh_library()
    return templates.TemplateResponse(request, "missing.html", {
        "request": request,
        "tabs": TABS,
        "active": "missing",
        "page": "catalog",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "missing": catalog.build_missing(),
        "checking": _refresh_series_lists(),
    })


def _duracion(segundos):
    """«3 min», «1 h 20 min» a partir de segundos (vacío si no se sabe)."""
    try:
        segundos = int(segundos)
    except (TypeError, ValueError):
        return ""
    if segundos <= 0 or segundos > 604800:
        return ""
    if segundos < 90:
        return f"{segundos} s"
    if segundos < 5400:
        return f"{round(segundos / 60)} min"
    return f"{segundos // 3600} h {(segundos % 3600) // 60} min"


def _maybe_refresh_library(max_age=900, enrich=10):
    """Revisa en segundo plano las carpetas ya importadas, como mucho cada 15 min.

    Sin esto, un archivo agregado al NAS después de la última importación no se
    ve: la app lo daría por faltante aunque el usuario lo tenga.
    """
    with _LIB_REFRESH_LOCK:
        if _lib_refresh["running"] or (time.time() - _lib_refresh["last"] < max_age):
            return False
        if os.environ.get("NAS_AUTO_REFRESH") == "0":
            return False
        _lib_refresh["running"] = True

    def run():
        try:
            result = catalog.refresh_imported_roots(enrich_limit=enrich)
            _lib_refresh["message"] = result.get("message", "")
        except Exception as exc:  # noqa: BLE001 - nunca tumbar la web por esto
            _lib_refresh["message"] = f"No pude revisar la biblioteca: {exc}"
        finally:
            _lib_refresh["last"] = time.time()
            with _LIB_REFRESH_LOCK:
                _lib_refresh["running"] = False

    threading.Thread(target=run, daemon=True, name="lib-refresh").start()
    return True


def _size_label(size):
    """Tamaño legible (1,45 GB / 290 MB)."""
    try:
        size = int(size or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0:
        return ""
    for unit, step in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if size >= step:
            value = size / step
            return f"{value:.2f} {unit}".replace(".", ",") if value < 10 else f"{value:.0f} {unit}"
    return f"{size} B"


@app.get("/descargas/episodios")
def download_episodes(tmdb_id: int = 0):
    """Capítulos que le faltan a una serie (para pintar los botones de descarga)."""
    return JSONResponse({"episodes": downloads.missing_episodes(tmdb_id)})


def _option_details(options, workers=6, wait=12):
    """Ficha (carátula/sinopsis) de cada opción, en paralelo y sin bloquearse.

    Si una página tarda o falla, esa opción queda sin ficha y las demás se pintan.
    """
    fichas = [{} for _ in options]
    if not options:
        return fichas
    pool = ThreadPoolExecutor(max_workers=min(workers, len(options)))
    try:
        futures = {pool.submit(sources.details, o.get("page") or ""): i
                   for i, o in enumerate(options)}
        for future in as_completed(futures, timeout=wait):
            i = futures[future]
            try:
                fichas[i] = future.result() or {}
            except Exception:  # noqa: BLE001 - una ficha rota no rompe la página
                fichas[i] = {}
    except Exception:  # noqa: BLE001 - se quedó sin tiempo: se usa lo que haya
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return fichas


@app.post("/descargas/buscar")
def download_search(tmdb_id: int = Form(0), season: int = Form(0), episode: int = Form(0),
                    q: str = Form(""), title: str = Form(""), year: int = Form(0),
                    kind: str = Form("series"), todos: int = Form(0)):
    """Busca opciones para un capítulo (o una película) y las devuelve ordenadas."""
    if kind in ("movie", "any"):
        if kind == "any":
            found = downloads.search_anything(title, kinds=("movie", "series"))
        else:
            found = downloads.search_movie(title, year or None, extra=q.strip(), kinds=("movie",))
    else:
        found = downloads.search_episode(tmdb_id, season, episode, extra=q.strip())
    top = found["options"][:40]
    # La ficha (carátula, sinopsis, año, género) se pide solo a las fuentes que la
    # tienen (EliteTorrent). Nyaa/Sukebei/TPB ya traen semillas y tamaño en el
    # listado; pedir 40 fichas sería tiempo perdido.
    # Las que no tienen ficha (las de RSS) van con la página vacía: `details("")`
    # devuelve {} al instante y la lista queda alineada con `top`.
    fichas = _option_details([{"page": o.get("page") if o.get("has_details", True) else ""}
                              for o in top])
    options = []
    for option, ficha in zip(top, fichas):
        item = dict(option)
        item["audio_label"] = downloads.AUDIO_LABEL.get(option.get("audio") or "", "")
        item["size_label"] = _size_label(option.get("size"))
        for key in ("poster", "synopsis", "genres", "year", "subtitles"):
            if ficha.get(key):
                item[key] = ficha[key]
        item["source"] = option.get("source") or "elitetorrent"
        item["source_label"] = option.get("source_label") or "EliteTorrent"
        for key in ("seeds", "peers", "added", "link", "page", "sources", "pack", "covers",
                    "multi"):
            if option.get(key) not in (None, "", 0):
                item[key] = option[key]
        item["adulto"] = bool(option.get("adult")) or downloads.is_adult(
            option.get("title"), ficha.get("genres"))
        options.append(item)
    # Porno/hentai: por las palabras del título, el género de la ficha, o porque el
    # usuario pulsó «Cualquier idioma». Se reordena estable: subtitulado primero y
    # lo demás en el orden que ya traía (nada se descarta).
    adult = bool(todos) or bool(found.get("adulto")) or (
        bool(options) and sum(1 for o in options if o.get("adulto")) * 2 >= len(options))
    if adult:
        options.sort(key=lambda o: downloads.ADULT_AUDIO_RANK.get(o.get("audio") or "", 3))
    return JSONResponse({"options": options, "queries": found["queries"], "titles": found["titles"],
                         "adulto": adult, "audio_hint": downloads.audio_hint(adult),
                         "todos": bool(todos),
                         "por_fuente": found.get("por_fuente") or {},
                         "mensaje": found.get("mensaje") or ""})


@app.post("/descargas/paquete")
def download_pack(tmdb_id: int = Form(0), season: int = Form(0)):
    """El paquete de una temporada (o de la serie entera), haya huecos o no.

    Lo usa «⬇ Serie completa» y «⬇ Temporada» de la ficha de serie: una serie que
    ya está completa no tiene huecos, y aun así se puede querer en otro idioma.
    """
    if not tmdb_id:
        return JSONResponse({"options": [], "mensaje": "Falta la serie."})
    found = downloads.search_pack(tmdb_id, season or None)
    options = []
    for option in found["options"][:20]:
        item = dict(option)
        item["audio_label"] = downloads.AUDIO_LABEL.get(option.get("audio") or "", "")
        item["size_label"] = _size_label(option.get("size"))
        item["source"] = option.get("source") or "elitetorrent"
        item["source_label"] = option.get("source_label") or "EliteTorrent"
        options.append(item)
    return JSONResponse({"options": options, "titles": found["titles"],
                         "por_fuente": found["por_fuente"], "mensaje": found["mensaje"]})


@app.post("/descargas/enviar")
def download_send(tmdb_id: int = Form(0), season: int = Form(0), episode: int = Form(0),
                  kind: str = Form("series"), page: str = Form(""), title: str = Form(""),
                  quality: str = Form(""), audio: str = Form(""), size: int = Form(0),
                  link: str = Form(""), pack: int = Form(0), covers: int = Form(0)):
    """Manda la opción elegida al descargador (JDownloader o qBittorrent)."""
    option = {"source": "elitetorrent", "page": page, "title": title, "quality": quality,
              "audio": audio, "size": size, "kind": kind, "link": link}
    if pack:
        # Lo que el panel ya sabía (es un paquete que cubre N huecos) no se pierde:
        # sin esto el envío se anotaba como un capítulo y se le pegaba «T05E28».
        option["pack"] = True
        option["covers"] = int(covers or 0)
    return JSONResponse(downloads.send(option, kind=kind, tmdb_id=tmdb_id or None,
                                       season=season or None, episode=episode or None,
                                       link=link or None))


@app.post("/descargas/probar")
def download_test():
    """Prueba el motor de descarga configurado (sin descargar nada)."""
    return JSONResponse(downloads.test_sender())


@app.get("/descargas/detectar")
def download_detect():
    """Busca la carpeta `folderwatch` de JDownloader en el NAS."""
    return JSONResponse({"folders": downloads.find_folderwatch()})


@app.post("/descargas/limpiar")
def download_clean():
    """Borra las marcas viejas: «no encontrado» de la versión anterior y envíos
    que qBittorrent no tiene. Se puede pedir a mano; también corre al arrancar."""
    return JSONResponse(downloads.limpiar())


@app.get("/descargas/rescatar")
def download_rescue():
    """Cambia los torrents muertos (0 semillas, 0 bytes) por otra copia con semillas.

    No es un adorno: el sitio da copias sin nadie compartiendo y eso deja el
    capítulo en 0.0 % para siempre. Corre solo cada 10 minutos mientras se pueda
    (Dota cerrado), y también se puede pedir a mano desde Descargas.
    """
    return JSONResponse(downloads.rescatar())


RESCATE_LOCK = threading.Lock()
RESCATE_HILO = {"started": False}


def _start_rescate():
    """Vigía que reemplaza los torrents muertos (uno por app, cada 10 min)."""
    with RESCATE_LOCK:
        if RESCATE_HILO["started"]:
            return
        RESCATE_HILO["started"] = True

    def bucle():
        while True:
            try:
                if dota.enabled() and not dota.playing():
                    downloads.rescatar()
            except Exception:  # noqa: BLE001 - el vigía nunca debe morir
                pass
            time.sleep(600)

    threading.Thread(target=bucle, name="nas-rescate", daemon=True).start()


@app.get("/descargas/lista")
def download_list(limit: int = 20):
    """Lo último que se mandó a descargar (para el panel)."""
    rows = []
    for row in db.list_downloads(max(1, min(limit, 100))):
        item = dict(row)
        item["size_label"] = _size_label(item.get("size"))
        item["audio_label"] = downloads.AUDIO_LABEL.get(item.get("audio") or "", "")
        rows.append(item)
    return JSONResponse({"downloads": rows})


@app.post("/descargas/lote")
def download_batch(tmdb_id: int = Form(0), season: int = Form(0), episodes: str = Form(""),
                   force: int = Form(0)):
    """Baja de una vez lo que falta de una temporada (o de la serie entera).

    Capítulo por capítulo se pedía a mano; con temporadas de 20 huecos eso no se
    hace. Manda a la vez los que tienen opciones y dice cuáles no (y por qué).
    """
    if not tmdb_id:
        return JSONResponse({"ok": False, "mensaje": "Falta la serie.",
                             "enviados": [], "sin_opciones": [], "ya": []})
    lista = [int(x.strip()) for x in (episodes or "").split(",") if x.strip().isdigit()]
    return JSONResponse(downloads.lote(tmdb_id, season or None, lista or None,
                                       force=bool(force)))


@app.post("/descargas/enlace")
def download_by_link(link: str = Form(""), name: str = Form("")):
    """Pegar un enlace a mano: imán, .torrent o un archivo directo (http)."""
    return JSONResponse(downloads.send_link(link, name))


@app.get("/version")
def app_version():
    """Con qué commit se construyó la imagen que está corriendo.

    Es la forma de garantizar que se reconstruyó con LO ÚLTIMO: el despliegue
    baja `latest`, y aquí se ve el sello del build (lo pone GitHub Actions).
    """
    return {"build": (os.environ.get("NAS_BUILD") or "sin-sello")[:12],
            "ytdlp": video_dl.disponible()}


@app.get("/descargas/fuentes")
def download_sources(q: str = ""):
    """¿Qué fuentes responden desde el NAS? Con números, no con fe.

    Cada botón Bajar pregunta a cuatro sitios; si uno está caído o el nombre no
    aparece, la app dice qué pasó. Esto lo mide aquí, donde corre la app, porque
    la conexión del NAS no es la del PC.
    """
    return JSONResponse({"query": q or "big bang theory S07E06",
                         "fuentes": sources.probe(q)})


@app.get("/dota")
def dota_state():
    """¿Hay partida? (lo muestra Descargas y lo consulta el agente del PC)."""
    return JSONResponse(dota.state())


@app.post("/dota")
def dota_report(playing: int = Form(0), device: str = Form("")):
    """Cada máquina avisa cada minuto si `dota2.exe` está abierto.

    `device` es el nombre de la máquina (el PC de escritorio, el portátil…): si
    cualquiera está jugando, la app pausa. Hoy solo hay un agente instalado
    (`dota_agent.py` + tarea programada); si Ronald juega en el portátil, se
    instala el mismo archivo allá y avisa con su propio nombre.
    """
    return JSONResponse(dota.report(bool(playing), device))


@app.get("/catalog/series", response_class=HTMLResponse)
def catalog_series_page(request: Request, tmdb_id: int = 0, aviso: str = ""):
    """Detalle de una serie: qué capítulos tienes y cuáles faltan, por temporada."""
    checking = _refresh_series_lists([tmdb_id]) if tmdb_id else 0
    show = catalog.series_episode_detail(tmdb_id)
    return templates.TemplateResponse(request, "catalog_series.html", {
        "request": request,
        "tabs": TABS,
        "active": "catalog",
        "page": "catalog",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "show": show,
        "checking": checking,
        "aviso": aviso,
    })


@app.get("/catalog/fix", response_class=HTMLResponse)
def catalog_fix_page(request: Request, path: str = "", media_type: str = "movie", q: str = ""):
    media_type = media_type if media_type in ("movie", "series") else "movie"
    row = db.get_catalog_file_by_path(path) if path else None
    results = catalog.search_candidates(q, media_type) if q.strip() else []
    return templates.TemplateResponse(request, "catalog_fix.html", {
        "request": request,
        "tabs": TABS,
        "active": "catalog",
        "page": "catalog",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "row": row,
        "path": path,
        "results": results,
        "q": q,
        "media_type": media_type,
        "tmdb_configured": tmdb.configured(),
    })


@app.post("/catalog/fix/apply")
def catalog_fix_apply(path: str = Form(...), tmdb_id: int = Form(...), media_type: str = Form("movie")):
    ok, message = catalog.apply_manual_match(path, tmdb_id, media_type)
    catalog.set_status({"running": False, "message": message})
    return RedirectResponse("/catalog?view=revisar", status_code=303)


@app.post("/catalog/set-lang")
def catalog_set_lang(path: str = Form(...), lang_tag: str = Form("")):
    """Permite marcar el idioma real o estado ('Latino', 'Castellano', 'Dual',
    'Inglés', 'Por mejorar') de una película en el Catálogo."""
    ok, message = catalog.set_catalog_language(path, lang_tag)
    catalog.set_status({"running": False, "message": message})
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/refresh")
def catalog_refresh():
    """Revisión rápida: quita del catálogo lo que ya no existe en disco (borrado
    o movido fuera de la app), sin volver a consultar TMDB. Redirige de vuelta
    a donde estaba el usuario (útil tras borrar un duplicado, p.ej.)."""
    result = catalog.refresh_existing()
    catalog.set_status({
        "running": False,
        "message": f"Vista actualizada: revisados {result['checked']}, quitados {result['removed']} que ya no existen.",
    })
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/retry-unmatched")
def catalog_retry_unmatched():
    """Reinicia los intentos de TMDB agotados para lo que sigue sin reconocer.

    Útil tras una mejora en la búsqueda: lo que falló antes se había quedado
    sin reintentar nunca (para no gastar cupo en algo ya descartado). No
    vuelve a consultar TMDB por sí solo: pulsa 'Actualizar datos' después."""
    db.reset_catalog_match_attempts()
    catalog.invalidate_build()
    catalog.set_status({
        "running": False,
        "message": "Listo. Pulsa 'Actualizar datos' para reintentar lo que antes no se reconoció.",
    })
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/import")
def catalog_import(folder: str = Form(""), limit: int = Form(80)):
    started = _start_catalog_import(folder, limit)
    if not started:
        catalog.set_status({
            "running": False,
            "message": "Ya hay una actualizacion de catalogo en curso.",
        })
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/update")
def catalog_update(limit: int = Form(80)):
    started = _start_catalog_update(limit)
    if not started:
        catalog.set_status({
            "running": False,
            "message": "Ya hay una actualizacion de catalogo en curso.",
        })
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/probe")
def catalog_probe(limit: int = Form(100)):
    """Analiza con ffprobe los archivos del Catálogo para leer resolución,
    idiomas reales (Latino vs Castellano), subtítulos y duración."""
    if not CATALOG_LOCK.acquire(blocking=False):
        catalog.set_status({
            "running": False,
            "message": "Ya hay una tarea del catálogo en curso.",
        })
        return RedirectResponse("/catalog", status_code=303)
    limit = max(1, min(int(limit or 100), 500))
    catalog.set_status({
        "running": True,
        "message": "Analizando calidad, idiomas (Latino/Castellano) y duración reales...",
        "done": 0,
        "total": 0,
        "current": "",
    })

    def worker():
        try:
            def push(update):
                catalog.set_status({
                    "running": True,
                    "message": update.get("message") or "Analizando calidad e idiomas...",
                    "done": update.get("done", 0),
                    "total": update.get("total", 0),
                    "current": update.get("current", ""),
                })

            res = catalog.probe_catalog_files(limit=limit, progress=push)
            catalog.invalidate_build()
            catalog.set_status({
                "running": False,
                "message": (
                    f"Análisis técnico terminado: {res['probed']} archivo(s) inspeccionados con ffprobe."
                    if res["probed"] else
                    "Todos los archivos del catálogo ya tienen sus datos de calidad e idioma al día."
                ),
                "done": res["probed"],
                "total": res["total"],
                "current": "",
            })
        except Exception as exc:
            catalog.set_status({
                "running": False,
                "message": f"No se pudo completar el análisis técnico: {exc}",
            })
        finally:
            CATALOG_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()
    return RedirectResponse("/catalog", status_code=303)


@app.post("/catalog/delete-file")
def catalog_delete_file(path: str = Form("")):
    """Borra un archivo concreto de la biblioteca (una copia duplicada).

    Solo permite borrar dentro de las bibliotecas configuradas, por seguridad."""
    path = (path or "").strip()
    if path and catalog._within_catalog_roots(path) and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass
        db.delete_catalog_file(path)
        catalog.invalidate_build()
    return RedirectResponse("/catalog?view=revisar", status_code=303)


def _start_catalog_import(folder, limit):
    if not CATALOG_LOCK.acquire(blocking=False):
        return False
    folder = (folder or "").strip()
    limit = max(0, min(int(limit or 80), 300))
    catalog.set_status({
        "running": True,
        "message": "Importando biblioteca actual...",
        "done": 0,
        "total": 0,
        "current": folder,
    })

    def worker():
        try:
            def push(update):
                catalog.set_status({
                    "running": True,
                    "message": update.get("message") or "Importando biblioteca actual...",
                    "done": update.get("done", 0),
                    "total": update.get("total", 0),
                    "current": update.get("current", ""),
                })

            result = catalog.import_folder(folder, enrich_limit=limit, progress=push)
            # Reconocimiento automático al terminar el escaneo: antes había que
            # pulsar "Actualizar datos" aparte, y parecía que escanear "no
            # reconocía nada".
            push({"done": 0, "total": 0, "current": "", "message": "Reconociendo lo importado..."})
            catalog.backfill_series_episode_numbers()
            catalog.fix_series_folder_outliers()  # episodios 'secuestrados' por otra serie
            auto = catalog.enrich_unmatched(limit=None, progress=push)
            auto += catalog.enrich_unmatched_series(limit=None, progress=push)
            if auto:
                result["message"] = result.get("message", "") + f" Reconocidos automáticamente: {auto}."
            _refresh_series_lists()
            catalog.invalidate_build()
            catalog.set_status({
                "running": False,
                "message": result.get("message", "Importacion terminada."),
                "done": result.get("scanned", 0),
                "total": result.get("scanned", 0),
                "current": "",
            })
        except Exception as exc:
            catalog.set_status({
                "running": False,
                "message": f"No se pudo importar la biblioteca: {exc}",
            })
        finally:
            CATALOG_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


def _start_catalog_update(limit):
    if not CATALOG_LOCK.acquire(blocking=False):
        return False
    limit = max(1, min(int(limit or 80), 300))
    catalog.set_status({
        "running": True,
        "message": "Actualizando sagas y faltantes...",
        "done": 0,
        "total": 0,
        "current": "",
    })

    def worker():
        try:
            def push(update):
                catalog.set_status({
                    "running": True,
                    "message": "Actualizando sagas y faltantes...",
                    "done": update.get("done", 0),
                    "total": update.get("total", 0),
                    "current": update.get("current", ""),
                })

            catalog.backfill_series_episode_numbers()  # rellena SxxExx faltantes de importaciones viejas
            catalog.fix_series_folder_outliers()  # episodios 'secuestrados' por otra serie
            enriched = catalog.enrich_unmatched(limit=None, progress=push)  # completa todo
            enriched_series = catalog.enrich_unmatched_series(limit=None, progress=push)  # idem series
            result = catalog.update_catalog(limit=limit, progress=push)
            probed = catalog.probe_catalog_files(limit=limit, progress=push)
            catalog.update_discover(limit=len(catalog.DISCOVER_SECTIONS), progress=push)
            catalog.update_series_details(limit=max(40, limit), progress=push)
            catalog.prune_cache()  # limpia caché de cosas que ya no tienes
            catalog.invalidate_build()
            if enriched:
                result["message"] = result.get("message", "") + f" Pósters completados: {enriched}."
            if enriched_series:
                result["message"] = result.get("message", "") + f" Series reconocidas: {enriched_series}."
            if probed.get("probed"):
                result["message"] = result.get("message", "") + f" Calidad/idioma leídos: {probed['probed']}."
            catalog.set_status({
                "running": False,
                "message": result.get("message", "Catalogo actualizado."),
                "done": result.get("done", 0),
                "total": result.get("total", 0),
                "current": "",
            })
        except Exception as exc:
            catalog.set_status({
                "running": False,
                "message": f"No se pudo actualizar el catalogo: {exc}",
            })
        finally:
            CATALOG_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


# ---------------- Salud de la biblioteca ----------------

@app.get("/health", response_class=HTMLResponse)
def health_page(request: Request):
    return templates.TemplateResponse(request, "health.html", {
        "request": request,
        "tabs": TABS,
        "active": "health",
        "page": "health",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "health_notice": health.status(),
        "health_running": bool(health.status().get("running")),
        "result": health.last_result(),
        "suggested_roots": health.suggested_roots(),
    })


@app.post("/health/scan")
def health_scan(folder: str = Form("")):
    started = _start_health_scan(folder)
    if not started:
        health.set_status({"running": False, "message": "Ya hay un análisis en curso."})
    return RedirectResponse("/health", status_code=303)


def _start_health_scan(folder=""):
    if not HEALTH_LOCK.acquire(blocking=False):
        return False
    label = folder.strip() or "todas las bibliotecas"
    health.set_status({
        "running": True,
        "message": f"Revisando archivos en {label}...",
        "done": 0,
        "total": 0,
        "current": "",
    })

    def worker():
        try:
            def push(update):
                health.set_status({
                    "running": True,
                    "message": f"Revisando archivos en {label}...",
                    "done": update.get("done", 0),
                    "total": update.get("total", 0),
                    "current": update.get("current", ""),
                })

            result = health.run_scan(progress=push, folder=folder)
            if result.get("error"):
                health.set_status({"running": False, "message": result["error"]})
            else:
                n_broken = len(result.get("broken", []))
                n_orphans = len(result.get("orphans", []))
                health.set_status({
                    "running": False,
                    "message": f"Análisis terminado: {n_broken} archivo(s) rotos, {n_orphans} huérfano(s).",
                    "done": result.get("videos_checked", 0),
                    "total": result.get("videos_checked", 0),
                    "current": "",
                })
        except Exception as exc:
            health.set_status({"running": False, "message": f"No se pudo completar el análisis: {exc}"})
        finally:
            HEALTH_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


@app.post("/health/delete")
def health_delete(path: str = Form("")):
    health.delete_broken(path)
    health.refresh_message()      # el aviso de arriba se queda con el número viejo
    return RedirectResponse("/health", status_code=303)


# ---------------- Lista de deseos ----------------

@app.get("/descargas", response_class=HTMLResponse)
def downloads_page(request: Request):
    """Lo que se está bajando (con progreso) y lo que se mandó desde la app."""
    return templates.TemplateResponse(request, "descargas.html", {
        "request": request, "tabs": TABS, "active": "descargas", "page": "descargas",
        "tab_counts": db.pending_counts(), **_base_context(),
        # El que de verdad descarga, no el que dice el ajuste: `motor()` resuelve
        # «carpeta» a qBittorrent cuando JDownloader no está.
        "motor": downloads.motor(),
        "enviadas": [dict(r) for r in db.list_downloads(30)],
    })


@app.get("/descargas/qb")
def downloads_qb():
    """Estado en vivo de qBittorrent (lo consulta la página cada pocos segundos)."""
    data = downloads.qb_list()
    if data.get("ok"):
        data["salud"] = downloads.qb_health()
    # Dota 2 y las descargas directas van en la misma respuesta: la página
    # pregunta cada 5 s y no se hacen tres viajes.
    data["dota"] = dota.state()
    data["directas"] = ddl.status()
    data["videos"] = video_dl.status()
    for item in data.get("items", []):
        item["size_label"] = _size_label(item.get("size"))
        item["done_label"] = _size_label(item.get("done"))
        item["speed_label"] = (f"{item['speed'] / 1048576:.1f} MB/s" if item.get("speed")
                                else "0 B/s")
        item["eta_label"] = _duracion(item.get("eta") or 0)
    return JSONResponse(data)


@app.post("/descargas/qb")
def downloads_qb_action(hashes: str = Form(""), action: str = Form("")):
    """Pausar, reanudar, quitar una descarga o quitar los límites de velocidad."""
    if action == "sinlimite":
        return JSONResponse(downloads.qb_no_limit())
    if action == "nocola":
        return JSONResponse(downloads.qb_no_queue())
    if action == "trackers":
        return JSONResponse(downloads.qb_fix_trackers(hashes))
    return JSONResponse(downloads.qb_action(hashes, action))


@app.get("/buscar", response_class=HTMLResponse)
def search_any_page(request: Request):
    """Buscar cualquier cosa (pelicula, serie, anime…) y bajarla, sin depender de TMDB."""
    return templates.TemplateResponse(request, "buscar.html", {
        "request": request, "tabs": TABS, "active": "buscar", "page": "buscar",
        "tab_counts": db.pending_counts(), **_base_context(),
    })


@app.get("/wishlist", response_class=HTMLResponse)
def wishlist_page(request: Request, q: str = "", media_type: str = "movie"):
    media_type = media_type if media_type in ("movie", "series") else "movie"
    results = wishlist.search(q, media_type) if q.strip() else []
    items = wishlist.list_wishlist()
    existing_ids = {
        int(r["tmdb_id"]) for r in db.list_wishlist()
        if r["media_type"] == media_type
    }  # sin filtrar por owned (incluye ya obtenidos, para no reofrecerlos en resultados)
    return templates.TemplateResponse(request, "wishlist.html", {
        "request": request,
        "tabs": TABS,
        "active": "wishlist",
        "page": "wishlist",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "items": items,
        "results": results,
        "existing_ids": existing_ids,
        "q": q,
        "media_type": media_type,
        "tmdb_configured": tmdb.configured(),
    })


@app.post("/wishlist/add")
def wishlist_add(tmdb_id: int = Form(...), media_type: str = Form("movie"),
                  title: str = Form(""), year: str = Form(""),
                  poster_url: str = Form(""), overview: str = Form(""),
                  q: str = Form("")):
    try:
        year_val = int(year) if year.strip() else None
    except ValueError:
        year_val = None
    wishlist.add(tmdb_id, media_type, title, year_val, poster_url or None, overview)
    return RedirectResponse(f"/wishlist?q={quote(q)}&media_type={media_type}", status_code=303)


@app.post("/wishlist/remove")
def wishlist_remove(item_id: int = Form(...)):
    wishlist.remove(item_id)
    return RedirectResponse("/wishlist", status_code=303)


@app.get("/history", response_class=HTMLResponse)
def history(request: Request, all_done: int = 0, msg: str = "", err: str = ""):
    dedup_notice = _dedup_notice()
    delete_dup_notice = _delete_dup_notice()
    done_all = db.list_items(status="done")
    done_limit = len(done_all) if all_done else 100
    done = done_all[:done_limit]
    skipped = db.list_items(status="skipped")
    errored = db.list_items(status="error")
    return templates.TemplateResponse(request, "history.html", {
        "request": request, "tabs": TABS, "active": "history",
        "done": done, "done_total": len(done_all), "all_done": bool(all_done),
        "skipped": skipped, "errored": errored, "page": "history",
        "msg": msg, "err": err,
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "dedup_running": bool(dedup_notice.get("running")),
        "delete_dup_running": bool(delete_dup_notice.get("running")),
    })


@app.post("/item/{item_id}/retry")
def retry_item(item_id: int):
    """Devuelve un item con error u omitido a la cola de pendientes."""
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/history?err=" + quote("El registro ya no existe."), status_code=303)
    if item["status"] in ("error", "skipped"):
        db.update_item(item_id, status="pending", error=None, processed_at=None, match_attempts=0)
        catalog.invalidate_build()
    return RedirectResponse(
        "/history?msg=" + quote(f"«{item['filename']}» volvió a la bandeja de pendientes."),
        status_code=303,
    )


@app.post("/item/{item_id}/undo")
def undo_item(item_id: int):
    """Deshace un movimiento completado: devuelve el archivo a descargas y a pendiente."""
    item = db.get_item(item_id)
    if not item or item["status"] != "done":
        return RedirectResponse("/history?err=" + quote("Ese elemento no se puede deshacer."), status_code=303)
    dest_path = item["dest_path"]
    with IO_LOCK:
        ok, message = organizer.undo_move(item)
    if not ok:
        return RedirectResponse("/history?err=" + quote(message), status_code=303)
    if dest_path:
        db.delete_catalog_file(dest_path)
    db.update_item(item_id, status="pending", dest_path=None, processed_at=None, error=None)
    catalog.invalidate_build()
    _schedule_jellyfin_refresh()
    return RedirectResponse("/history?msg=" + quote(message), status_code=303)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, saved: bool = False, msg: str = ""):
    dedup_notice = _dedup_notice()
    delete_dup_notice = _delete_dup_notice()
    return templates.TemplateResponse(request, "settings.html", {
        "request": request, "tabs": TABS, "active": "settings",
        "cfg": config.as_dict(), "saved": saved, "msg": msg, "page": "settings",
        "build": os.environ.get("NAS_BUILD") or "",
        "ytdlp": video_dl.disponible(),
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "dedup_notice": dedup_notice,
        "dedup_running": bool(dedup_notice.get("running")),
        "delete_dup_running": bool(delete_dup_notice.get("running")),
    })


@app.post("/settings")
def settings_save(
    downloads_dir: str = Form(""), library_roots: str = Form(""),
    default_movie_dir: str = Form(""), default_series_dir: str = Form(""),
    default_music_dir: str = Form(""),
    tmdb_api_key: str = Form(""), jellyfin_url: str = Form(""),
    jellyfin_api_key: str = Form(""), metadata_language: str = Form("es-MX"),
    min_size_mb: str = Form("10"), junk_patterns: str = Form(""),
    probe_media_info: str = Form("false"),
    app_url: str = Form(""), ntfy_server: str = Form(""), ntfy_topic: str = Form(""),
    discord_webhook: str = Form(""), telegram_token: str = Form(""),
    telegram_chat_id: str = Form(""),
    descarga_motor: str = Form("carpeta"), jd_folderwatch: str = Form(""),
    qb_url: str = Form(""), qb_user: str = Form(""), qb_pass: str = Form(""),
    descarga_calidad: str = Form("1080P"), descarga_adulto: str = Form(""),
    descarga_fuentes: str = Form("elitetorrent,nyaa,sukebei,tpb"),
    descarga_max_gb: str = Form("0"), descarga_min_semillas: str = Form("0"),
    auto_move: str = Form(""),
    descarga_basura: str = Form("sample,trailer,muestra,teaser"),
    descarga_lote: str = Form("3"), descarga_reintento_dias: str = Form("7"),
    descarga_dota: str = Form(""),
    prowlarr_url: str = Form(""), prowlarr_key: str = Form(""),
    app_user: str = Form(""), app_pass: str = Form(""),
    ytdlp_cookies: str = Form(""), ytdlp_format: str = Form("bv*+ba/b"),
    ytdlp_extra: str = Form(""),
):
    for key, val in {
        "downloads_dir": downloads_dir, "library_roots": library_roots,
        "default_movie_dir": default_movie_dir, "default_series_dir": default_series_dir,
        "default_music_dir": default_music_dir,
        "tmdb_api_key": tmdb_api_key, "jellyfin_url": jellyfin_url,
        "jellyfin_api_key": jellyfin_api_key, "metadata_language": metadata_language,
        "min_size_mb": min_size_mb, "junk_patterns": junk_patterns,
        "probe_media_info": probe_media_info,
        "app_url": app_url, "ntfy_server": ntfy_server, "ntfy_topic": ntfy_topic,
        "discord_webhook": discord_webhook, "telegram_token": telegram_token,
        "telegram_chat_id": telegram_chat_id,
        "descarga_motor": descarga_motor, "jd_folderwatch": jd_folderwatch,
        "qb_url": qb_url, "qb_user": qb_user, "qb_pass": qb_pass,
        "descarga_calidad": descarga_calidad, "descarga_adulto": descarga_adulto,
        "descarga_fuentes": descarga_fuentes,
        "descarga_max_gb": descarga_max_gb, "descarga_min_semillas": descarga_min_semillas,
        "auto_move": "true" if auto_move else "false",
        "descarga_basura": descarga_basura, "descarga_lote": descarga_lote,
        "descarga_reintento_dias": descarga_reintento_dias,
        "descarga_dota": "true" if descarga_dota else "false",
        "prowlarr_url": prowlarr_url, "prowlarr_key": prowlarr_key,
        "app_user": app_user, "app_pass": app_pass,
        "ytdlp_cookies": ytdlp_cookies, "ytdlp_format": ytdlp_format,
        "ytdlp_extra": ytdlp_extra,
    }.items():
        config.set(key, val.strip())
    # Al guardar (p.ej. tras poner la API key) reintentamos identificar lo pendiente.
    db.reset_match_attempts()
    return RedirectResponse("/settings?saved=true", status_code=303)


@app.post("/notify/test")
def notify_test():
    """Envía una notificación de prueba a los canales configurados."""
    from . import notify as _notify
    _notify.notify("NAS Organizer", "🔔 Notificación de prueba: ¡funciona!",
                   config.get("app_url") or None)
    return RedirectResponse("/settings?saved=false&msg=Notificación de prueba enviada.",
                            status_code=303)


# ---------------- Acciones sobre items ----------------

def _redirect_to_type(media_type):
    if media_type not in ("movie", "series", "music"):
        media_type = "movie"
    return RedirectResponse(f"/tab/{media_type}", status_code=303)


CONFLICT_NOTICE = "Ya existe en destino. Compara versiones y elige cual conservar."


def _destination_exists(item, dest_folder, _folder_cache=None):
    return targets.inspect(item, dest_folder, _folder_cache=_folder_cache)["exact_exists"]


def _source_exists(item):
    try:
        return bool(item and item["original_path"] and os.path.exists(item["original_path"]))
    except (OSError, TypeError, ValueError):
        return False


def _mark_done_if_already_moved(item, dest_folder, target):
    """Cierra una ficha pendiente si el origen ya no esta y el destino esta completo."""
    if not item or not target.get("exact_exists"):
        return False
    if _source_exists(item):
        return False
    if not target.get("safe_to_delete_pending"):
        return False
    db.update_item(
        item["id"],
        dest_folder=dest_folder,
        status="done",
        dest_path=target["dest_path"],
        processed_at=_now(),
        error=None,
    )
    catalog.invalidate_build()
    _schedule_jellyfin_refresh()
    return True


def _target_detail(item):
    base = item["dest_folder"] or organizer.default_base(item["media_type"])
    return targets.inspect(item, base)


def _target_delete_safety(item, target=None):
    """Solo permite borrar el pendiente si el destino existe y pesa igual."""
    if not item:
        return False, "No encontre el item pendiente."
    target = target or _target_detail(item)
    if not target["exact_exists"]:
        return True, ""
    if target["safe_to_delete_pending"]:
        return True, ""
    if target["size_known"]:
        return False, (
            "No borre el pendiente: el archivo del destino no pesa igual. "
            f"Pendiente: {_format_bytes(target['source_size_bytes'])}. "
            f"Destino: {_format_bytes(target['dest_size_bytes'])}. "
            "Compara versiones y reemplaza o conserva ambos."
        )
    return False, (
        "No borre el pendiente: no pude comprobar que el archivo del destino "
        "tenga el mismo peso. Compara versiones antes de borrar."
    )


def _format_bytes(value):
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        n = 0.0
    units = ["B", "KB", "MB", "GB", "TB"]
    unit = units[0]
    for unit in units:
        if n < 1024 or unit == units[-1]:
            break
        n /= 1024
    if unit in ("B", "KB"):
        return f"{int(n)} {unit}"
    return f"{n:.1f} {unit}"


def _allow_probe():
    return str(config.get("probe_media_info")).strip().lower() in ("1", "true", "yes", "on")


def _file_summary(path, filename=None, size_bytes=0, media_info="", force_probe=False):
    filename = filename or os.path.basename(path or "")
    info = filemeta.from_json(media_info)
    # Si el archivo ya está en catalog_files (con idioma/calidad guardados antes
    # de renombrar), recuperamos esos datos para no perder etiquetas como 'Castellano'.
    if path and not info:
        cat_row = db.get_catalog_file_by_path(path)
        if cat_row:
            info = filemeta.from_json(cat_row["media_info"]) if "media_info" in cat_row.keys() else {}
            if cat_row["langs"] and not info.get("audio_languages"):
                info["audio_languages"] = [x.strip() for x in str(cat_row["langs"]).split("·") if x.strip()]
            if cat_row["quality"] and not info.get("quality"):
                info["quality"] = str(cat_row["quality"]).split("·")[0].strip()

    need_probe = force_probe and path and os.path.exists(path) and (
        "duration_seconds" not in info or "readable" not in info
    )
    if not info or need_probe:
        probed = filemeta.inspect_file(
            path or "",
            filename=filename,
            size_bytes=size_bytes,
            allow_probe=True if force_probe else _allow_probe(),
        )
        if info:
            prev_langs = info.get("audio_languages") or []
            probed_langs = probed.get("audio_languages") or []
            merged = filemeta._merge_audio_languages(prev_langs, probed_langs)
            info.update(probed)
            if merged:
                info["audio_languages"] = merged
        else:
            info = probed
    elif not info.get("size_bytes"):
        info["size_bytes"] = size_bytes or 0

    display_item = {
        "media_info": filemeta.to_json(info),
        "original_path": path or "",
        "filename": filename,
        "size_bytes": info.get("size_bytes") or size_bytes or 0,
    }
    modified = ""
    if path and os.path.exists(path):
        try:
            from datetime import datetime
            modified = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")
        except OSError:
            modified = ""

    disp = filemeta.display_info(display_item)
    return {
        "path": path or "",
        "filename": filename,
        "exists": bool(path and os.path.exists(path)),
        "facts": disp["facts"],
        "raw": disp["raw"],
        "modified": modified,
    }


def _start_move_worker():
    global MOVE_WORKER_STARTED
    with MOVE_LOCK:
        if MOVE_WORKER_STARTED:
            return
        t = threading.Thread(target=_move_worker_loop, name="nas-move-worker", daemon=True)
        t.start()
        MOVE_WORKER_STARTED = True


def _queue_move(item_id, on_existing="error"):
    _start_move_worker()
    with MOVE_LOCK:
        if item_id in MOVE_QUEUED:
            return False
        MOVE_QUEUED.add(item_id)
    MOVE_QUEUE.put((item_id, on_existing))
    return True


def _move_worker_loop():
    while True:
        item_id, on_existing = MOVE_QUEUE.get()
        try:
            with MOVE_LOCK:
                MOVE_QUEUED.discard(item_id)
            _do_move(item_id, on_existing)
        except Exception as exc:
            # Nunca dejar morir al worker: si un movimiento falla de forma
            # inesperada, marcamos el item como error y seguimos con la cola.
            # (Antes, una excepción aquí mataba el hilo y TODOS los movimientos
            # siguientes se quedaban en cola para siempre, atascados en
            # "procesando".)
            try:
                db.update_item(item_id, status="error",
                               error=f"Error inesperado al mover: {exc}")
            except Exception:
                pass
        finally:
            MOVE_QUEUE.task_done()


def _wait_for_move_queue_to_clear():
    while True:
        with MOVE_LOCK:
            has_queued_moves = bool(MOVE_QUEUED) or not MOVE_QUEUE.empty()
        if not has_queued_moves:
            return
        time.sleep(2)


def _schedule_jellyfin_refresh():
    global JELLYFIN_REFRESH_TIMER
    if not jellyfin.configured():
        return
    with JELLYFIN_REFRESH_LOCK:
        if JELLYFIN_REFRESH_TIMER:
            JELLYFIN_REFRESH_TIMER.cancel()
        JELLYFIN_REFRESH_TIMER = threading.Timer(
            JELLYFIN_REFRESH_DELAY_SECONDS,
            _run_jellyfin_refresh,
        )
        JELLYFIN_REFRESH_TIMER.daemon = True
        JELLYFIN_REFRESH_TIMER.start()


def _run_jellyfin_refresh():
    global JELLYFIN_REFRESH_TIMER
    try:
        jellyfin.refresh_incremental()
    finally:
        with JELLYFIN_REFRESH_LOCK:
            JELLYFIN_REFRESH_TIMER = None


def _start_move(item_id, on_existing="error"):
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/", status_code=303)
    if item["status"] == "processing":
        return _redirect_to_type(item["media_type"])
    db.update_item(item_id, status="processing", error=None)
    _queue_move(item_id, on_existing)
    return _redirect_to_type(item["media_type"])


def _delete_item_file_and_record(item):
    if item and os.path.exists(item["original_path"]):
        try:
            os.remove(item["original_path"])
        except OSError as exc:
            return False, f"No pude borrar el pendiente: {exc}"
    if item:
        db.delete_item(item["id"])
    return True, ""


def _do_move(item_id, on_existing="error"):
    """Mueve el archivo en segundo plano (puede tardar si hay que copiar GB) y
    actualiza el estado al terminar. Así la web no se queda congelada."""
    item = db.get_item(item_id)
    if not item:
        return
    if item["status"] != "processing":
        return
    with IO_LOCK:
        ok, dest, message = organizer.move_item(item, on_existing=on_existing)
    if ok:
        db.update_item(item_id, status="done", dest_path=dest,
                       processed_at=_now(), error=None)
        catalog.invalidate_build()  # una peli nueva entra al catálogo
        if item["media_type"] == "series" and item["tmdb_id"]:
            _refresh_series_lists([item["tmdb_id"]])
        _schedule_jellyfin_refresh()
    elif message and message.startswith("Ya existe en destino"):
        db.update_item(item_id, status="pending", error=message)
    else:
        db.update_item(item_id, status="error", error=message)


@app.post("/item/{item_id}/confirm")
def confirm(item_id: int, dest_folder: str = Form(""), new_subfolder: str = Form("")):
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/", status_code=303)

    # Carpeta base elegida por el usuario (o la sugerida por defecto).
    base = dest_folder.strip() or organizer.default_base(item["media_type"])
    target = folders.ensure_folder(base, new_subfolder)
    if target is None:
        db.update_item(item_id, status="error",
                       error="La carpeta destino está fuera de las rutas permitidas.")
        return _redirect_to_type(item["media_type"])
    target_detail = targets.inspect(item, target)
    if target_detail["exact_exists"]:
        if _mark_done_if_already_moved(item, target, target_detail):
            return _redirect_to_type(item["media_type"])
        db.update_item(item_id, dest_folder=target, status="pending", error=None)
        return RedirectResponse(f"/item/{item_id}/conflict", status_code=303)

    # Marcamos como "procesando" y movemos en segundo plano (no bloquea la página).
    db.update_item(item_id, dest_folder=target)
    return _start_move(item_id)


@app.post("/series/confirm-all")
def confirm_series(ids: List[int] = Form(...), dest_folder: str = Form(""),
                   new_subfolder: str = Form("")):
    """Confirma y mueve TODOS los episodios de una serie a la vez."""
    base = dest_folder.strip() or organizer.default_base("series")
    target = folders.ensure_folder(base, new_subfolder)
    if target is None:
        return _redirect_to_type("series")
    _folder_cache = {}  # no re-listar la carpeta destino por cada episodio
    for item_id in ids:
        item = db.get_item(item_id)
        if not item or item["status"] != "pending":
            continue
        target_detail = targets.inspect(item, target, _folder_cache=_folder_cache)
        if target_detail["exact_exists"]:
            if _mark_done_if_already_moved(item, target, target_detail):
                continue
            db.update_item(item_id, dest_folder=target, status="pending", error=CONFLICT_NOTICE)
            continue
        db.update_item(item_id, dest_folder=target, status="processing", error=None)
        _queue_move(item_id)
    return _redirect_to_type("series")


@app.post("/series/replace-all")
def replace_series(ids: List[int] = Form(...), dest_folder: str = Form(""),
                   new_subfolder: str = Form("")):
    """Mueve todos los episodios de la serie reemplazando los que ya existían
    en la biblioteca (útil al descargar una temporada en mejor calidad)."""
    base = dest_folder.strip() or organizer.default_base("series")
    target = folders.ensure_folder(base, new_subfolder)
    if target is None:
        return _redirect_to_type("series")
    for item_id in ids:
        item = db.get_item(item_id)
        if not item or item["status"] != "pending":
            continue
        db.update_item(item_id, dest_folder=target, status="processing", error=None)
        _queue_move(item_id, on_existing="replace")
    return _redirect_to_type("series")


@app.get("/item/{item_id}/conflict", response_class=HTMLResponse)
def conflict_form(request: Request, item_id: int):
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/", status_code=303)
    target = _target_detail(item)
    if not target["exact_exists"]:
        db.update_item(item_id, error=None)
        return _redirect_to_type(item["media_type"])

    pending = _file_summary(
        item["original_path"],
        filename=item["filename"],
        size_bytes=item["size_bytes"],
        media_info=item["media_info"],
        force_probe=True,
    )
    if pending.get("raw"):
        langs_txt = " · ".join(pending["raw"].get("audio_languages") or [])
        db.update_item(
            item_id,
            media_info=filemeta.to_json(pending["raw"]),
            quality=pending["raw"].get("quality") or item["quality"],
            langs=langs_txt or item["langs"],
        )
    existing = _file_summary(target["dest_path"], force_probe=True)
    comparison = filemeta.compare_versions(pending.get("raw"), existing.get("raw"))
    return templates.TemplateResponse(request, "conflict.html", {
        "request": request,
        "tabs": TABS,
        "active": item["media_type"],
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "dedup_running": bool(_dedup_state().get("running")),
        "delete_dup_running": bool(_delete_dup_state().get("running")),
        "item": item,
        "target": target,
        "pending": pending,
        "existing": existing,
        "comparison": comparison,
        "pending_vs_pending": False,
        "other_item": None,
    })


@app.get("/item/{item_id}/compare-pending/{other_id}", response_class=HTMLResponse)
def compare_pending_form(request: Request, item_id: int, other_id: int):
    """Compara cara a cara con ffprobe dos descargas pendientes del mismo título."""
    item = db.get_item(item_id)
    other = db.get_item(other_id)
    if not item or not other:
        return RedirectResponse("/", status_code=303)

    def _probe_and_save(it):
        s = _file_summary(
            it["original_path"],
            filename=it["filename"],
            size_bytes=it["size_bytes"],
            media_info=it["media_info"],
            force_probe=True,
        )
        if s.get("raw"):
            langs_txt = " · ".join(s["raw"].get("audio_languages") or [])
            db.update_item(
                it["id"],
                media_info=filemeta.to_json(s["raw"]),
                quality=s["raw"].get("quality") or it["quality"],
                langs=langs_txt or it["langs"],
            )
        return s

    pending_b = _probe_and_save(item)
    pending_a = _probe_and_save(other)
    comparison = filemeta.compare_versions(pending_b.get("raw"), pending_a.get("raw"))
    return templates.TemplateResponse(request, "conflict.html", {
        "request": request,
        "tabs": TABS,
        "active": item["media_type"],
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "dedup_running": bool(_dedup_state().get("running")),
        "delete_dup_running": bool(_delete_dup_state().get("running")),
        "item": item,
        "other_item": other,
        "target": {"dest_path": other["original_path"], "dest_size_bytes": pending_a.get("raw", {}).get("size_bytes", 1)},
        "pending": pending_b,
        "existing": pending_a,
        "comparison": comparison,
        "pending_vs_pending": True,
    })


@app.post("/item/{item_id}/probe")
def probe_item(item_id: int):
    """Analiza bajo demanda con ffprobe un archivo pendiente (resolución,
    pistas de audio reales Latino/Castellano, subtítulos, duración y salud)."""
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/", status_code=303)
    summary = _file_summary(
        item["original_path"],
        filename=item["filename"],
        size_bytes=item["size_bytes"],
        media_info=item["media_info"],
        force_probe=True,
    )
    raw = summary.get("raw") or {}
    if raw:
        langs_txt = " · ".join(raw.get("audio_languages") or [])
        db.update_item(
            item_id,
            media_info=filemeta.to_json(raw),
            quality=raw.get("quality") or item["quality"],
            langs=langs_txt or item["langs"],
        )
    return _redirect_to_type(item["media_type"])


@app.post("/item/{item_id}/conflict/keep-existing")
def conflict_keep_existing(item_id: int):
    item = db.get_item(item_id)
    mt = item["media_type"] if item else "movie"
    if item:
        target = _target_detail(item)
        if target["exact_exists"] and target.get("dest_size_bytes", 0) > 0:
            ok, message = _delete_item_file_and_record(item)
            if not ok:
                db.update_item(item_id, error=message)
        elif target["exact_exists"]:
            db.update_item(item_id, error="El archivo existente en biblioteca pesa 0 bytes; no se borró el pendiente por seguridad.")
        else:
            db.update_item(item_id, error="Ya no existe un archivo en destino para comparar.")
    return _redirect_to_type(mt)


@app.post("/item/{item_id}/conflict/replace")
def conflict_replace(item_id: int):
    return _start_move(item_id, on_existing="replace")


@app.post("/item/{item_id}/conflict/keep-both")
def conflict_keep_both(item_id: int):
    return _start_move(item_id, on_existing="keep_both")


@app.post("/series/delete-existing")
def delete_existing_series(ids: List[int] = Form(...), dest_folder: str = Form("")):
    """Borra pendientes de descargas solo cuando el archivo final ya existe."""
    base = dest_folder.strip() or organizer.default_base("series")
    for item_id in ids:
        item = db.get_item(item_id)
        if not item or item["status"] != "pending":
            continue
        target = targets.inspect(item, base)
        if target["exact_exists"]:
            ok, message = _target_delete_safety(item, target)
            if ok:
                ok, message = _delete_item_file_and_record(item)
            if not ok:
                db.update_item(item_id, error=message)
    return _redirect_to_type("series")


@app.post("/series/dedup")
def dedup_series(ids: List[int] = Form(...)):
    """Borra en lote los duplicados idénticos (SHA-256), conservando uno de cada.

    Se hace en segundo plano porque puede leer varios GB para verificar."""
    _start_dedup_job(list(ids), "series")
    return RedirectResponse("/tab/series", status_code=303)


@app.post("/dedup-all")
def dedup_all():
    """Borra en lote los duplicados idénticos de TODO lo pendiente (en segundo plano)."""
    ids = [it["id"] for it in db.list_items(status="pending")]
    _start_dedup_job(ids, "all")
    return RedirectResponse(
        "/settings?msg=" + quote("🧹 Limpiando duplicados idénticos en segundo plano. "
                                 "Revisa las pestañas en un momento."),
        status_code=303)


@app.post("/metadata/regenerate-local")
def regenerate_local_metadata():
    """Genera .nfo e imagenes locales para archivos ya movidos."""
    _start_local_metadata_job()
    return RedirectResponse(
        "/settings?msg=" + quote("Generando metadata local en segundo plano."),
        status_code=303,
    )


@app.post("/item/{item_id}/skip")
def skip(item_id: int):
    item = db.get_item(item_id)
    db.update_item(item_id, status="skipped", processed_at=_now())
    return _redirect_to_type(item["media_type"] if item else "movie")


@app.post("/item/{item_id}/delete")
def delete(item_id: int):
    """Borra el archivo del disco y el registro."""
    item = db.get_item(item_id)
    mt = item["media_type"] if item else "movie"
    if item:
        target = _target_detail(item)
        if target["exact_exists"] and target.get("dest_size_bytes", 0) <= 0:
            db.update_item(
                item_id,
                error="No se borró el pendiente porque el archivo del destino pesa 0 bytes. Revisa antes de borrar.",
            )
            return _redirect_to_type(mt)
        ok, message = _delete_item_file_and_record(item)
        if not ok:
            db.update_item(item_id, error=message)
    return _redirect_to_type(mt)


@app.post("/item/{item_id}/reset-processing")
def reset_processing_item(item_id: int):
    """Devuelve un item atascado en 'processing' a pendiente para poder revisarlo."""
    item = db.get_item(item_id)
    if not item:
        return RedirectResponse("/", status_code=303)
    if item["status"] == "processing":
        db.update_item(
            item_id,
            status="pending",
            error="Se devolvio a pendiente. Revisa el destino antes de mover o borrar.",
        )
    return _redirect_to_type(item["media_type"])


@app.post("/item/{item_id}/delete-duplicate")
def delete_duplicate(item_id: int):
    """Borra solo si hay otro pendiente con mismo destino, tamaño y SHA-256."""
    item = db.get_item(item_id)
    mt = item["media_type"] if item else "movie"
    if not item:
        return _redirect_to_type(mt)
    if item["status"] != "pending":
        db.update_item(item_id, error="No se puede borrar mientras el archivo está en proceso.")
        return _redirect_to_type(mt)
    started = _start_delete_dup_job(item_id)
    if not started:
        db.update_item(item_id, error="Ya hay otro borrado de duplicado en curso.")
    return _redirect_to_type(mt)


@app.post("/item/{item_id}/type")
def change_type(item_id: int, media_type: str = Form(...)):
    db.update_item(item_id, media_type=media_type)
    # Re-identifica en segundo plano (temporada/episodio + búsqueda TMDB del nuevo tipo).
    threading.Thread(target=watcher.reidentify, args=(item_id, media_type),
                     daemon=True).start()
    return _redirect_to_type(media_type)


@app.get("/item/{item_id}/search", response_class=HTMLResponse)
def search_form(request: Request, item_id: int, q: str = "", ids: str = ""):
    item = db.get_item(item_id)
    # Al corregir una tarjeta de serie llegan todos sus episodios en `ids`.
    group = [db.get_item(int(i)) for i in ids.split(",") if i.isdigit()]
    group = sorted((e for e in group if e and e["status"] == "pending"),
                   key=lambda e: ((e["season"] or 0), (e["episode"] or 0), e["filename"].lower()))
    results = []
    if q and item and item["media_type"] in ("movie", "series"):
        results = catalog.search_candidates(q, item["media_type"])
    active_tab = item["media_type"] if item and item["media_type"] in ("movie", "series", "music") else "movie"
    return templates.TemplateResponse(request, "search_results.html", {
        "request": request, "tabs": TABS, "active": active_tab,
        "tab_counts": db.pending_counts(),
        "item": item, "results": results, "q": q, "ids": ids, "group": group,
        "tmdb_configured": tmdb.configured(),
        **_base_context(),
        "dedup_running": bool(_dedup_state().get("running")),
        "delete_dup_running": bool(_delete_dup_state().get("running")),
    })


@app.post("/item/{item_id}/choose")
def choose(item_id: int, tmdb_id: int = Form(...), title: str = Form(...),
           year: str = Form(""), poster_url: str = Form(""), overview: str = Form("")):
    db.update_item(
        item_id, tmdb_id=tmdb_id, chosen_title=title,
        chosen_year=int(year) if year.isdigit() else None,
        poster_url=poster_url or None, overview=overview,
    )
    item = db.get_item(item_id)
    return _redirect_to_type(item["media_type"] if item else "movie")


@app.post("/series/choose")
def choose_series(choice: str = Form(...), ids: List[int] = Form([])):
    """Aplica la serie elegida a todos los episodios marcados."""
    data = json.loads(choice)
    for item_id in ids:
        item = db.get_item(item_id)
        if not item or item["status"] != "pending" or item["media_type"] != "series":
            continue
        db.update_item(
            item_id, tmdb_id=int(data["tmdb_id"]), chosen_title=data["title"],
            chosen_year=data.get("year"), poster_url=data.get("poster_url"),
            overview=data.get("overview") or "", error=None,
        )
    return _redirect_to_type("series")


@app.get("/item/{item_id}/edit-music", response_class=HTMLResponse)
def edit_music_form(request: Request, item_id: int, q: str = ""):
    item = db.get_item(item_id)
    candidates = music_meta.search_candidates(q) if q else []
    return templates.TemplateResponse(request, "edit_music.html", {
        "request": request, "tabs": TABS, "active": "music",
        "tab_counts": db.pending_counts(),
        "item": item, "candidates": candidates, "q": q,
        **_base_context(),
        "dedup_running": bool(_dedup_state().get("running")),
        "delete_dup_running": bool(_delete_dup_state().get("running")),
    })


@app.post("/item/{item_id}/edit-music")
def edit_music_save(item_id: int, artist: str = Form(""), album: str = Form(""),
                    title: str = Form(""), track_no: str = Form("")):
    db.update_item(
        item_id,
        artist=artist.strip() or "Desconocido",
        album=album.strip() or "Desconocido",
        detected_title=title.strip() or None,
        track_no=track_no.strip() or None,
        poster_url=None,
        cover_attempts=0,
    )
    threading.Thread(target=watcher.refresh_music_cover, args=(item_id,), daemon=True).start()
    return RedirectResponse("/tab/music", status_code=303)


# ---------------- Acciones globales ----------------

@app.post("/scan")
def manual_scan(from_tab: str = Form("")):
    # En segundo plano: buscar metadatos puede tardar si la red está lenta,
    # así que no bloqueamos la página.
    _start_scan_job()
    # Volvemos a donde estaba el usuario (no siempre a Películas).
    if from_tab in ("movie", "series", "music"):
        return RedirectResponse(f"/tab/{from_tab}", status_code=303)
    if from_tab == "missing":
        return RedirectResponse("/faltantes", status_code=303)
    if from_tab == "comparator":
        return RedirectResponse("/comparador", status_code=303)
    if from_tab in ("catalog", "wishlist", "health", "history", "settings"):
        return RedirectResponse(f"/{from_tab}", status_code=303)
    return RedirectResponse("/", status_code=303)


# ---------------- Comparador y limpieza incremental ----------------

def _comp_redirect(view="heaviest", q="", kind="", root="", min_mb="", msg=""):
    params = []
    if view:
        params.append(f"view={quote(str(view))}")
    if q:
        params.append(f"q={quote(str(q))}")
    if kind:
        params.append(f"kind={quote(str(kind))}")
    if root:
        params.append(f"root={quote(str(root))}")
    if min_mb:
        params.append(f"min_mb={quote(str(min_mb))}")
    if msg:
        params.append(f"msg={quote(str(msg))}")
    qs = ("?" + "&".join(params)) if params else ""
    return RedirectResponse(f"/comparador{qs}", status_code=303)


@app.get("/comparador", response_class=HTMLResponse)
def comparator_view(
    request: Request,
    view: str = "identical",
    q: str = "",
    kind: str = "",
    root: str = "",
    min_mb: str = "",
    msg: str = "",
):
    comparator.init_db()
    if view not in ("heaviest", "identical", "same_name", "folders", "trash"):
        view = "identical"
    try:
        min_mb_val = float(min_mb) if str(min_mb).strip() else 0.0
    except ValueError:
        min_mb_val = 0.0

    heaviest = comparator.list_heaviest(q=q, kind=kind, root=root, min_mb=min_mb_val) if view == "heaviest" else []
    identical_groups = comparator.list_identical_groups(q=q, kind=kind, root=root, min_mb=min_mb_val) if view == "identical" else []
    same_name_groups = comparator.list_same_name_groups(q=q, kind=kind, root=root, min_mb=min_mb_val) if view == "same_name" else []
    folder_usage = comparator.list_folder_usage() if view == "folders" else []
    trashed = comparator.list_trashed() if view == "trash" else []

    return templates.TemplateResponse(request, "comparator.html", {
        "request": request,
        "tabs": TABS,
        "active": "comparator",
        "page": "comparator",
        "tab_counts": db.pending_counts(),
        **_base_context(),
        "comp_state": comparator.status(),
        "clean_state": comparator.clean_status(),
        "stats": comparator.summary_stats(),
        "roots": comparator.list_roots(),
        "top_shares": comparator.list_top_shares(),
        "allowed_base": comparator.allowed_base(),
        "trash_dir": comparator.trash_dir(),
        "view": view,
        "q": q,
        "kind": kind,
        "root": root,
        "min_mb": min_mb,
        "msg": msg,
        "heaviest": heaviest,
        "identical_groups": identical_groups,
        "same_name_groups": same_name_groups,
        "folder_usage": folder_usage,
        "trashed": trashed,
    })


@app.post("/comparador/scan")
def comparator_scan(
    folder: str = Form(""),
    scan_all: str = Form(""),
    only_media: str = Form("1"),
    min_scan_mb: str = Form("50"),
    view: str = Form("identical"),
):
    ok, message = comparator.start_scan(
        folder=folder,
        scan_all=(scan_all == "1"),
        only_media=(only_media != "0"),
        min_scan_mb=min_scan_mb,
    )
    return _comp_redirect(view=view, msg="" if ok else message)


@app.post("/comparador/identical/clean-group")
def comparator_clean_group(
    keep_id: int = Form(...),
    fast_hash: str = Form(...),
    size_bytes: int = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.clean_identical_group(keep_id, fast_hash, size_bytes)
    return _comp_redirect(view="identical", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/identical/trash-all")
def comparator_identical_trash_all(
    fast_hash: str = Form(...),
    size_bytes: int = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.trash_identical_group(fast_hash, size_bytes)
    return _comp_redirect(view="identical", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/identical/clean-all")
def comparator_clean_all():
    _, message = comparator.start_clean_all_identical()
    return _comp_redirect(view="identical", msg=message)


@app.post("/comparador/identical/clean-stop")
def comparator_clean_stop():
    _, message = comparator.stop_clean_all()
    return _comp_redirect(view="identical", msg=message)


@app.get("/api/comparador/clean-status")
def api_comparator_clean_status():
    return comparator.clean_status()


@app.post("/comparador/same-name/keep")
def comparator_same_name_keep(
    keep_id: int = Form(...),
    norm_name: str = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.keep_one_in_same_name_group(keep_id, norm_name)
    return _comp_redirect(view="same_name", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/same-name/ignore")
def comparator_same_name_ignore(
    norm_name: str = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.ignore_same_name_group(norm_name)
    return _comp_redirect(view="same_name", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/same-name/trash-all")
def comparator_same_name_trash_all(
    norm_name: str = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.trash_same_name_group(norm_name)
    return _comp_redirect(view="same_name", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/same-name/exclude")
def comparator_same_name_exclude(
    file_id: int = Form(...),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.exclude_from_similar(file_id)
    return _comp_redirect(view="same_name", q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/trash/empty")
def comparator_empty_trash():
    _, message = comparator.empty_trash()
    return _comp_redirect(view="trash", msg=message)


@app.get("/api/comparador/anon-summary")
def api_comparator_anon_summary():
    return {"text": comparator.anonymous_summary()}


@app.post("/comparador/clear")
def comparator_clear(view: str = Form("heaviest")):
    _, message = comparator.clear_index()
    return _comp_redirect(view=view, msg=message)


@app.post("/comparador/pause")
def comparator_pause(view: str = Form("heaviest")):
    comparator.pause_scan()
    return _comp_redirect(view=view)


@app.post("/comparador/resume")
def comparator_resume(view: str = Form("heaviest")):
    comparator.resume_scan()
    return _comp_redirect(view=view)


@app.post("/comparador/stop")
def comparator_stop(view: str = Form("heaviest")):
    comparator.stop_scan()
    return _comp_redirect(view=view)


@app.post("/comparador/root/forget")
def comparator_forget_root(root_path: str = Form(""), view: str = Form("heaviest")):
    comparator.forget_root(root_path)
    return _comp_redirect(view=view, msg=f"Carpeta quitada del registro (tus archivos no se tocaron): {root_path}")


@app.post("/comparador/trash")
def comparator_trash(
    file_id: int = Form(...),
    view: str = Form("heaviest"),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.trash_file(file_id)
    return _comp_redirect(view=view, q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.post("/comparador/restore")
def comparator_restore(file_id: int = Form(...)):
    _, message = comparator.restore_file(file_id)
    return _comp_redirect(view="trash", msg=message)


@app.post("/comparador/delete")
def comparator_delete(
    file_id: int = Form(...),
    view: str = Form("heaviest"),
    q: str = Form(""),
    kind: str = Form(""),
    root: str = Form(""),
    min_mb: str = Form(""),
):
    _, message = comparator.delete_file_permanent(file_id)
    return _comp_redirect(view=view, q=q, kind=kind, root=root, min_mb=min_mb, msg=message)


@app.get("/api/comparador/status")
def api_comparator_status():
    return comparator.status()


@app.get("/api/comparador/folders")
def api_comparator_folders(path: str = ""):
    return comparator.browse_folders(path)


@app.get("/api/comparador/file/{file_id}")
def api_comparator_file(file_id: int, probe: int = 0):
    item = comparator.probe_file(file_id) if probe else comparator.get_file(file_id)
    if not item:
        return Response(status_code=404)
    return item


@app.post("/api/comparador/trash/{file_id}")
def api_comparator_trash(file_id: int):
    ok, message = comparator.trash_file(file_id)
    return {"ok": ok, "message": message}


@app.post("/api/comparador/restore/{file_id}")
def api_comparator_restore(file_id: int):
    ok, message = comparator.restore_file(file_id)
    return {"ok": ok, "message": message}


@app.post("/api/comparador/trash-pair")
async def api_comparator_trash_pair(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return {"ok": False, "message": "Solicitud inválida."}
    ids = payload.get("ids") or []
    keep_id = payload.get("keep_id")
    reason = payload.get("reason") or "Descartado al comparar lado a lado"
    ok, message = await asyncio.to_thread(
        comparator.trash_files_batch, ids, keep_id=keep_id, reason=reason
    )
    return {"ok": ok, "message": message}


@app.post("/api/comparador/exclude/{file_id}")
def api_comparator_exclude(file_id: int):
    ok, message = comparator.exclude_from_similar(file_id)
    return {"ok": ok, "message": message}


@app.post("/api/comparador/delete/{file_id}")
def api_comparator_delete(file_id: int):
    ok, message = comparator.delete_file_permanent(file_id)
    return {"ok": ok, "message": message}


@app.get("/api/comparador/thumbs/{file_id}")
def api_comparator_thumbs(file_id: int):
    thumbs = comparator.generate_thumbs(file_id, count=4)
    return {"thumbs": thumbs}


@app.get("/api/comparador/stream/{file_id}")
def api_comparator_stream(file_id: int, request: Request):
    """Streaming HTTP con soporte Range para reproducir video/audio/imagen sin cargar en RAM."""
    item = comparator.get_file(file_id)
    if not item:
        return Response(status_code=404)
    path = item["path"]
    if not comparator.is_allowed_path(path) or not os.path.isfile(path):
        return Response(status_code=404)

    file_size = os.path.getsize(path)
    media_type = comparator.guess_mime(path)
    range_header = request.headers.get("range")
    chunk_size = 256 * 1024

    if range_header:
        start = 0
        end = file_size - 1
        try:
            unit, _, rng = range_header.partition("=")
            if unit.strip().lower() == "bytes":
                s_part, _, e_part = rng.split(",")[0].strip().partition("-")
                if s_part:
                    start = int(s_part)
                    if e_part:
                        end = int(e_part)
                elif e_part:
                    suffix = int(e_part)
                    start = max(0, file_size - suffix)
        except ValueError:
            return Response(status_code=416)
        if start >= file_size or end < start:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        end = min(end, file_size - 1)
        length = end - start + 1

        def iter_range():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        }
        return StreamingResponse(iter_range(), status_code=206, media_type=media_type, headers=headers)

    def iter_full():
        with open(path, "rb") as f:
            while True:
                data = f.read(chunk_size)
                if not data:
                    break
                yield data

    return StreamingResponse(
        iter_full(),
        media_type=media_type,
        headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
    )


@app.get("/api/comparador/transcode/{file_id}")
def api_comparator_transcode(file_id: int, start: float = 0.0):
    """Transcodificación ligera al vuelo con ffmpeg para formatos que el navegador no reproduce (.mkv/.avi/AC3)."""
    item = comparator.get_file(file_id)
    if not item or not comparator.is_allowed_path(item["path"]) or not os.path.isfile(item["path"]):
        return Response(status_code=404)
    if not shutil.which("ffmpeg"):
        return Response(content="ffmpeg no disponible", status_code=503)

    cmd = ["ffmpeg", "-v", "error"]
    if start and start > 0:
        cmd.extend(["-ss", f"{float(start):.2f}"])
    cmd.extend([
        "-i", item["path"],
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-vf", "scale='min(854,iw)':-2",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2",
        "-movflags", "frag_keyframe+empty_moov+faststart",
        "-f", "mp4", "pipe:1",
    ])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def iter_ffmpeg():
        try:
            while True:
                data = proc.stdout.read(65536)
                if not data:
                    break
                yield data
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    return StreamingResponse(iter_ffmpeg(), media_type="video/mp4")


@app.post("/jellyfin/refresh-full")
def jellyfin_full():
    ok, message = jellyfin.refresh_full()
    return RedirectResponse(f"/settings?saved=false&msg={message}", status_code=303)


def _now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
