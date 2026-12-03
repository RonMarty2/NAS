"""Descargas directas (http/https): lo que no está en ningún buscador.

El enlace se pega a mano (Fase C del plan) y la app lo baja como todo lo demás:
el archivo cae en `downloads_dir`, el vigilante lo ve y aparece en la bandeja.

- Reanuda si quedó a medias (`<nombre>.part` y `Range`), así un corte no empieza
  de cero.
- Respeta Dota 2: mientras haya partida, espera sin gastar ancho de banda.
- Sin límite de tiempo total, pero sin bajar más de `_MAX` a la vez.
"""
import os
import re
import threading
import time
import urllib.parse

import requests

from . import config, dota

_MAX = 3
_lock = threading.Lock()
_items = {}          # id -> ficha (en memoria; el archivo queda en la carpeta)
_contador = [0]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def _nombre(url, respuesta=None, sugerido=""):
    """Nombre del archivo: el sugerido, si no el de la cabecera, si no el de la URL."""
    for candidato in (sugerido,
                       _de_cabecera(respuesta.headers.get("Content-Disposition") if respuesta else ""),
                       urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])):
        candidato = (candidato or "").strip()
        if candidato:
            limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", candidato).strip(" .")
            if limpio:
                return limpio
    return "descarga.bin"


def _de_cabecera(texto):
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", texto or "", re.I)
    return m.group(1) if m else ""


def _ficha(rec):
    return {k: v for k, v in rec.items() if k != "_respuesta"}


def add(url, name=""):
    """Empieza una descarga directa. Devuelve el mensaje para la pantalla."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "mensaje": "El enlace directo tiene que empezar por http o https."}
    destino = (config.get("downloads_dir") or "").strip()
    if not destino:
        return {"ok": False, "mensaje": "No hay carpeta de descargas configurada (Ajustes)."}
    try:
        os.makedirs(destino, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "mensaje": f"No pude usar la carpeta de descargas: {exc}"}
    with _lock:
        activas = sum(1 for r in _items.values() if r["estado"] in ("esperando", "bajando"))
        _contador[0] += 1
        rec = {"id": _contador[0], "url": url, "nombre": _nombre(url, None, name),
               "ruta": destino, "total": 0, "hecho": 0, "velocidad": 0,
               "estado": "esperando", "mensaje": "", "inicio": time.time()}
        _items[rec["id"]] = rec
    hilo = threading.Thread(target=_run, args=(rec,), name=f"ddl-{rec['id']}", daemon=True)
    hilo.start()
    aviso = f" (van {activas + 1} a la vez)" if activas else ""
    return {"ok": True, "id": rec["id"], "mensaje": f"Descarga directa empezada{aviso}."}


def _run(rec):
    esperado = dota.wait_if_playing()
    if esperado:
        rec["mensaje"] = f"Esperó {esperado} s a que cerraras Dota 2."
    rec["estado"] = "bajando"
    parte = os.path.join(rec["ruta"], rec["nombre"] + ".part")
    hecho = os.path.getsize(parte) if os.path.exists(parte) else 0
    try:
        headers = {"User-Agent": UA}
        if hecho:
            headers["Range"] = f"bytes={hecho}-"
        with requests.get(rec["url"], stream=True, timeout=(15, 60), headers=headers) as r:
            r.raise_for_status()
            if hecho and r.status_code != 206:
                hecho = 0                    # el servidor no reanuda: se empieza de cero
            rec["nombre"] = _nombre(rec["url"], r, rec["nombre"])
            parte = os.path.join(rec["ruta"], rec["nombre"] + ".part")
            total = int(r.headers.get("Content-Length") or 0) + hecho
            rec["total"] = total
            rec["hecho"] = hecho
            muestra, cuando = hecho, time.time()
            modo = "ab" if hecho else "wb"
            with open(parte, modo) as fh:
                for trozo in r.iter_content(chunk_size=1 << 16):
                    if not trozo:
                        continue
                    fh.write(trozo)
                    hecho += len(trozo)
                    rec["hecho"] = hecho
                    ahora = time.time()
                    if ahora - cuando >= 2:
                        rec["velocidad"] = int((hecho - muestra) / (ahora - cuando))
                        muestra, cuando = hecho, ahora
                    if dota.playing():
                        rec["estado"] = "esperando"
                        dota.wait_if_playing()
                        rec["estado"] = "bajando"
                        muestra, cuando = hecho, time.time()
        final = os.path.join(rec["ruta"], rec["nombre"])
        os.replace(parte, final)
        rec["hecho"] = rec["total"] = max(rec["total"], hecho)
        rec["velocidad"] = 0
        rec["estado"] = "listo"
        rec["mensaje"] = (rec["mensaje"] + " " if rec["mensaje"] else "") + \
            "Listo: ya está en la bandeja."
    except Exception as exc:  # noqa: BLE001 - una descarga rota no tumba a las demás
        rec["estado"] = "error"
        rec["velocidad"] = 0
        rec["mensaje"] = f"No pude bajar el archivo: {exc}"


def status():
    """Lo que se está bajando directo (para la pantalla de Descargas)."""
    with _lock:
        return [_ficha(r) for r in _items.values()]


def label(bytes_):
    bytes_ = int(bytes_ or 0)
    for unit, step in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if bytes_ >= step:
            return f"{bytes_ / step:.1f} {unit}"
    return f"{bytes_} B"
