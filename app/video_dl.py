"""Bajar un video desde un enlace de página (yt-dlp).

El botón «Pegar un enlace» ya entendía imanes, .torrent y archivos directos. Lo
que falta —y es lo que hace poderoso al sistema— es lo demás:

- páginas de streaming (Pluto TV, Tubi, RTVE a la carta, archive.org, Vimeo…)
- sitios que piden cuenta (ahí entran las **cookies**: exportadas del navegador
  con una extensión, guardadas en el NAS y elegidas en Ajustes)
- HLS/DASH sueltos que no acaban en .mp4

yt-dlp hace la extracción y ffmpeg (ya está en la imagen) junta video y audio.
El archivo queda en `downloads_dir`, así que el vigilante lo ve y aparece en la
bandeja como todo lo demás. Respeta Dota 2: si hay partida, espera.

Ajustes (Ajustes → Descargas):
    ytdlp_cookies  ruta a un cookies.txt dentro del NAS (opcional)
    ytdlp_format   formato de yt-dlp (por defecto: mejor video + mejor audio)
    ytdlp_extra    argumentos extra, separados por espacios (opcional)
"""
import os
import re
import threading
import time

from . import config, dota

ITEMS = {}
_LOCK = threading.Lock()
_CONTADOR = [0]
_MAX = 2


def disponible():
    """¿Está yt-dlp instalado en este contenedor?"""
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        return False


def _nombre_seguro(texto, default="video"):
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", texto or "").strip(" .")
    limpio = re.sub(r"\s+", " ", limpio)[:120]
    return limpio or default


def add(url, name=""):
    """Empieza la descarga de un enlace de página. Devuelve el mensaje a la pantalla."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "mensaje": "El enlace tiene que empezar por http o https."}
    if not disponible():
        return {"ok": False, "mensaje": "yt-dlp no está instalado en la app (reconstruye la imagen)."}
    destino = (config.get("downloads_dir") or "").strip()
    if not destino:
        return {"ok": False, "mensaje": "No hay carpeta de descargas configurada (Ajustes)."}
    try:
        os.makedirs(destino, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "mensaje": f"No pude usar la carpeta de descargas: {exc}"}
    with _LOCK:
        activas = sum(1 for r in ITEMS.values() if r["estado"] in ("esperando", "bajando"))
        if activas >= _MAX:
            return {"ok": False, "mensaje": f"Ya hay {activas} descargas de video; espera a que acaben."}
        _CONTADOR[0] += 1
        rec = {"id": _CONTADOR[0], "url": url, "nombre": _nombre_seguro(name or url),
               "ruta": destino, "total": 0, "hecho": 0, "velocidad": 0, "estado": "esperando",
               "mensaje": "", "inicio": time.time()}
        ITEMS[rec["id"]] = rec
    threading.Thread(target=_run, args=(rec,), name=f"video-{rec['id']}", daemon=True).start()
    return {"ok": True, "mensaje": "Bajando el video del enlace."}


def _opciones(rec):
    destino = rec["ruta"]
    plantilla = os.path.join(destino, "%(title).120B [%(id)s].%(ext)s")
    formato = (config.get("ytdlp_format") or "bv*+ba/b").strip() or "bv*+ba/b"
    opts = {
        "outtmpl": plantilla,
        "format": formato,
        "merge_output_format": "mkv",
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 10,
        "socket_timeout": 30,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "progress_hooks": [_progreso(rec)],
    }
    cookies = (config.get("ytdlp_cookies") or "").strip()
    if cookies and os.path.isfile(cookies):
        opts["cookiefile"] = cookies
    return opts


def _progreso(rec):
    def hook(d):
        if d.get("status") == "downloading":
            rec["estado"] = "bajando"
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            rec["total"] = int(total or 0)
            rec["hecho"] = int(d.get("downloaded_bytes") or 0)
            velocidad = d.get("speed")
            if velocidad:
                rec["velocidad"] = int(velocidad)
        elif d.get("status") == "finished":
            rec["estado"] = "juntando"
            rec["velocidad"] = 0
    return hook


def _run(rec):
    try:
        import yt_dlp
    except ImportError:
        rec["estado"] = "error"
        rec["mensaje"] = "yt-dlp no está instalado."
        return
    esperado = dota.wait_if_playing()
    if esperado:
        rec["mensaje"] = f"Esperó {esperado} s a que cerraras Dota 2."
    rec["estado"] = "bajando"
    try:
        with yt_dlp.YoutubeDL(_opciones(rec)) as ydl:
            info = ydl.extract_info(rec["url"], download=True)
            rec["nombre"] = _nombre_seguro(info.get("title") or rec["nombre"])
        rec["estado"] = "listo"
        rec["mensaje"] = ((rec["mensaje"] + " ") if rec["mensaje"] else "") + \
            "Listo: ya está en la bandeja."
    except Exception as exc:  # noqa: BLE001 - una descarga rota no tumba a las demás
        rec["estado"] = "error"
        rec["velocidad"] = 0
        rec["mensaje"] = f"No pude bajarlo: {str(exc)[:180]}"


def status():
    with _LOCK:
        return [{k: v for k, v in r.items()} for r in ITEMS.values()]
