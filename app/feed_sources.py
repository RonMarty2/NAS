"""Fuentes que hablan por RSS o JSON (Nyaa, Sukebei y The Pirate Bay).

Aquí no se raspa HTML: Nyaa y su división adulta (Sukebei) publican un RSS con
semillas, tamaño y el infoHash; The Pirate Bay (apibay.org) devuelve JSON con lo
mismo. Las tres entregan el **imán** directo, así que mandar a descargar es más
simple y más confiable que leer una ficha.

Cada opción sale con la misma forma que las de EliteTorrent y además:
    "link": "magnet:?xt=..."   (sin red al enviar),  "seeds": n, "peers": n,
    "source": "nyaa"|"sukebei"|"tpb",  "source_label": "Nyaa"|...

`parse_rss()` y `parse_apibay()` trabajan sobre texto ya bajado: eso permite
probarlos sin conexión en tests/test_reconocimiento.py.
"""
import datetime
import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
TIMEOUT = (5, 12)

TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
]

# Tamaño con las unidades que usa Nyaa ("1.4 GiB") y las de EliteTorrent ("1.45 GBs").
_SIZE_RE = re.compile(r"([\d.,]+)\s*(TiB|GiB|MiB|KiB|TB|GB|MB|KB|B)", re.I)
_UNITS = {"TIB": 1024 ** 4, "TB": 1024 ** 4, "GIB": 1024 ** 3, "GB": 1024 ** 3,
          "MIB": 1024 ** 2, "MB": 1024 ** 2, "KIB": 1024, "KB": 1024, "B": 1}
_QUALITY_RE = re.compile(r"\b(2160p|4k|1080p|720p|576p|480p|360p|microhd|hdrip|bdrip|dvdrip)\b", re.I)
_QUALITY = {"2160P": "4K", "4K": "4K", "1080P": "1080P", "720P": "720P", "576P": "576P",
            "480P": "480P", "360P": "360P", "MICROHD": "MICROHD", "HDRIP": "HDRIP",
            "BDRIP": "BDRIP", "DVDRIP": "DVDRIP"}
_EP_RE = re.compile(r"(?:\bS(\d{1,2})[\s._-]*E(\d{1,4})\b)|(?:[\s_-](\d{1,4})(?:v\d)?[\s_\-\[])", re.I)
# Palabras que delatan el idioma en el nombre del archivo.
_AUDIO_WORDS = [
    (re.compile(r"\blatino\b|\blat\b|audio latino", re.I), "latino"),
    (re.compile(r"\bcastellano\b|\bespa[nñ]ol\b|\bspanish\b|\bspa\b", re.I), "castellano"),
    (re.compile(r"\bvose\b|\bvosi\b|\bsub(?:titulad[oa]s?)?[\s._-]?(?:esp|es)\b|subt[ií]tulos? espa", re.I), "vose"),
]


def _lazy_sources():
    """Los ayudantes de texto viven en sources.py; importarlos aquí evita el ciclo."""
    from . import sources
    return sources


def parse_size(text):
    """'1.4 GiB' -> bytes. Acepta coma o punto decimal y varios sistemas."""
    raw = (text or "").replace("\xa0", " ").strip()
    m = _SIZE_RE.search(raw)
    if not m:
        return 0
    num = m.group(1).strip()
    if "," in num and "." in num:            # 1.234,56
        num = num.replace(".", "").replace(",", ".")
    elif "," in num:
        num = num.replace(",", "") if len(num.split(",")[-1]) == 3 else num.replace(",", ".")
    try:
        value = float(num)
    except ValueError:
        return 0
    return int(value * _UNITS.get(m.group(2).upper(), 1))


def _bytes_or_size(text):
    """apibay da los bytes pelados ('1517317427'); Nyaa da '1.4 GiB'."""
    text = str(text or "").strip()
    if text.isdigit():
        return int(text)
    return parse_size(text)


def infer_quality(text):
    m = _QUALITY_RE.search(text or "")
    return _QUALITY.get(m.group(1).upper(), "") if m else ""


def infer_audio(text):
    for pattern, tag in _AUDIO_WORDS:
        if pattern.search(text or ""):
            return tag
    return ""


