"""Buscadores de descargas.

Devuelven opciones normalizadas para que la app las muestre y el usuario elija:

    {"source": "elitetorrent", "kind": "series"|"movie", "title": ..., "page": ...,
     "size": bytes, "quality": "1080p", "audio": "latino"|"castellano"|"vose"|"",
     "season": n, "episode": n}

`resolve(option)` entrega el enlace que se manda al descargador (hoy: la URL del
.torrent). Cada fuente es independiente: si una falla, las demás siguen.

EliteTorrent esconde el enlace de descarga detrás de un acortador propio: el HTML
trae `acortame-esto.com/s.php?i=<base64>` y la URL real sale de decodificar en
base64 varias veces y aplicar rot13 (la ruta termina en `.torrent`). Es estable,
pero si cambia, se arregla en una sola función (`_decode_short()`), y el usuario
siempre puede pegar un enlace a mano.
"""
import base64
import codecs
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeoutError

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
TIMEOUT = (8, 25)

_ELITE = "https://www.elitetorrent.com"
# Cuando el dominio principal no contesta (se cae o lo bloquean), se prueban los
# espejos. El contenido es el mismo: el mismo parser, la misma búsqueda.
_ELITE_ESPEJOS = ("https://www.elitetorrent.wf", "https://www.elitetorrent.bz")

# Nombre del idioma según la chapita que pinta el sitio.
_AUDIO_IMG = {
    "latino.png": "latino",
    "espanol.png": "castellano",
    "vose.png": "vose",
    "subtitulado.png": "vose",
}

_SIZE_RE = re.compile(r"([\d.,]+)\s*(GB|MB|KB|B)s?", re.I)
_UNITS = {"GB": 1024 ** 3, "MB": 1024 ** 2, "KB": 1024, "B": 1}
_SE_RE = re.compile(r"(\d{1,2})\s*[x×]\s*(\d{1,3})", re.I)


def _session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9"})
    return s


def _num(text):
    """'1.45 GBs' -> 1556925645 (bytes). Acepta coma o punto decimal."""
    m = _SIZE_RE.search((text or "").replace("\xa0", " "))
    if not m:
        return 0
    raw = m.group(1).strip()
    if "," in raw and "." in raw:            # 1.234,56
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:                          # 1,45  ó  1,234
        raw = raw.replace(",", "") if len(raw.split(",")[-1]) == 3 else raw.replace(",", ".")
    elif "." in raw:                          # 1.45  ó  1.234
        whole, dec = raw.rsplit(".", 1)
        if len(dec) == 3 and len(whole) <= 3:
            raw = raw.replace(".", "")
    try:
        return int(float(raw) * _UNITS[m.group(2).upper()])
    except (TypeError, ValueError):
        return 0


def _audio_of(text, badge_src):
    """Audio según la chapita del sitio y, si no hay, por el nombre."""
    for name, value in _AUDIO_IMG.items():
        if name in (badge_src or ""):
            return value
    low = (text or "").lower()
    if "latino" in low:
        return "latino"
    if "castellano" in low or "español" in low or "espanol" in low:
        return "castellano"
    if "vose" in low or "subtitulad" in low:
        return "vose"
    return ""


def _quality_of(text):
    low = (text or "").lower()
    for q in ("2160p", "4k", "1080p", "720p", "576p", "480p", "microhd", "hdrip", "dvdrip", "brrip", "hdtv", "cam", "ts"):
        if q in low:
            return "4K" if q in ("2160p", "4k") else q.upper() if q[-1].isdigit() else q.upper()
    return ""


