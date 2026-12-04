"""Vigila la carpeta de descargas y procesa archivos nuevos.

Estrategia: sondeo periódico (robusto frente a descargas en curso) + función de
escaneo manual para el botón "Buscar ahora". Cuando aparece un archivo nuevo y
estable, lo identifica y busca sus metadatos, dejándolo listo para revisión.
"""
import os
import threading
import time
from datetime import datetime

from . import config, db, filemeta, identify, notify, organizer
from .metadata import music as music_meta
from .metadata import tmdb

# Extensiones de archivos incompletos que NUNCA debemos tocar.
INCOMPLETE_EXTS = {".part", ".tmp", ".!ut", ".crdownload", ".download"}
SKIP_DIR_NAMES = {"@eadir", "#recycle", "@tmp", ".trash", "$recycle.bin"}
# Antigüedad mínima (segundos) para considerar un archivo "estable" (terminado).
STABLE_AGE = 60
POLL_INTERVAL = 30

_stop = threading.Event()
_thread = None
_thread_lock = threading.Lock()


def _probe_enabled():
    return str(config.get("probe_media_info")).strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def _is_stable(path):
    """True si el archivo no parece estar descargándose todavía."""
    try:
        if time.time() - os.path.getmtime(path) < STABLE_AGE:
            return False
    except OSError:
        return False
    return True


def _is_junk(name):
    """True si el nombre indica basura (sample, activador, crack, trailer, etc.)."""
    low = name.lower()
    patterns = [p.strip().lower() for p in config.get("junk_patterns").split(",") if p.strip()]
    return any(pat in low for pat in patterns)


def _enrich(item_id, path, ident):
    """Rellena metadatos según el tipo y actualiza el item en la BD."""
    media_type = ident["media_type"]
    fields = {
        "media_type": media_type,
        "detected_title": ident.get("title"),
        "detected_year": ident.get("year"),
        "season": ident.get("season"),
        "episode": ident.get("episode"),
        "quality": ident.get("quality"),
        "langs": ident.get("langs"),
    }

    if media_type == "series" and ident.get("title") == identify.NO_SERIES_TITLE:
        # Sin nombre de serie no se busca en TMDB: lo escribe el usuario.
        fields["chosen_title"] = identify.NO_SERIES_TITLE

    elif media_type in ("movie", "series"):
        try:
            match = tmdb.sure_match(ident.get("title"), media_type, ident.get("year"))
        except tmdb.TmdbUnavailable:
            match = None  # red caída: se queda con el título del nombre; se reintenta luego
        if match:
            fields.update({
                "tmdb_id": match["tmdb_id"],
                "chosen_title": match["title"],
                "chosen_year": match["year"],
                "poster_url": match["poster_url"],
                "overview": match["overview"],
            })
        else:
            fields["chosen_title"] = ident.get("title")
            fields["chosen_year"] = ident.get("year")

    elif media_type == "music":
        m = music_meta.identify_music(path)
        fields.update({
            "artist": m.get("artist") or "Desconocido",
            "album": m.get("album") or "Desconocido",
            "track_no": m.get("track"),
            "detected_title": m.get("title"),   # título de la canción
            "detected_year": m.get("year"),
        })
        if m.get("cover_url"):
            fields["poster_url"] = m["cover_url"]
            fields["cover_attempts"] = 0

    db.update_item(item_id, **fields)
    _maybe_auto_move(item_id)


def _maybe_auto_move(item_id):
    """Mueve solo lo que está SEGURO (ajuste «mover automático», encendido).

    Antes todo pasaba por la cola y había que pulsar Mover: el capítulo estaba
    bajado, Jellyfin seguía diciendo que falta y parecía que no había descargado
    nada. Aquí se mueve únicamente cuando la app no tiene dudas: TMDB lo
    identificó, hay temporada y capítulo (o es película), tiene destino y no es
    basura. Si hay cualquier duda, se queda en la cola como siempre.
    """
    raw = str(config.get("auto_move") or "true").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return
    fila = db.get_item(item_id)
    if not fila:
        return
    item = dict(fila)          # sqlite3.Row no tiene .get()
    if item["status"] != "pending" or item.get("error"):
        return
    if not item.get("tmdb_id"):
        return
    if item["media_type"] not in ("movie", "series"):
        return
    if item["media_type"] == "series" and not (item.get("season") and item.get("episode")):
        return
    try:
        from . import main as _main        # import tardío: main importa watcher
        db.update_item(item_id, status="processing", error=None)
        _main._queue_move(item_id, on_existing="rename")
    except Exception as exc:  # noqa: BLE001 - si el worker no está, se mueve a mano
        db.update_item(item_id, status="pending", error=f"auto-move: {exc}")
        pass


