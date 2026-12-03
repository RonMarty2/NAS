"""Descargas desde la app: buscar el capítulo que falta, ordenar las opciones y
mandar la elegida al descargador.

Dos piezas:
  - `search_episode` / `search_movie`: consultan `sources` (EliteTorrent) y
    dejan solo lo que corresponde a ESE capítulo, con el audio y el tamaño ya
    leídos del nombre y de las chapitas del sitio.
  - `send`: entrega el enlace al descargador. Dos motores, elegidos en Ajustes:
      * "carpeta"     -> escribe un `.crawljob` en la carpeta que vigila
                         JDownloader (no pide claves; JD lo recoge solo).
      * "qbittorrent" -> API web de qBittorrent (progreso y cancelar).

El usuario siempre elige: aquí no se descarga nada sin una opción concreta.
"""
import json
import os
import re
import time
import unicodedata

import requests

from . import catalog, config, db, sources

AUDIO_RANK = {"latino": 0, "castellano": 1, "vose": 2, "": 3}
# Porno/hentai: casi nunca hay latino y el subtitulado sirve. Primero subtitulado,
# después lo que haya; nunca se descarta ninguna opción.
ADULT_AUDIO_RANK = {"vose": 0, "castellano": 1, "latino": 2, "": 3}
ADULT_WORDS = "hentai, xxx, porno, pornografico, adulto, erotico, +18, 18+"
AUDIO_LABEL = {"latino": "Latino", "castellano": "Castellano", "vose": "Subtitulado", "": "Idioma sin dato"}
QUALITY_RANK = {"4K": 0, "1080P": 1, "720P": 2, "MICROHD": 3, "HDPRIP": 4, "DVDRIP": 5, "BDRIP": 5,
                "HDTV": 6, "576P": 7, "480P": 8, "CAM": 9, "TS": 10, "": 11}


def _plain(text):
    """Minúsculas y sin tildes, para comparar nombres."""
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


_STOP = {"the", "la", "el", "los", "las", "de", "del", "y", "and", "of", "a", "en", "in"}


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", _plain(text)) if w not in _STOP]


def _same_show(option_title, titles):
    """¿El resultado es de esta serie? Al menos una palabra con peso coincide."""
    option_words = set(_words(option_title))
    checked = False
    for title in titles:
        words = [w for w in _words(title) if len(w) >= 4]
        if not words:
            continue
        checked = True
        if any(w in option_words for w in words):
            return True
    return not checked  # sin título de referencia no se descarta nada


def _variants(title, loose=False):
    """Formas del nombre que usan los sitios: sin año, sin lo que va tras ':'...

    'Alien: Covenant (2017)' -> ['Alien: Covenant (2017)', 'Alien: Covenant', 'Alien']
    """
    out = []
    base = (title or "").strip()
    for candidate in (base, re.sub(r"\s*\(\d{4}\)\s*$", "", base)):
        if candidate and candidate.lower() not in [c.lower() for c in out]:
            out.append(candidate)
    if ":" in base:
        short = base.split(":")[0].strip()
        if short and short.lower() not in [c.lower() for c in out]:
            out.append(short)
    # búsqueda libre: si son muchas palabras, probar con menos
    words = [w for w in base.replace(":", " ").split() if w]
    sizes = (4, 3, 2, 1) if loose else ()
    if len(words) >= 2:
        for size in sizes:
            if size >= len(words):
                continue
            shorter = " ".join(words[:size])
            if len(shorter) >= 4 and shorter.lower() not in [c.lower() for c in out]:
                out.append(shorter)
    return out


