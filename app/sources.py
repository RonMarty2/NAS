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
    """Enlace que se manda al descargador: la URL del .torrent en el sitio."""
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


def search(query, source="elitetorrent"):
    """Punto de entrada: todas las opciones para una consulta."""
    if source == "elitetorrent":
        return search_elitetorrent(query)
    return []