def _decode_short(payload):
    """acortame-esto: base64 varias veces y al final rot13 -> ruta '/wp-content/...'."""
    text = payload.strip()
    for _ in range(6):
        try:
            text = base64.b64decode(text + "=" * (-len(text) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            break
        if text.startswith("/") or text.startswith("http"):
            break
    rotated = codecs.decode(text, "rot13")
    for candidate in (rotated, text):
        if candidate.startswith("/") or candidate.startswith("http"):
            return candidate
    return ""


def parse_results(html_text):
    """Lee la página de resultados del sitio y devuelve las opciones (sin red).

    OJO con la página de «no hay resultados»: el sitio igual pone una lista
    («También pueden interesarte otros torrent») y leerla como si fueran
    resultados hacía que la app dijera «encontraron algo pero ninguna copia es
    ese capítulo» enseñando películas que no tenían nada que ver.
    """
    out = []
    if not html_text:
        return out
    if re.search(r"no\s+se\s+han\s+encontrado\s+resultados", html_text, re.I):
        return out
    soup = BeautifulSoup(html_text, "html.parser")
    for viejo in soup.select(".not_results"):
        viejo.decompose()
    for li in soup.select("ul.miniboxs > li"):
        name = li.select_one("a.nombre")
        if not name:
            continue
        page = name.get("href") or ""
        title = (name.get("title") or name.get_text(" ", strip=True) or "").strip()
        if not page or not title:
            continue
        badge = ""
        img = li.select_one(".imagen span img")
        if img:
            badge = img.get("data-src") or img.get("src") or ""
        quality = ""
        for mark in li.select(".imagen span.marca"):
            text = mark.get_text(" ", strip=True)
            if text and not quality:
                quality = text.strip()
        size_el = li.select_one(".voto1 .dig1") or li.select_one(".voto1")
        size = _num(size_el.get_text(" ", strip=True) if size_el else "")
        season = episode = None
        m = _SE_RE.search(title)
        if m:
            season, episode = int(m.group(1)), int(m.group(2))
        kind = "series" if "/series/" in page else "movie"
        out.append({
            "source": "elitetorrent",
            "kind": kind,
            "title": title,
            "page": page,
            "size": size,
            "quality": _quality_of(quality) or _quality_of(title),
            "audio": _audio_of(title, badge),
            "season": season,
            "episode": episode,
        })
    return out


_ELITE_TURNO = {"t": 0.0}
_ELITE_TURNO_LOCK = threading.Lock()


def search_elitetorrent(query):
    """Busca en EliteTorrent y devuelve opciones (sin resolver el enlace final).

    Con turno: el plan manda 3-5 consultas por fuente a la vez y el sitio no
    quiere ráfagas (empezó a responder vacío).
    """
    for base in (_ELITE,) + _ELITE_ESPEJOS:
        for intento in (0, 1):
            with _ELITE_TURNO_LOCK:
                ahora = time.monotonic()
                espera = max(0.0, _ELITE_TURNO["t"] + 0.4 - ahora)
                _ELITE_TURNO["t"] = ahora + espera
            if espera:
                time.sleep(espera)
            try:
                r = _session().get(base + "/", params={"s": query}, timeout=TIMEOUT)
                r.raise_for_status()
            except requests.RequestException:
                time.sleep(0.6)
                continue
            if not r.text.strip():        # respuesta vacía = nos apuró: otro intento
                time.sleep(0.8)
                continue
            return parse_results(r.text)
    return []


def resolve(option):
    """Enlace que se manda al descargador: el imán si la fuente lo da, si no el .torrent."""
    link = (option.get("link") or "").strip()
    if link:
        return link
    page = option.get("page") or ""
    if not page:
        return ""
    try:
        r = _session().get(page, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException:
        return ""
    for payload in re.findall(r"s\.php\?i=([A-Za-z0-9+/=]+)", r.text):
        path = _decode_short(payload)
        if path.endswith(".torrent"):
            return path if path.startswith("http") else _ELITE + path
    magnet = re.search(r"magnet:\?[^\"'<>\s]+", r.text)
    return magnet.group(0) if magnet else ""


_DETAILS = {}            # página -> ficha (evita pedir dos veces la misma)
_DETAILS_MAX = 500
_DETAILS_LOCK = threading.Lock()


def _abs(url):
    """El sitio da rutas a medias ('/wp-content/...'): se completan."""
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return _ELITE + url
    return url


def parse_details(html_text):
    """Carátula, sinopsis y datos de la ficha de una opción (sin red).

    La ficha del sitio trae: meta og:image (la portada), <h4>Detalles</h4> con el
    argumento, y «Información técnica» (fecha, tamaño, género, idioma, subtítulo,
    formato, calidad). Con eso se sabe cuál opción es cuál antes de bajar.
    """
    soup = BeautifulSoup(html_text, "html.parser")
    out = {"poster": "", "synopsis": "", "genres": "", "year": None,
           "language": "", "subtitles": "", "quality": ""}

    meta = soup.find("meta", attrs={"property": "og:image"}) or soup.find("meta", attrs={"name": "twitter:image"})
    if meta and meta.get("content"):
        out["poster"] = _abs(meta.get("content"))
    if not out["poster"]:
        img = soup.select_one("img[data-src*='/portadas/'], img[src*='/portadas/']")
        if img:
            out["poster"] = _abs(img.get("data-src") or img.get("src"))

    for span in soup.select("p.descrip span"):
        text = span.get_text(" ", strip=True)
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key.startswith("fecha"):
            year = re.search(r"(19|20)[0-9]{2}", value)
            out["year"] = int(year.group(0)) if year else None
        elif key.startswith("genero") or key.startswith("género"):
            out["genres"] = re.sub(r"\s*,\s*", ", ", value).strip(" ,")
        elif key.startswith("idioma"):
            out["language"] = value
        elif key.startswith("subtitulo") or key.startswith("subtítulo"):
            out["subtitles"] = value
        elif key.startswith("calidad"):
            out["quality"] = value

    head = soup.find("h4", string=re.compile(r"detalles", re.I))
    if head:
        para = head.find_next("p")
        if para:
            out["synopsis"] = " ".join(para.get_text(" ", strip=True).split())
    return out


def details(page, timeout=TIMEOUT):
    """Ficha de una opción (carátula y sinopsis). Cacheada; si falla, {}."""
    page = (page or "").strip()
    if not page.startswith("http"):
        return {}
    cached = _DETAILS.get(page)
    if cached is not None:
        return cached
    try:
        r = _session().get(page, timeout=timeout)
        r.raise_for_status()
    except requests.RequestException:
        return {}
    data = parse_details(r.text)
    with _DETAILS_LOCK:
        if len(_DETAILS) >= _DETAILS_MAX:
            _DETAILS.clear()
        _DETAILS[page] = data
    return data


# ---------------------------------------------------------------- agregador
# Cinco fuentes en paralelo, cada una con su tiempo. La que no responde no
# hunde la búsqueda: se devuelve lo que llegó y la pantalla lo dice.
_CACHE = {}
_CACHE_MAX = 500
_CACHE_TTL = 600          # 10 min cuando sí encontró algo: repetir es instantáneo
_CACHE_EMPTY_TTL = 60     # 1 min cuando no encontró nada. Antes eran 10 min: una
#                           fuente caída (o una consulta mal escrita) dejaba la
#                           pantalla en «no hay nada» aunque la siguiente sí trajera.
_CACHE_LOCK = threading.Lock()


def source_table():
    """slug -> (etiqueta, función). Las de RSS/JSON se cargan aquí para no
    hacer un ciclo de importaciones (feed_sources usa los ayudantes de este)."""
    from . import feed_sources
    return {
        "elitetorrent": ("EliteTorrent", search_elitetorrent),
        "nyaa": ("Nyaa", feed_sources.search_nyaa),
        "sukebei": ("Sukebei", feed_sources.search_sukebei),
        "tpb": ("The Pirate Bay", feed_sources.search_tpb),
        "prowlarr": ("Prowlarr", search_prowlarr),
    }


def enabled_sources():
    """Las que el usuario dejó activas en Ajustes (todas, si no eligió)."""
    from . import config
    table = source_table()
    raw = ""
    try:
        raw = (config.get("descarga_fuentes") or "").strip()
    except Exception:  # noqa: BLE001 - sin ajustes, se usan todas
        raw = ""
    if not raw:
        slugs = [s for s in table if s != "prowlarr"]
        if (config.get("prowlarr_url") or "").strip():
            slugs.append("prowlarr")
        return slugs
    chosen = [slug.strip() for slug in raw.split(",") if slug.strip() in table]
    if "prowlarr" in chosen and not (config.get("prowlarr_url") or "").strip():
        chosen.remove("prowlarr")     # pedida pero sin configurar: no cuenta
    return chosen or [s for s in table if s != "prowlarr"]


def _cached(key):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if not hit:
        return None
    options, when = hit
    ttl = _CACHE_TTL if options else _CACHE_EMPTY_TTL
    if (time.monotonic() - when) < ttl:
        # Copia también de cada opción: `downloads._prepare` le escribe encima
        # (pack, covers, season) y con la lista sola se ensuciaba lo cacheado.
        return [dict(o) for o in options]
    return None


def _remember(key, options):
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            # Fuera lo más viejo, no todo: tirar la caché entera por una consulta
            # nueva volvía a pedir lo mismo en cada búsqueda.
            oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][1])[: _CACHE_MAX // 4]
            for old_key, _ in oldest:
                _CACHE.pop(old_key, None)
        _CACHE[key] = ([dict(o) for o in options], time.monotonic())


def _one(slug, query):
    """Una fuente y una consulta, con su propia caché."""
    query = (query or "").strip()
    table = source_table()
    if not query or slug not in table:
        return []
    key = (query.lower(), (slug,))
    hit = _cached(key)
    if hit is not None:
        return hit
    try:
        got = table[slug][1](query) or []
    except Exception:  # noqa: BLE001 - una fuente rota no rompe la búsqueda
        got = []
    for option in got:
        option.setdefault("source", slug)
        option.setdefault("source_label", table[slug][0])
    _remember(key, got)
    return got


def _option_key(option):
    """Huella para no repetir la misma opción si la trajeron dos consultas."""
    link = option.get("link") or ""
    if link:
        return link.split("&")[0] or link
    return (option.get("page") or "", (option.get("title") or "").lower())


def search_plan(pairs, timeout=22):
    """Varias (fuente, consulta) a la vez, todas en paralelo.

    Devuelve `(opciones, por_fuente)`. `por_fuente` cuenta lo que trajo cada
    fuente y sirve para decir con nombres quién no lo tiene («EliteTorrent no lo
    tiene; TPB tiene la temporada 7») en vez de un «no encontré» mudo.

    El tiempo es global: las consultas que no llegan no esperan a las demás.
    Sin esto, cada consulta iba en serie y ampliar las formas del nombre (lo que
    hace que encuentre) costaba 10 s por capítulo.
    """
    table = source_table()
    limpios, vistos = [], set()
    for pair in pairs or []:
        try:
            slug, query = pair[0], (pair[1] or "").strip()
        except (TypeError, IndexError):
            continue
        if slug not in table or not query:
            continue
        key = (slug, query.lower())
        if key in vistos:
            continue
        vistos.add(key)
        limpios.append((slug, query))
    por_fuente = {table[slug][0]: 0 for slug, _ in limpios}
    if not limpios:
        return [], por_fuente
    opciones, claves = [], set()
    pool = ThreadPoolExecutor(max_workers=min(16, len(limpios)))
    try:
        futures = {pool.submit(_one, slug, query): slug for slug, query in limpios}
        for future in as_completed(futures, timeout=timeout):
            slug = futures[future]
            try:
                got = future.result() or []
            except Exception:  # noqa: BLE001 - una fuente rota no rompe la búsqueda
                got = []
            label = table[slug][0]
            for option in got:
                key = _option_key(option)
                if key in claves:
                    continue
                claves.add(key)
                opciones.append(option)
                por_fuente[label] += 1
    except FuturesTimeoutError:
        pass                      # se queda con lo que ya llegó
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return opciones, por_fuente


def search_all(query, only=None, timeout=16):
    """Busca en todas las fuentes activas a la vez y junta las opciones.

    `only` permite pedir una o varias (nombres separados por coma o una lista).
    """
    query = (query or "").strip()
    if not query:
        return []
    table = source_table()
    if only:
        wanted = [only] if isinstance(only, str) else list(only)
        wanted = [w.strip() for part in wanted for w in part.split(",") if w.strip() in table]
    else:
        wanted = enabled_sources()
    if not wanted:
        return []
    opciones, _por_fuente = search_plan([(slug, query) for slug in wanted], timeout=timeout)
    return opciones


def search(query, source="all"):
    """Punto de entrada: todas las opciones para una consulta."""
    if source in ("all", "", None):
        return search_all(query)
    return _one(source, query)


# ---------------------------------------------------------------- diagnóstico
def probe(query="", only=None):
    """Mide cada fuente desde donde corre la app (el NAS): ¿responde? ¿cuánto tarda?

    Esto existe porque el PC y el NAS no ven la misma internet: varios sitios que
    desde el PC no abren sí responden desde el NAS (y al revés). Sin medir, se
    eligen fuentes de oído.
    """
    query = (query or "").strip() or "big bang theory S07E06"
    table = source_table()
    slugs = ([only] if isinstance(only, str) else list(only)) if only else enabled_sources()
    salida = []
    for slug in slugs:
        if slug not in table:
            continue
        label, funcion = table[slug]
        t0 = time.monotonic()
        error, opciones = "", []
        try:
            opciones = funcion(query) or []
        except Exception as exc:  # noqa: BLE001 - se informa, no se esconde
            error = f"{type(exc).__name__}: {str(exc)[:120]}"
        # `ok` = encontró algo; `responde` = contestó. Un sitio que contesta y no
        # lo tiene no está caído: decirle «✖» a una fuente sana manda a arreglar lo
        # que no está roto (EliteTorrent es castellano y el nombre de prueba es en
        # inglés: siempre da 0 y siempre salía en rojo).
        salida.append({"fuente": slug, "etiqueta": label, "ok": bool(opciones),
                       "responde": not error, "opciones": len(opciones),
                       "ms": int((time.monotonic() - t0) * 1000), "error": error})
    return salida


# ---------------------------------------------------------------- Prowlarr
def search_prowlarr(query):
    """Prowlarr: un contenedor con muchos indexadores a la vez (API JSON).

    No está instalado hoy; si algún día se pone (Ajustes → Prowlarr URL y key),
    entra como una fuente más sin tocar nada del resto. Devuelve `[]` si no está
    configurado: la app funciona igual con las cuatro públicas.
    """
    from . import config
    base = (config.get("prowlarr_url") or "").strip().rstrip("/")
    key = (config.get("prowlarr_key") or "").strip()
    if not base or not key:
        return []
    try:
        r = _session().get(base + "/api/v1/search", timeout=TIMEOUT,
                           params={"query": query, "type": "search", "limit": 60},
                           headers={"X-Api-Key": key})
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError):
        return []
    from . import feed_sources
    out = []
    for row in data if isinstance(data, list) else []:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        link = row.get("magnetUrl") or row.get("downloadUrl") or row.get("guid") or ""
        if link and not link.startswith("magnet:") and "apikey=" not in link:
            link += ("&" if "?" in link else "?") + "apikey=" + urllib.parse.quote(key)
        season, episode = feed_sources.infer_season_episode(title)
        kind = feed_sources.infer_kind(title)
        cats = [int(c) for c in (row.get("categories") or []) if str(c).isdigit()]
        if any(2000 <= c < 3000 for c in cats):
            kind = "movie"
        elif any(5000 <= c < 6000 for c in cats):
            kind = "series"
        out.append({
            "source": "prowlarr", "source_label": (row.get("indexer") or "Prowlarr"),
            "kind": kind, "title": title, "page": row.get("infoUrl") or link,
            "link": link, "size": int(row.get("size") or 0),
            "quality": feed_sources.infer_quality(title),
            "audio": feed_sources.infer_audio(title),
            "seeds": int(row.get("seeders") or 0), "peers": int(row.get("leechers") or 0),
            "season": season, "episode": episode,
        })
    return out