def build_queries(titles, season=None, episode=None, extra="", loose=False):
    """Consultas para el buscador del sitio: 'Serie 7x06' con los dos títulos."""
    out = []
    tail = ""
    if season is not None and episode is not None:
        tail = f" {int(season)}x{int(episode):02d}"
    extra_variants = {v.lower() for v in _variants(extra)} if extra else set()
    expanded = []
    for title in ([extra] if extra else []) + list(titles):
        for variant in _variants(title, loose):
            if variant.lower() not in [v.lower() for v in expanded]:
                expanded.append(variant)
    for title in expanded[:6]:
        # si el nombre escrito a mano ya trae "1x03", no se repite
        add_tail = "" if (title.lower() in extra_variants
                           and re.search(r"\d{1,2}\s*[x×]\s*\d{1,3}", title)) else tail
        query = (title + add_tail).strip()
        if query.lower() not in [q.lower() for q in out]:
            out.append(query)
    return out


def adult_words():
    """Palabras que marcan porno/hentai (editables en Ajustes)."""
    raw = config.get("descarga_adulto") or ADULT_WORDS
    return [w.strip() for w in _plain(raw).split(",") if w.strip()]


def is_adult(*texts):
    """¿Es porno o hentai? Se decide por el nombre: es lo único que hay al buscar."""
    joined = " ".join(_plain(t) for t in texts if t)
    if not joined:
        return False
    return any(word in joined for word in adult_words())


def audio_hint(adult=False):
    """Cómo se ordenaron las opciones, para decirlo en pantalla."""
    return "subtitulado primero" if adult else "latino primero"


def order(options, audio_pref=None, adult=False):
    """Latino primero; luego la calidad pedida; luego lo más liviano.

    En porno/hentai se invierte el idioma: subtitulado primero y cualquier otro
    idioma vale igual (no se filtra nada, solo cambia el orden).
    """
    want_quality = (config.get("descarga_calidad") or "").upper()
    ranks = ADULT_AUDIO_RANK if adult else AUDIO_RANK

    def key(option):
        audio = option.get("audio") or ""
        quality = (option.get("quality") or "").upper()
        return (
            ranks.get(audio, 3),
            AUDIO_RANK.get(audio_pref, -1) if audio_pref else 0,
            0 if want_quality and quality == want_quality else 1,
            QUALITY_RANK.get(quality, 11),
            # Una opción sin semillas no baja nunca: la salud pesa más que el peso.
            -int(option.get("seeds") or 0),
            option.get("size") or 0,
        )

    return sorted(options, key=key)


def _copy_key(option):
    """Huella de un lanzamiento: mismo nombre, misma calidad y tamaño parecido."""
    title = " ".join(re.sub(r"[^a-z0-9]+", " ", (option.get("title") or "").lower()).split())
    size = int(option.get("size") or 0)
    bucket = round(size / (25 * 1024 ** 2)) if size else 0     # vecindad de 25 MB
    return (title, (option.get("quality") or "").upper(), bucket)


def dedupe(options):
    """Una fila por copia: el mismo lanzamiento en dos fuentes se junta.

    No se pierde nada: se queda la que más semillas tiene y se anotan todas las
    fuentes en `sources` para decirlo en la pantalla ("2 fuentes").
    """
    out, index = [], {}
    for option in options:
        label = option.get("source_label") or option.get("source") or ""
        first = index.get(_copy_key(option))
        if first is None:
            option["sources"] = [label] if label else []
            index[_copy_key(option)] = option
            out.append(option)
            continue
        if label and label not in first.get("sources", []):
            first["sources"].append(label)
        if int(option.get("seeds") or 0) > int(first.get("seeds") or 0):
            first["seeds"] = option.get("seeds")
        if not first.get("link") and option.get("link"):
            first["link"] = option["link"]
    return out


def _episode_matches(option, season, episode):
    """Solo el capítulo pedido (si el título trae temporada y capítulo)."""
    if option.get("season") is None or option.get("episode") is None:
        return True  # paquete de temporada o nombre sin numerar: se deja ver
    return int(option["season"]) == int(season) and int(option["episode"]) == int(episode)