def infer_season_episode(title):
    """Temporada/capítulo del nombre; (None, n) cuando solo se sabe el capítulo."""
    # «S01E01E02» (capítulo doble) también tiene que dar temporada y capítulo: con
    # \b al final no casaba, quedaba como «sin numerar» y colaba para CUALQUIER
    # capítulo. Caso real: el reboot de 2016 se mandó como si fuera el 5x28.
    m = re.search(r"\bS(\d{1,2})[\s._-]*E(\d{1,4})(?!\d)", title or "", re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    for m in _EP_RE.finditer(title or ""):
        if m.group(3):
            return None, int(m.group(3))
    return None, None


def infer_kind(title):
    """Serie si el nombre trae capítulo o lote de capítulos; película si no."""
    season, episode = infer_season_episode(title)
    if episode is not None or re.search(r"\b(completa|season|temporada|batch|S\d{1,2})\b", title or "", re.I):
        return "series"
    return "movie"


def magnet(info_hash, name="", trackers=None):
    if not info_hash:
        return ""
    parts = ["magnet:?xt=urn:btih:" + info_hash.strip(), "dn=" + urllib.parse.quote(name or "")]
    for tracker in (trackers if trackers is not None else TRACKERS):
        parts.append("tr=" + urllib.parse.quote(tracker, safe=""))
    return "&".join(parts)


# ---------------------------------------------------------------- Nyaa / Sukebei
_NYAA_HOSTS = {"nyaa": "https://nyaa.si", "sukebei": "https://sukebei.nyaa.si"}
_SORT = {"semillas": "seeders", "reciente": "id", "tamano": "size", "descargas": "downloads"}


def _schema(host):
    # El espacio de nombres cambia con el dominio: se toma del propio documento.
    return "{https://%s/xmlns/nyaa}" % host.split("//")[-1]


def parse_rss(xml_text, source="nyaa"):
    """Lee el RSS de Nyaa/Sukebei y devuelve opciones (sin red)."""
    out = []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return out
    ns = ""
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.endswith("}infoHash"):
            ns = el.tag[: el.tag.index("}") + 1]
            break
    label = "Sukebei" if source == "sukebei" else "Nyaa"
    for item in root.iter("item"):
        def text_of(tag):
            # title/link/guid van sin espacio de nombres; seeders/infoHash con él.
            el = item.find(tag) if item.find(tag) is not None else (item.find(ns + tag) if ns else None)
            return (el.text or "").strip() if el is not None else ""
        title = text_of("title")
        if not title:
            continue
        guid = item.find("guid")
        page = (guid.text or "").strip() if guid is not None else ""
        hash_el = item.find(ns + "infoHash") if ns else None
        info_hash = (hash_el.text or "").strip() if hash_el is not None else ""
        season, episode = infer_season_episode(title)
        out.append({
            "source": source, "source_label": label,
            "kind": infer_kind(title), "title": title,
            "page": page,
            "link": magnet(info_hash, title),
            "size": parse_size(text_of("size")),
            "quality": infer_quality(title),
            "audio": infer_audio(title),
            "season": season, "episode": episode,
            "seeds": int(text_of("seeders") or 0),
            "peers": int(text_of("leechers") or 0),
            "adult": source == "sukebei",
            "has_details": False,
        })
    return out


def search_nyaa(query):
    return _search_rss(query, "nyaa")


def search_sukebei(query):
    return _search_rss(query, "sukebei")


# Turno por sitio: apibay.org corta (respuestas vacías) cuando le llegan varias
# consultas a la vez, y el plan de búsqueda manda 2-4 por fuente en paralelo. Se
# reserva un turno por sitio y se reintenta lo que vuelve 429/5xx.
_TURNO = {}
_TURNO_LOCK = threading.Lock()


def _get(url, key, params=None, headers=None, min_interval=0.4, intentos=3):
    """GET con turno y reintento. Devuelve la respuesta o None."""
    for intento in range(intentos):
        with _TURNO_LOCK:
            ahora = time.monotonic()
            espera = max(0.0, _TURNO.get(key, 0.0) + min_interval - ahora)
            _TURNO[key] = ahora + espera
        if espera:
            time.sleep(espera)
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT,
                             headers=headers or {"User-Agent": UA})
        except requests.RequestException:
            time.sleep(0.5 * (intento + 1))
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(1.0 * (intento + 1))
            continue
        return r
    return None


def _search_rss(query, source):
    host = _NYAA_HOSTS[source]
    params = {"page": "rss", "q": query, "c": "0_0", "f": "0"}
    r = _get(host + "/", key=source, params=params, min_interval=0.5,
             headers={"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9"})
    if r is None:
        return []
    try:
        r.raise_for_status()
    except requests.RequestException:
        return []
    r.encoding = r.encoding or "utf-8"
    return parse_rss(r.text, source)


# ------------------------------------------------------------- The Pirate Bay
_TPB = "https://apibay.org"
_TPB_KIND = {"201": "movie", "202": "movie", "203": "movie", "204": "movie", "205": "series",
             "206": "movie", "207": "movie", "208": "series", "209": "movie"}


def parse_apibay(json_text):
    """Lee la respuesta de apibay.org (JSON) y devuelve opciones (sin red)."""
    out = []
    try:
        rows = json.loads(json_text) if isinstance(json_text, str) else json_text
    except (ValueError, TypeError):
        return out
    for row in rows or []:
        try:
            name = (row.get("name") or "").strip()
            if not name or name == "No results returned" or row.get("id") == "0":
                continue
            category = str(row.get("category") or "")
            if category and category[0] not in "25":      # 2xx vídeo, 5xx porno
                continue
            season, episode = infer_season_episode(name)
            kind = _TPB_KIND.get(category) or infer_kind(name)
            out.append({
                "source": "tpb", "source_label": "The Pirate Bay",
                "kind": kind, "title": name,
                "page": "https://thepiratebay.org/description.php?id=" + str(row.get("id") or ""),
                "link": magnet(row.get("info_hash") or "", name),
                "size": _bytes_or_size(row.get("size") or ""),
                "quality": infer_quality(name),
                "audio": infer_audio(name),
                "season": season, "episode": episode,
                "seeds": int(row.get("seeders") or 0),
                "peers": int(row.get("leechers") or 0),
                "added": int(row.get("added") or 0),
                "adult": category.startswith("5"),
                "has_details": False,
            })
        except (TypeError, ValueError):
            continue
    return out


def search_tpb(query):
    r = _get(_TPB + "/q.php", key="tpb", params={"q": query, "cat": "0"}, min_interval=0.4)
    if r is None:
        return []
    try:
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError):
        return []
    return parse_apibay(data)