def auto_move_pending():
    """Mueve los que quedaron esperando un clic y ya están seguros.

    Al arrancar (y en cada escaneo) se repasa lo pendiente: si la app lo tiene
    identificado y sin dudas, va a la biblioteca sin que nadie pulse nada. Lo
    dudoso se queda como estaba.
    """
    movidos = 0
    try:
        for fila in db.list_items(status="pending") or []:
            item = dict(fila)
            if item.get("error"):
                continue
            _maybe_auto_move(item["id"])
            movidos += 1
    except Exception:  # noqa: BLE001 - al arrancar nunca se cae la app por esto
        pass
    return movidos


def _process_file(path):
    """Procesa un archivo concreto: lo añade y lo enriquece si es nuevo.

    Devuelve el id si se añadió uno nuevo, o None."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()

    if ext in INCOMPLETE_EXTS:
        return None
    kind = identify.classify_extension(path)
    if kind not in ("video", "music"):
        return None  # ignoramos subtítulos sueltos, basura, etc.
    if _is_junk(name):
        return None  # sample, activador, crack, trailer, etc.

    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    min_bytes = int(config.get("min_size_mb") or 0) * 1024 * 1024
    if kind == "video" and size < min_bytes:
        return None
    if not _is_stable(path):
        return None

    item_id = db.add_item(path, name, size)
    if item_id is None:
        return None  # ya existía
    try:
        info = filemeta.inspect_file(path, name, size, allow_probe=_probe_enabled())
        db.update_item(item_id, media_info=filemeta.to_json(info))
    except Exception:
        pass
    ident = identify.identify_safe(path)
    try:
        _enrich(item_id, path, ident)
    except Exception as e:  # nunca dejar el item a medias por un fallo de red
        db.update_item(item_id, error=str(e))
    return item_id


def backfill_tech():
    """Rellena calidad/idioma de los pendientes que aún no los tengan (p.ej. items
    añadidos antes de esta función). Se deduce del nombre, no descarga nada."""
    for it in db.list_items(status="pending"):
        if it["media_type"] not in ("movie", "series"):
            continue
        if it["quality"] is not None:
            continue  # ya calculado
        quality, langs = identify.tech_info_safe(it["filename"])
        db.update_item(it["id"], quality=quality, langs=langs)


def reidentify_unknown_pending():
    """Reintenta identificar los pendientes que quedaron 'unknown' (el nombre
    no se pudo leer en su momento). El escaneo solo identifica una vez al
    llegar el archivo: si luego mejora el detector (nuevo patrón de nombre),
    ese archivo se quedaba 'unknown' para siempre aunque el detector ya lo
    supiera leer, porque nada lo volvía a intentar. Barato: sin red."""
    fixed = 0
    for it in db.list_items(status="pending"):
        if it["media_type"] != "unknown":
            continue
        path = it["original_path"]
        if not path or not os.path.exists(path):
            continue
        ident = identify.identify_safe(path)
        if ident["media_type"] == "unknown":
            continue
        db.update_item(
            it["id"], media_type=ident["media_type"], detected_title=ident.get("title"),
            detected_year=ident.get("year"), season=ident.get("season"), episode=ident.get("episode"),
            quality=ident.get("quality"), langs=ident.get("langs"),
        )
        fixed += 1
    return fixed


def refresh_pending_metadata():
    """Una sola pasada sobre los pendientes que completa lo que falte: info de
    archivo (peso/calidad/idioma), reintento de TMDB para pelis/series sin
    coincidencia, y portada para música. Antes eran tres pasadas separadas (tres
    consultas de toda la cola) cada 30s; ahora se recorre una vez."""
    reidentify_unknown_pending()
    tmdb_ok = tmdb.configured()
    for it in db.list_items(status="pending"):
        mt = it["media_type"]

        # 1) Info de archivo (peso/calidad/idioma) si aún no la tiene.
        if not it["media_info"]:
            path = it["original_path"]
            if path and os.path.exists(path):
                try:
                    size = os.path.getsize(path)
                    info = filemeta.inspect_file(path, it["filename"], size, allow_probe=_probe_enabled())
                    db.update_item(it["id"], size_bytes=size, media_info=filemeta.to_json(info))
                except Exception:
                    pass

        # 2) Reintento de TMDB para pelis/series sin coincidencia (máx. 3 intentos).
        if tmdb_ok and mt in ("movie", "series") and not it["tmdb_id"] and (it["match_attempts"] or 0) < 3:
            query = it["chosen_title"] or it["detected_title"]
            if query and query != identify.NO_SERIES_TITLE:
                try:
                    match = tmdb.sure_match(query, mt, it["detected_year"])
                except tmdb.TmdbUnavailable:
                    tmdb_ok = False  # red caída: no gastar intentos ni seguir esperando timeouts
                    continue
                except Exception:
                    match = None
                if match:
                    db.update_item(
                        it["id"], tmdb_id=match["tmdb_id"], chosen_title=match["title"],
                        chosen_year=match["year"], poster_url=match["poster_url"],
                        overview=match["overview"],
                    )
                else:
                    db.update_item(it["id"], match_attempts=(it["match_attempts"] or 0) + 1)

        # 3) Portada para música cuando falta (máx. 3 intentos).
        elif mt == "music" and not it["poster_url"] and (it["cover_attempts"] or 0) < 3:
            refresh_music_cover(it["id"])


def reidentify(item_id, forced_type):
    """Vuelve a deducir datos del nombre y a buscar en TMDB cuando el usuario
    cambia el tipo de un item (p.ej. de Película a Serie). Corre en segundo plano."""
    item = db.get_item(item_id)
    if not item:
        return
    ident = identify.identify_safe(item["original_path"])
    ident["media_type"] = forced_type  # respetamos la elección del usuario
    # Limpiamos la coincidencia anterior para que se vuelva a buscar bien.
    db.update_item(item_id, tmdb_id=None, chosen_title=None, chosen_year=None,
                   poster_url=None, overview=None, match_attempts=0)
    try:
        _enrich(item_id, item["original_path"], ident)
    except Exception as e:
        db.update_item(item_id, error=str(e))




def refresh_music_cover(item_id):
    """Try to fill the cover art for a pending music item."""
    item = db.get_item(item_id)
    if not item or item["media_type"] != "music":
        return False
    if item["poster_url"]:
        return True
    if (item["cover_attempts"] or 0) >= 3:
        return False
    artist = item["artist"] if _meaningful_text(item["artist"]) else None
    album = item["album"] if _meaningful_text(item["album"]) else None
    title = item["detected_title"] or item["filename"]
    try:
        cover_url = music_meta.cover_url_for_path(
            item["original_path"], artist=artist, album=album, title=title,
        )
    except Exception:
        cover_url = None
    if cover_url:
        db.update_item(item_id, poster_url=cover_url, cover_attempts=0)
        return True
    db.update_item(item_id, cover_attempts=(item["cover_attempts"] or 0) + 1)
    return False


def _meaningful_text(value):
    if value is None:
        return False
    text = str(value).strip().lower()
    return bool(text) and text not in {"desconocido", "unknown", "n/a", "none", "-"}


def cleanup_missing_pending():
    """Limpia pendientes cuyo archivo de origen ya no existe en disco.

    Si el destino ya existe, primero se marca como movido. Si tampoco hay
    destino, se borra el registro huérfano.
    """
    removed = 0
    try:
        _reconciled, _removed = reconcile_pending_moves()
        removed += _removed
    except Exception:
        pass
    for it in db.list_items(status="pending"):
        path = it["original_path"]
        if path and not _path_exists(path):
            db.delete_item(it["id"])
            removed += 1
    return removed


def reconcile_pending_moves():
    """Repara movimientos que quedaron hechos en disco pero no en la BD.

    Si el NAS se apaga justo después de mover el archivo pero antes de guardar
    status='done', el origen desaparece y el destino ya existe. En ese caso no
    hay conflicto real ni copia extra: marcamos el item como movido.
    """
    reconciled = 0
    removed = 0
    items = db.list_items(status="processing") + db.list_items(status="pending")
    seen = set()
    for it in items:
        try:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            src = it["original_path"]
            if src and _path_exists(src):
                continue
            dest = it["dest_path"] or _expected_dest(it)
            if dest and _path_exists(dest):
                ok, message = _dest_size_ok(dest, it)
                if not ok:
                    db.update_item(
                        it["id"],
                        status="error",
                        dest_path=dest,
                        error=message,
                    )
                    continue
                db.update_item(
                    it["id"],
                    status="done",
                    dest_path=dest,
                    processed_at=_now(),
                    error=None,
                )
                reconciled += 1
            elif it["status"] == "pending":
                db.delete_item(it["id"])
                removed += 1
        except Exception:
            continue
    return reconciled, removed


def _path_exists(path):
    try:
        return bool(path and os.path.exists(path))
    except (OSError, ValueError, TypeError):
        return False


def _dest_size_ok(dest, item):
    expected = _safe_int(item["size_bytes"])
    if expected <= 0:
        return True, ""
    try:
        actual = os.path.getsize(dest)
    except OSError as exc:
        return False, f"No se pudo revisar el destino tras reinicio: {exc}"
    if actual == expected:
        return True, ""
    return False, (
        "Movimiento incompleto detectado tras reinicio: "
        f"el destino pesa {_format_bytes(actual)} y se esperaban {_format_bytes(expected)}. "
        "Conserva cualquier copia original que todavia exista y vuelve a descargar si falta."
    )


def _safe_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _format_bytes(value):
    n = float(_safe_int(value))
    units = ["B", "KB", "MB", "GB", "TB"]
    for unit in units:
        if n < 1024 or unit == units[-1]:
            break
        n /= 1024
    if unit in ("B", "KB"):
        return f"{int(n)} {unit}"
    return f"{n:.1f} {unit}"


def _expected_dest(item):
    try:
        return organizer.build_dest(item)
    except Exception:
        return None


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _desde_qbittorrent(root):
    """Archivos terminados según qBittorrent que el recorrido no ve.

    Caso real (05-12-2026): «La Niñera 3x14» bajó entero a
    `/volume1/descargas/The.Nanny…[TGx]/` y nunca llegó a la bandeja. La carpeta
    se podía ATRAVESAR (os.path.exists daba True) pero no LISTAR, así que
    `os.walk` no entraba y el escaneo decía «141 archivos, nada nuevo».
    qBittorrent sí sabe los nombres: se prueban uno por uno, y `stat` no necesita
    poder listar la carpeta.
    """
    from . import downloads
    datos = downloads.qb_list()
    if not datos.get("ok"):
        return []
    raiz = os.path.normcase(os.path.normpath((root or "").rstrip("/") or "/"))
    salida = []
    for t in datos.get("items") or []:
        if (t.get("progress") or 0) < 100:
            continue
        base = t.get("content_path") or ""
        # normpath/normcase: vale igual con «/» (NAS) que con «\» (pruebas en Windows).
        dentro = os.path.normcase(os.path.normpath(base)) if base else ""
        if not base or not (dentro == raiz or dentro.startswith(raiz + os.sep)):
            continue
        if os.path.isdir(base):
            for rel in downloads.qb_files(t.get("hash")):
                salida.append(os.path.join(base, rel))
        else:
            salida.append(base)
    return salida


def scan_once():
    """Recorre la carpeta de descargas una vez. Devuelve nº de archivos vistos."""
    root = config.get("downloads_dir")
    if not root or not os.path.isdir(root):
        return 0
    cleanup_missing_pending()
    seen = 0
    nuevos = 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _skip_dir(d)]
        for f in files:
            if _process_file(os.path.join(dirpath, f)) is not None:
                nuevos += 1
            seen += 1
    # Segunda pasada por la lista de qBittorrent: una carpeta que no se puede
    # listar es invisible para os.walk aunque el archivo esté ahí.
    for path in _desde_qbittorrent(root):
        if not path or not os.path.isfile(path):
            continue
        if _process_file(path) is not None:
            nuevos += 1
        seen += 1
    # Reintenta metadatos de lo que quedó pendiente sin reconocer (una sola pasada).
    refresh_pending_metadata()
    # Avisa si llegaron descargas nuevas para revisar.
    if nuevos:
        plural = "s" if nuevos != 1 else ""
        notify.notify(
            "NAS Organizer",
            f"Llegaron {nuevos} archivo{plural} nuevo{plural} para revisar.",
            config.get("app_url") or None,
        )
    return seen


def _skip_dir(name):
    low = (name or "").lower()
    return low in SKIP_DIR_NAMES or low.startswith("@eadir")


def _loop():
    while not _stop.is_set():
        try:
            scan_once()  # el esquema ya se crea una vez al arrancar (startup)
        except Exception:
            pass
        _stop.wait(POLL_INTERVAL)


def start_background():
    """Lanza el hilo de vigilancia en segundo plano."""
    global _thread
    with _thread_lock:
        if _thread and _thread.is_alive():
            return _thread
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="nas-watcher", daemon=True)
        _thread.start()
        return _thread


def stop():
    _stop.set()