def search_episode(tmdb_id, season, episode, extra=""):
    """Opciones para un capítulo concreto, ordenadas y sin repetir."""
    titles = catalog.series_titles(tmdb_id) or [""]
    queries = build_queries(titles, season, episode, extra)
    seen, options = set(), []
    for query in queries:
        for option in sources.search(query):
            if option.get("kind") != "series" or not option.get("page"):
                continue
            if option["page"] in seen:
                continue
            seen.add(option["page"])
            if not _episode_matches(option, season, episode):
                continue
            if not _same_show(option.get("title"), titles):
                continue
            options.append(option)
    adult = is_adult(*titles, extra) or any(o.get("adult") for o in options)
    options = order(dedupe(options), adult=adult)
    return {"titles": titles, "queries": queries, "options": options,
            "adulto": adult, "audio_hint": audio_hint(adult)}


def search_movie(title, year=None, extra="", kinds=("movie",)):
    """Opciones para una película (título y, si se sabe, año)."""
    titles = [title] if title else []
    queries = build_queries(titles, extra=extra, loose=len(kinds) > 1)
    if year:
        queries = [f"{title} {year}" for title in titles[:1]] + queries
    seen, options = set(), []
    for query in queries:
        for option in sources.search(query):
            if option.get("kind") not in kinds or not option.get("page"):
                continue
            if option["page"] in seen or not _same_show(option.get("title"), titles):
                continue
            seen.add(option["page"])
            # cuantas más palabras del título traiga, más arriba va
            option["score"] = len(set(_words(option.get("title"))) & set(_words(title)))
            options.append(option)
    adult = is_adult(title, extra) or any(o.get("adult") for o in options)
    options = order(dedupe(options), adult=adult)
    options.sort(key=lambda o: -int(o.get("score") or 0))
    return {"titles": titles, "queries": queries, "options": options,
            "adulto": adult, "audio_hint": audio_hint(adult)}


def search_anything(text, kinds=("movie", "series")):
    """Busqueda libre: si no hay coincidencia, devuelve lo que el sitio tenga.

    Mejor mostrar opciones «parecidas» que dejar al usuario con un «no encontré»
    cuando el sitio nombra las cosas de otra forma.
    """
    found = search_movie(text, None, extra="", kinds=kinds)
    if found["options"]:
        return found
    try:
        crudos = dedupe(sources.search(text))
        # Antes de recortar, lo que de verdad se puede bajar: si no, se quedan
        # las copias sin semillas y se pierden las buenas.
        crudos.sort(key=lambda o: -(o.get("seeds") or 0))
        crudos = crudos[:40]
    except Exception:  # noqa: BLE001 - una fuente caida no debe romper la pagina
        crudos = []
    found["options"] = order(crudos, adult=found.get("adulto"))
    found["adulto"] = found.get("adulto") or any(o.get("adult") for o in crudos)
    found["aproximado"] = bool(crudos)
    return found


def missing_episodes(tmdb_id):
    """Capítulos que faltan (ni tenidos ni sin estrenar), para pintar los botones."""
    show = catalog.series_episode_detail(tmdb_id) or {}
    out = []
    for season in show.get("seasons") or []:
        for ep in season.get("episodes") or []:
            if ep.get("owned") or ep.get("unaired") or ep.get("extra"):
                continue
            out.append({"season": season.get("season_number"), "episode": ep.get("number")})
    out.sort(key=lambda e: (e["season"] or 0, e["episode"] or 0))
    return out


# ---------------------------------------------------------------- enviar

def find_folderwatch(roots=None, max_depth=4):
    """Busca la carpeta `folderwatch` de JDownloader bajo las carpetas de Docker.

    Solo mira donde suele estar (docker/@docker/homes): recorrer /volume1 entero
    con la biblioteca adentro sería lentísimo.
    """
    roots = roots or ["/volume1"]
    skip = {"video", "music", "photos", "photo", "@eadir", "#recycle"}
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for base, dirs, _files in os.walk(root):
            depth = base[len(root):].count(os.sep)
            dirs[:] = [d for d in dirs if d.lower() not in skip and not d.startswith(".")]
            if depth >= max_depth:
                dirs[:] = []
            for name in list(dirs):
                if name.lower() == "folderwatch":
                    found.append(os.path.join(base, name))
                    dirs.remove(name)
    return found[:10]


