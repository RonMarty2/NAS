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
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeoutError

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
TIMEOUT = (8, 25)

_ELITE = "https://www.elitetorrent.com"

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
    """Lee la página de resultados del sitio y devuelve las opciones (sin red)."""
    out = []
    soup = BeautifulSoup(html_text, "html.parser")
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


def search_elitetorrent(query):
    """Busca en EliteTorrent y devuelve opciones (sin resolver el enlace final)."""
    try:
        r = _session().get(_ELITE + "/", params={"s": query}, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException:
        return []
    return parse_results(r.text)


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
# Cuatro fuentes en paralelo, cada una con su tiempo. La que no responde no
# hunde la búsqueda: se devuelve lo que llegó y la pantalla lo dice.
_CACHE = {}
_CACHE_MAX = 300
_CACHE_TTL = 600          # 10 min: repetir la misma búsqueda debe ser instantáneo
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
        return list(table)
    chosen = [slug.strip() for slug in raw.split(",") if slug.strip() in table]
    return chosen or list(table)


def _cached(key):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit and (time.monotonic() - hit[1]) < _CACHE_TTL:
        return list(hit[0])
    return None


def _remember(key, options):
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = (list(options), time.monotonic())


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
    key = (query.lower(), tuple(wanted))
    hit = _cached(key)
    if hit is not None:
        return hit

    merged = []
    pool = ThreadPoolExecutor(max_workers=len(wanted))
    try:
        futures = {pool.submit(table[slug][1], query): slug for slug in wanted}
        for future in as_completed(futures, timeout=timeout):
            try:
                got = future.result() or []
            except Exception:  # noqa: BLE001 - una fuente rota no rompe la búsqueda
                got = []
            slug = futures[future]
            for option in got:
                option.setdefault("source", slug)
                option.setdefault("source_label", table[slug][0])
            merged.extend(got)
    except FuturesTimeoutError:
        pass                     # se queda con lo que ya llegó
    finally:
        pool.shutdown(wait=False)
    _remember(key, merged)
    return merged


def search(query, source="all"):
    """Punto de entrada: todas las opciones para una consulta."""
    if source in ("all", "", None):
        return search_all(query)
    if source == "elitetorrent":
        return search_elitetorrent(query)
    table = source_table()
    if source in table:
        return table[source][1](query) or []
    return []