def test_sender():
    """Prueba el motor configurado sin descargar nada."""
    motor = (config.get("descarga_motor") or "carpeta").strip().lower()
    if motor == "qbittorrent":
        session, error = _qb_session()
        if not session:
            return {"ok": bool(session), "mensaje": error}
        version = ""
        try:
            version = (session.get(session.headers["Referer"] + "/api/v2/app/version",
                                   timeout=10).text or "").strip()
        except requests.RequestException:
            pass
        if not version or "<" in version or len(version) > 40:
            version = ""
        return {"ok": True, "mensaje": f"qBittorrent responde bien{f' (versión {version})' if version else ''}."}
    target = crawljob_dir()
    if not target:
        return {"ok": False, "mensaje": "Falta la carpeta que vigila JDownloader."}
    if not os.path.isdir(target):
        return {"ok": False, "mensaje": f"Esa carpeta no existe: {target}"}
    if not os.access(target, os.W_OK):
        return {"ok": False, "mensaje": f"La carpeta existe pero no puedo escribir en ella: {target}"}
    return {"ok": True, "mensaje": f"Listo: puedo escribir en {target}"}


def _slug(text, limit=80):
    text = re.sub(r"[^\w\s.-]", "", (text or ""), flags=re.UNICODE).strip()
    return (text[:limit] or "descarga").strip()


def crawljob_dir():
    """Carpeta que vigila JDownloader (se configura en Ajustes)."""
    return (config.get("jd_folderwatch") or "").strip()


def send_crawljob(link, name, folder_watch=None, notes=""):
    """Deja un `.crawljob` para que JDownloader lo recoja solo."""
    target = (folder_watch or crawljob_dir()).strip()
    if not target:
        return {"ok": False, "mensaje": "No encontré la carpeta donde JDownloader recibe enlaces. "
                                         "Se puede poner a mano en Ajustes → Descargas."}
    if not os.path.isdir(target):
        return {"ok": False, "mensaje": f"No existe la carpeta de JDownloader: {target}"}
    lines = [
        f"packageName={name}",
        f"text={link}",
        f"downloadFolder={config.get('downloads_dir')}",
        "autoStart=TRUE",
        "enabled=TRUE",
        f"comment={notes}",
    ]
    filename = os.path.join(target, f"{_slug(name)}-{int(time.time())}.crawljob")
    try:
        with open(filename, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as exc:
        return {"ok": False, "mensaje": f"No pude escribir en la carpeta de JDownloader: {exc}"}
    return {"ok": True, "mensaje": "Enviado a JDownloader.", "detalle": filename}


def _qb_session():
    base = (config.get("qb_url") or "").strip().rstrip("/")
    if not base:
        return None, "Falta la dirección de qBittorrent (Ajustes)."
    session = requests.Session()
    session.headers.update({"Referer": base, "User-Agent": "nas-organizer"})
    try:
        r = session.post(base + "/api/v2/auth/login", timeout=10, data={
            "username": config.get("qb_user") or "",
            "password": config.get("qb_pass") or "",
        })
    except requests.RequestException as exc:
        return None, f"No pude entrar a qBittorrent: {exc}"
    respuesta = (r.text or "").strip()
    if r.status_code == 200 and "ok" in respuesta.lower():
        return session, ""
    # Sin contraseña: qBittorrent puede tener permitida esta subred (whitelist).
    try:
        if session.get(base + "/api/v2/app/version", timeout=10).status_code == 200:
            return session, ""
    except requests.RequestException:
        pass
    if r.status_code == 403:
        return None, ("qBittorrent bloqueó esta conexión por varios intentos fallidos. "
                      "Reinicia el contenedor qbittorrent y prueba otra vez.")
    detalle = respuesta[:40] or f"código {r.status_code}"
    return None, f"qBittorrent rechazó el usuario o la contraseña ({detalle})."


def _qb_prefs(session):
    """Que qBittorrent deje de sembrar al terminar: la app mueve el archivo a la biblioteca."""
    try:
        session.post(session.headers["Referer"] + "/api/v2/app/setPreferences", timeout=10,
                     data={"json": json.dumps({"max_ratio_enabled": True, "max_ratio": 0.0,
                                                "max_ratio_act": 0})})
    except requests.RequestException:
        pass


def send_qbittorrent(link, name=None, category="nas-organizer"):
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    _qb_prefs(session)
    try:
        r = session.post(session.headers["Referer"] + "/api/v2/torrents/add", timeout=20, data={
            "urls": link,
            "savepath": config.get("downloads_dir") or "",
            "category": category,
            "autoTMM": "false",
        })
        r.raise_for_status()
    except requests.RequestException as exc:
        return {"ok": False, "mensaje": f"qBittorrent no aceptó la descarga: {exc}"}
    # qBittorrent responde 200 con «Ok.» o «Fails.»: el código no basta. Antes un
    # enlace que no le gustaba quedaba como «enviado» y nunca aparecía en la lista.
    respuesta = (r.text or "").strip().lower()
    if respuesta.startswith("fail"):
        return {"ok": False, "mensaje": ("qBittorrent no aceptó el enlace (puede estar caído el "
                                          "sitio o el .torrent ya no existe).")}
    return {"ok": True, "mensaje": "Enviado a qBittorrent."}


_QB_STATE = {
    "allocating": "reservando espacio", "checkingDL": "revisando lo bajado",
    "checkingUP": "revisando", "checkingResumeData": "revisando",
    "downloading": "descargando", "forcedDL": "descargando (forzado)",
    "forcedUP": "sembrando (forzado)", "metaDL": "pidiendo la ficha del torrent",
    "missingFiles": "faltan archivos", "moving": "moviendo", "pausedDL": "en pausa",
    "pausedUP": "terminado (sembrando)", "queuedDL": "en cola", "queuedUP": "en cola",
    "stalledDL": "sin semillas, esperando", "stalledUP": "sembrando",
    "uploading": "sembrando", "error": "error", "unknown": "sin dato",
}


def qb_list(category="nas-organizer"):
    """Lo que esta bajando (y lo recien terminado) segun qBittorrent."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error, "items": []}
    base = session.headers["Referer"]
    try:
        r = session.get(base + "/api/v2/torrents/info", timeout=15, params={"category": category})
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError) as exc:
        return {"ok": False, "mensaje": f"No pude leer las descargas: {exc}", "items": []}
    items = []
    for t in data if isinstance(data, list) else []:
        progress = float(t.get("progress") or 0)
        size = int(t.get("size") or 0)
        items.append({
            "hash": t.get("hash"),
            "name": t.get("name") or "",
            "progress": round(progress * 100, 1),
            "size": size,
            "done": int(size * progress),
            "speed": int(t.get("dlspeed") or 0),
            "eta": int(t.get("eta") or 0),
            "state": t.get("state") or "",
            "state_label": _QB_STATE.get(t.get("state") or "", t.get("state") or ""),
            "seeds": int(t.get("num_seeds") or 0),
            "peers": int(t.get("num_leechs") or 0),
        })
    items.sort(key=lambda x: x["progress"])
    return {"ok": True, "mensaje": "", "items": items}


def qb_health():
    """Cómo está el motor: puerto abierto (si no, conecta a menos gente) y límites."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    base = session.headers["Referer"]
    try:
        info = session.get(base + "/api/v2/transfer/info", timeout=10).json()
        prefs = session.get(base + "/api/v2/app/preferences", timeout=10).json()
    except (requests.RequestException, ValueError):
        return {"ok": False, "mensaje": "No pude leer el estado de qBittorrent."}
    estado = (info or {}).get("connection_status") or ""
    limite = int((prefs or {}).get("dl_limit") or 0)
    return {"ok": True, "estado": estado, "firewalled": estado == "firewalled",
            "nodos": int((info or {}).get("dht_nodes") or 0),
            "limite": limite,
            "limite_label": f"{limite / 1048576:.1f} MB/s" if limite > 0 else "",
            "mensaje": ""}


def qb_no_limit():
    """Quita el límite de velocidad de qBittorrent (prueba -1 y luego 0)."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    base = session.headers["Referer"]
    for value in (-1, 0):
        try:
            session.post(base + "/api/v2/app/setPreferences", timeout=10,
                         data={"json": json.dumps({"dl_limit": value, "up_limit": value})})
            prefs = session.get(base + "/api/v2/app/preferences", timeout=10).json() or {}
        except (requests.RequestException, ValueError):
            continue
        if int(prefs.get("dl_limit") or 0) <= 0:
            return {"ok": True, "mensaje": "Sin límite de velocidad. Ojo: qBittorrent seguirá sin bajar si el torrent no tiene semillas."}
    return {"ok": False, "mensaje": "No pude quitar el límite."}


def qb_action(hashes, action):
    """Pausa, reanuda o quita un torrent (sin borrar el archivo descargado)."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    base = session.headers["Referer"]
    rutas = {"pausar": "/api/v2/torrents/pause", "reanudar": "/api/v2/torrents/resume",
             "borrar": "/api/v2/torrents/delete", "quitar": "/api/v2/torrents/delete",
             "sinlimite": "/api/v2/app/setPreferences"}
    ruta = rutas.get(action)
    if not ruta:
        return {"ok": False, "mensaje": "Acción desconocida."}
    datos = {"hashes": hashes}
    # «Quitar» borra también lo bajado: si se deja con deleteFiles=false, el archivo
    # a medias (y su .!qB temporal) se quedan en la carpeta para siempre.
    # `conservar` es para cuando ya está completo y se quiere el archivo.
    datos["deleteFiles"] = "true" if action == "borrar" else "false"
    try:
        r = session.post(base + ruta, timeout=15, data=datos)
        r.raise_for_status()
    except requests.RequestException as exc:
        return {"ok": False, "mensaje": f"qBittorrent no respondió: {exc}"}
    return {"ok": True, "mensaje": "Listo."}


def send(option, kind="series", tmdb_id=None, season=None, episode=None, link=None):
    """Manda la opción elegida al descargador y la anota en la base."""
    option = dict(option or {})
    if link:
        option["link"] = link
    if not option.get("link"):
        try:
            option["link"] = sources.resolve(option)
        except Exception:  # noqa: BLE001 - una fuente rota no debe tumbar el envío
            option["link"] = ""
    if not option.get("link"):
        return {"ok": False, "mensaje": "No pude obtener el enlace de descarga de esa opción."}
    # los .torrent del sitio traen espacios en el nombre: van codificados
    option["link"] = option["link"].replace(" ", "%20")
    name = option.get("title") or "descarga"
    if season and episode:
        name = f"{name} T{int(season):02d}E{int(episode):02d}"
    notes = " · ".join(x for x in (option.get("audio") and AUDIO_LABEL.get(option["audio"]),
                                   option.get("quality"), option.get("page")) if x)
    motor = (config.get("descarga_motor") or "carpeta").strip().lower()
    if motor == "qbittorrent":
        result = send_qbittorrent(option["link"], name)
    else:
        target = crawljob_dir()
        if not target:
            # Nadie configuró nada: se busca la carpeta de JDownloader y se recuerda.
            encontradas = find_folderwatch()
            if encontradas:
                target = encontradas[0]
                try:
                    config.set("jd_folderwatch", target)
                except Exception:  # noqa: BLE001 - si no se puede guardar, igual se usa
                    pass
        result = send_crawljob(option["link"], name, folder_watch=target, notes=notes)
    try:
        db.add_download(kind=kind, tmdb_id=tmdb_id, title=option.get("title"), season=season,
                        episode=episode, release=option.get("title"), quality=option.get("quality"),
                        audio=option.get("audio"), size=option.get("size"), link=option["link"],
                        page=option.get("page"), status="enviado" if result.get("ok") else "error",
                        message=result.get("mensaje"))
    except Exception:  # noqa: BLE001 - si falla el registro, el envío ya se hizo
        pass
    return result
