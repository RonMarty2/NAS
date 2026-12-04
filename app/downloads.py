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
import urllib.parse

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


# Hasta dónde llega el nombre del programa en el título de un lanzamiento.
# «The.Killer.Nanny.Did.She.Do.It.S01E02» no es «The Nanny»: antes entraba, porque
# bastaba una palabra en común. Se corta el título en el capítulo, la temporada,
# el ordinal («8va», «Primera»), el año o la calidad, y se compara el principio.
_MARCA_PREFIX = re.compile(
    r"(\bS\d{1,2}[\s._-]*E\d{1,4}\b|\bS\d{1,2}\b|\b\d{1,2}\s*[x\u00d7]\s*\d{1,3}\b"
    r"|\btemporadas?\b|\bseasons?\b|\bcomplet[ao]s?\b|\bepisodios?\b|\bcapitulos?\b"
    r"|\b(?:primera|segunda|tercera|cuarta|quinta|sexta|septima|octava|novena|decima)\b"
    r"|\b\d{1,2}(?:va|ra|da|ta|ma|era|do|to|mo)\b"
    r"|\b(?:19|20)\d{2}\b"
    r"|\b(?:2160p|1080p|720p|480p|4k|bluray|blu-ray|web-dl|webrip|hdtv|dvdrip|brrip"
    r"|microhd|hdrip|cam|ts|dvd)\b)", re.I)


def _prefix_words(title):
    """Palabras del nombre del programa (lo que va antes del capítulo)."""
    text = title or ""
    m = _MARCA_PREFIX.search(text)
    if m:
        text = text[:m.start()]
    return set(_words(text))


def _same_show(option_title, titles):
    """¿El resultado es de esta serie? Se compara el nombre, no una palabra suelta."""
    # El año no dice nada del nombre: «The Powerpuff Girls (1998).Season 1-6»
    # es la misma serie que «The Powerpuff Girls».
    prefijo = {w for w in _prefix_words(option_title) if not re.fullmatch(r"(?:19|20)\d{2}", w)}
    opcion = set(_words(option_title))
    revisado = False
    for title in titles or []:
        palabras = set(_words(title))
        if not any(len(w) >= 4 for w in palabras):
            continue
        revisado = True
        if prefijo:
            # «The big bang theory – 7×06», «Big Bang 12×24»: todo lo que dice el
            # principio del nombre pertenece a la serie.
            if prefijo <= palabras:
                return True
        elif palabras & opcion:
            return True      # sin capítulo ni calidad: se mira a la ligera
    return not revisado      # sin título de referencia no se descarta nada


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


_FORMAS = ("{n} S{se:02d}E{ep:02d}", "{n} {se}x{ep:02d}", "{n} {se}x{ep}",
           "{n} Temporada {se}", "{n} Season {se}")

# Cada sitio escribe el capítulo a su manera. Sin esto la app preguntaba «Serie 7x06»
# a las cuatro fuentes por igual: EliteTorrent y los sitios hispanos lo entienden,
# pero TPB y Nyaa piden «S07E06». Medido el 04-12-2026: TPB daba 0 para
# «Supernatural 1x04» y 32 para «Supernatural S01E04». Los números son índices de
# _FORMAS, en orden de preferencia para cada sitio.
_DIALECTO = {
    "elitetorrent": (1, 2, 3, 0),
    "tpb": (0, 1, 3),
    "nyaa": (0, 3),
    "sukebei": (0, 1),
    "prowlarr": (0, 1, 3),
}
_DIALECTO_POR_DEFECTO = (0, 1, 3)


def _names_for(titles, source=""):
    """Nombres a probar, el de este sitio primero.

    EliteTorrent es castellano: primero el título de casa. Los sitios en inglés
    (TPB, Nyaa, Prowlarr) buscan por el título original. Probar solo el traducido
    fue la causa de que 4 de 4 series reales dieran 0 opciones el 04-12-2026.
    """
    names = []
    for title in titles or []:
        title = (title or "").strip()
        if title and title.lower() not in [n.lower() for n in names]:
            names.append(title)
    if not names:
        return [""]
    local = names[0]
    original = names[1] if len(names) > 1 else names[0]
    if source in ("elitetorrent",) or local == original:
        return [local, original] if original != local else [local]
    return [original, local]


def _short(name):
    """Nombre recortado, para el último intento («La Teoría del Big Bang» -> «Teoría»)."""
    words = [w for w in re.split(r"[\s:]+", (name or "").strip()) if w]
    while words and _plain(words[0]) in ("la", "el", "los", "las", "the", "a", "uno", "una"):
        words.pop(0)
    return " ".join(words) or (name or "")


def _short_names(name):
    """Segundo intento: «El Chavo del Ocho» -> «El Chavo» y «Chavo del Ocho».

    En los sitios el programa suele estar con el nombre corto; el largo no aparece.
    """
    out = []
    palabras = [w for w in re.split(r"[\s:]+", (name or "").strip()) if w]
    # Primero el nombre corto tal cual («El Chavo»): es como está en los sitios.
    for candidato in (" ".join(palabras[:2]), _short(name), " ".join(palabras[:3])):
        candidato = (candidato or "").strip()
        if candidato and candidato.lower() not in [o.lower() for o in out]:
            out.append(candidato)
    return out or [name or ""]


def build_queries(titles, season=None, episode=None, extra="", loose=False):
    """Todas las formas del nombre para un capítulo (sin mirar la fuente).

    'La Teoría del Big Bang' + 'The Big Bang Theory', T12E24 ->
      ['… S12E24', '… 12x24', '… Temporada 12'] para cada nombre.
    """
    names = ([extra] if extra else []) + list(titles or [])
    expanded = []
    for title in names:
        for variant in _variants(title, loose):
            if variant.lower() not in [v.lower() for v in expanded]:
                expanded.append(variant)
    out = []
    for title in expanded[:4]:
        if season is not None and episode is not None:
            for forma in _FORMAS[:3]:
                out.append(forma.format(n=title, se=int(season), ep=int(episode)))
        else:
            out.append(title)
    # el paquete de la temporada: a veces es la única copia que existe
    if season is not None and expanded:
        out.append(_FORMAS[3].format(n=expanded[0], se=int(season), ep=0))
    unicas = []
    for query in out:
        if query and query.lower() not in [q.lower() for q in unicas]:
            unicas.append(query)
    return unicas


def query_plan(titles, season=None, episode=None, extra="", loose=False, slugs=None):
    """Plan de búsqueda: (fuente, consulta) por clase, no una consulta para todos.

    Presupuesto corto a propósito: 2-5 consultas por fuente, todas en paralelo.
    `loose` es el segundo intento (cuando no hubo nada): nombres cortos.
    """
    from . import sources as _sources
    slugs = list(slugs or _sources.enabled_sources())
    plan = []
    for slug in slugs:
        formas = _DIALECTO.get(slug, _DIALECTO_POR_DEFECTO)
        names = _names_for(titles, slug)
        if extra:
            names = [extra.strip()] + [n for n in names if n.lower() != extra.strip().lower()]
        if season is not None and episode is not None:
            se, ep = int(season), int(episode)
            if loose:
                cortos = _short_names(names[0])[:2]
                for corto in cortos:
                    plan.append((slug, _FORMAS[formas[0]].format(n=corto, se=se, ep=ep)))
                # también el paquete de la temporada con el nombre corto: hay series
                # viejas (El Chavo) que solo están como «Primera Y Segunda Temporada».
                plan.append((slug, _FORMAS[3].format(n=cortos[0], se=se, ep=0)))
                continue
            primera = _FORMAS[formas[0]]
            for name in names[:2]:
                plan.append((slug, primera.format(n=name, se=se, ep=ep)))
            for idx in formas[1:]:
                plan.append((slug, _FORMAS[idx].format(n=names[0], se=se, ep=ep)))
            # El nombre PELADO de la serie: en series viejas lo único que hay es el
            # paquete de temporadas («The Powerpuff Girls (1998) Season 1-6 COMPLETE»),
            # y el sitio no lo devuelve si se pregunta «S05E22».
            plan.append((slug, names[0]))
            if len(names) > 1 and names[1].lower() != names[0].lower():
                plan.append((slug, names[1]))
        else:
            # película o búsqueda libre: el nombre; si hay 2 nombres, los dos
            for name in names[:(1 if loose else 2)]:
                plan.append((slug, name))
    return plan


_ORDINALES = {"primera": 1, "segunda": 2, "tercera": 3, "cuarta": 4, "quinta": 5,
              "sexta": 6, "septima": 7, "octava": 8, "novena": 9, "decima": 10,
              "onceava": 11, "doceava": 12}


def _pack_seasons(title):
    """Temporadas que trae un paquete, en orden («Temporada 3», «S03», «8va»…).

    Un paquete sí sirve para llenar huecos, pero hay que saber de qué temporada
    es: «The Big Bang Theory 3 Temporada» no es una opción para el 7x06 (antes
    entraba, porque cualquier nombre sin número se daba por bueno). Y hay
    paquetes de varias: «El Chavo Primera Y Segunda Temporada» trae las dos.
    """
    text = _plain(title)
    encontradas = set()

    def suma(grupo):
        for n in re.findall(r"\d{1,2}", grupo or ""):
            valor = int(n)
            if 0 < valor <= 30:
                encontradas.add(valor)

    # «temporadas 2 y 3», «temporadas 1 a 4»
    for m in re.finditer(r"\btemporadas?\s*(?:completas?\s*)?"
                          r"(\d{1,2}(?:\s*(?:y|e|,|/|a|al|-|\u2013)\s*\d{1,2})*)", text):
        grupo = m.group(1)
        if re.search(r"(?:\ba\b|al|-|\u2013)", grupo):
            numeros = [int(n) for n in re.findall(r"\d{1,2}", grupo)]
            if len(numeros) == 2 and 0 < numeros[0] <= numeros[1] <= 30:
                encontradas.update(range(numeros[0], numeros[1] + 1))
            else:
                suma(grupo)
        else:
            suma(grupo)
    # «3 temporada», «8va temporada», «1 y 2 temporada»
    for m in re.finditer(r"\b(\d{1,2}(?:\s*(?:y|e|,)\s*\d{1,2})*)\s*"
                          r"(?:va|ra|da|ta|ma|era|do|to|mo|o|a)?\s*temporadas?\b", text):
        suma(m.group(1))
    # «season 3», «S03 COMPLETE»
    for m in re.finditer(r"\bseasons?\s*(\d{1,2})\b", text):
        suma(m.group(1))
    for m in re.finditer(r"\b(\d{1,2})\s*seasons?\b", text):
        suma(m.group(1))
    for m in re.finditer(r"\bs(\d{1,2})\b(?![\s._-]*e\d)", text):
        suma(m.group(1))
    # ordinales: «Primera Y Segunda Temporada» trae las dos, no solo la última
    if re.search(r"\btemporadas?\b|\bseasons?\b", text):
        for m in re.finditer(r"\b(" + "|".join(_ORDINALES) + r")\b", text):
            encontradas.add(_ORDINALES[m.group(1)])
    # Rangos con guión: «Season 1-6», «S01-S06», «Temporadas 1-3».
    for m in re.finditer(r"\b(?:seasons?|temporadas?|s)?\s*(\d{1,2})\s*[-\u2013]\s*"
                          r"(?:s|season|temporada)?\s*(\d{1,2})\b", text):
        desde, hasta = int(m.group(1)), int(m.group(2))
        if 0 < desde < hasta <= 30:
            encontradas.update(range(desde, hasta + 1))
    return sorted(encontradas)


def _pack_of(title):
    """Temporada de un paquete cuando trae UNA (si trae varias, None)."""
    temporadas = _pack_seasons(title)
    return temporadas[0] if len(temporadas) == 1 else None


def is_pack(title):
    """¿Es toda una temporada (o la serie entera) en un solo archivo?"""
    text = title or ""
    # «Temporada» a secas también es paquete: «El Chavo Primera Y Segunda Temporada
    # DVD» no trae número y aun así es toda la serie en un archivo.
    if re.search(r"\b(completas?|completos?|batch|pack|temporadas?|seasons?)\b", text, re.I):
        return True
    return _pack_of(text) is not None


def _junk_words():
    raw = config.get("descarga_basura") or "sample,trailer,muestra,teaser"
    return [w.strip() for w in _plain(raw).split(",") if w.strip()]


def _number_setting(key):
    """Ajuste numérico tolerante (coma o punto, vacío = 0)."""
    raw = str(config.get(key) or "").replace(",", ".").strip()
    try:
        return float(raw) if raw else 0.0
    except ValueError:
        return 0.0


def junk_search(title):
    """Basura suelta (un sample, un trailer): no es el capítulo."""
    low = _plain(title)
    return any(word in low for word in _junk_words())


def too_big(size, covers=1):
    """¿Pasa el tope de peso? El tope es POR CAPÍTULO: un paquete es más grande."""
    max_gb = _number_setting("descarga_max_gb")
    if not max_gb or not size:
        return False
    try:
        return (int(size) / 1024 ** 3) / max(1, int(covers or 1)) > max_gb
    except (TypeError, ValueError):
        return False          # un tamaño ilegible no puede tumbar la búsqueda


def few_seeds(seeds):
    """¿Tiene menos semillas de las pedidas? (sin dato = se deja pasar)"""
    minimo = int(_number_setting("descarga_min_semillas"))
    if not minimo or seeds is None:
        return False
    try:
        return int(seeds) < minimo
    except (TypeError, ValueError):
        return False          # «—» o «n/a» del sitio no es cero semillas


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


def order(options, audio_pref=None, adult=False, batch=False):
    """Latino primero; luego la calidad pedida; luego lo más liviano.

    En porno/hentai se invierte el idioma: subtitulado primero y cualquier otro
    idioma vale igual (no se filtra nada, solo cambia el orden).

    `batch` = se están bajando varios capítulos de una vez («Bajar los N que
    faltan»): solo ahí un paquete puede adelantar a la copia del capítulo. Con un
    capítulo pedido a mano manda la copia de ESE capítulo; si no hay, el paquete.
    """
    want_quality = (config.get("descarga_calidad") or "").upper()
    ranks = ADULT_AUDIO_RANK if adult else AUDIO_RANK

    def key(option):
        audio = option.get("audio") or ""
        quality = (option.get("quality") or "").upper()
        cubre = int(option.get("covers") or 0)
        if option.get("pack") and cubre >= 3 and not option.get("multi") and batch:
            pack_rank = 0          # paquete de la temporada que llena varios huecos
        elif not option.get("pack"):
            # 1 = la copia de ese capítulo; 2 = una copia sin número en el nombre
            pack_rank = 2 if option.get("sin_numero") else 1
        elif option.get("multi"):
            pack_rank = 3          # trae temporadas de más: solo si no hay otra cosa
        else:
            pack_rank = 2          # paquete de su temporada que llena uno o dos
        return (
            ranks.get(audio, 3),
            AUDIO_RANK.get(audio_pref, -1) if audio_pref else 0,
            pack_rank,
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
    """¿Esta opción sirve para ESTE capítulo (o para llenar su temporada)?"""
    if option.get("pack"):
        temporadas = option.get("seasons") or []
        if temporadas:
            return int(season) in temporadas
        return option.get("season") in (None, int(season))
    if option.get("season") is None or option.get("episode") is None:
        return True  # nombre sin numerar: puede ser el capítulo
    return int(option["season"]) == int(season) and int(option["episode"]) == int(episode)


def _prepare(option, season, episode, huecos=()):
    """Lee el nombre del resultado: ¿paquete? ¿de qué temporada? ¿cuántos huecos cubre?"""
    title = option.get("title") or ""
    # Sin capítulo en el nombre y pesado: es un paquete (serie completa o varias
    # temporadas) aunque no diga «temporada». Ejemplo real: «The.Powerpuff.Girls.1998.
    # 1080p.HMAX.WEB-DL.DUAL…» — 6 semillas y la serie entera.
    if not is_pack(title) and (option.get("season") is None) and \
            (option.get("size") or 0) > 4 * 1024 ** 3:
        option["pack"] = True
        option["size_pack"] = True
    if not option.get("pack") and not is_pack(title) and (
            option.get("season") is None or option.get("episode") is None):
        # Sin capítulo en el nombre y sin peso de paquete: no se sabe qué capítulo
        # es. Vale como último recurso, pero no puede ganarle a la copia de ESTE
        # capítulo (con «The.Powerpuff.Girls.2016.1080p.WEB-DL» se mandó la serie
        # equivocada para cualquier hueco).
        option["sin_numero"] = True
    if is_pack(title):
        option["pack"] = True
        temporadas = _pack_seasons(title)
        if temporadas:
            option["seasons"] = temporadas
        if option.get("season") is None and len(temporadas) == 1:
            option["season"] = temporadas[0]
    if option.get("pack"):
        huecos = list(huecos or ())
        temporadas = option.get("seasons") or ([option["season"]] if option.get("season") else [])
        # «multi»: el paquete trae temporadas que no hacen falta. «Season 1-6»
        # sirve para un hueco de la T5, pero se paga con cinco temporadas de más
        # (y en otro idioma): por eso va detrás de la copia suelta del capítulo.
        option["multi"] = len(temporadas) != 1
        if temporadas:
            option["covers"] = sum(1 for s, _e in huecos if s in temporadas)
        else:
            option["covers"] = len(huecos)          # la serie entera
    return option


def _select(crudas, titles, season, episode, huecos=()):
    """Deja lo que de verdad sirve: este capítulo o un paquete de su temporada."""
    out, seen = [], set()
    for option in crudas:
        if option.get("kind") not in ("series", "any"):
            continue
        page = option.get("page") or option.get("link")
        if not page or page in seen:
            continue
        title = option.get("title") or ""
        if junk_search(title) or not _same_show(title, titles):
            continue
        seen.add(page)
        _prepare(option, season, episode, huecos)
        if not _episode_matches(option, season, episode):
            continue
        if option.get("pack") and not option.get("covers"):
            continue        # paquete de una temporada que ya está completa: no llena nada
        if too_big(option.get("size"), option.get("covers") or 1):
            continue
        if few_seeds(option.get("seeds")):
            continue
        out.append(option)
    return out


def por_fuente_message(por_fuente):
    """Quién tiene algo y quién no, en vez de un «no encontré» mudo."""
    if not por_fuente:
        return "No hay ninguna fuente encendida (Ajustes → Descargas)."
    con = [f"{k} {n}" for k, n in por_fuente.items() if n]
    sin = [k for k, n in por_fuente.items() if not n]
    if not con:
        return "Ninguna lo tiene: " + ", ".join(sorted(sin)) + "."
    texto = "Encontraron algo (" + ", ".join(sorted(con)) + ") pero ninguna copia es ese capítulo."
    if sin:
        texto += " No tienen nada: " + ", ".join(sorted(sin)) + "."
    return texto


_TITLE_REFRESH = {}       # tmdb_id -> último intento de traer el título original


def series_titles(tmdb_id):
    """Nombres de la serie (el de casa y el original).

    La caché de TMDB de series viejas se guardó sin `original_title`, así que el
    buscador solo probaba el nombre traducido y las fuentes en inglés devolvían
    nada. Aquí, si falta, se pide la ficha una vez cada 6 h y se reintenta.
    """
    titles = [t for t in (catalog.series_titles(tmdb_id) or []) if (t or "").strip()]
    if len(titles) >= 2 or not tmdb_id:
        return titles
    ahora = time.time()
    if ahora - _TITLE_REFRESH.get(tmdb_id, 0) > 6 * 3600:
        _TITLE_REFRESH[tmdb_id] = ahora
        try:
            if catalog.tmdb.configured() and catalog.fetch_series_detail(tmdb_id):
                titles = [t for t in (catalog.series_titles(tmdb_id) or []) if (t or "").strip()]
        except Exception:  # noqa: BLE001 - sin red se sigue con lo que haya
            pass
    return titles


def search_episode(tmdb_id, season, episode, extra="", batch=False):
    """Opciones para un capítulo concreto: consultas por fuente, filtros y orden."""
    titles = series_titles(tmdb_id) or [""]
    if extra and extra.strip():
        titles = [extra.strip()] + [t for t in titles if t.lower() != extra.strip().lower()]
    huecos = [(e["season"], e["episode"]) for e in missing_episodes(tmdb_id)]
    plan = query_plan(titles, season, episode)
    crudas, por_fuente = sources.search_plan(plan)
    options = _select(crudas, titles, season, episode, huecos)
    if not options:
        # Segundo intento con el nombre corto. Antes esto no existía y la
        # pantalla decía «no encontré» aunque el sitio sí tuviera la serie.
        plan2 = query_plan(titles, season, episode, loose=True)
        crudas2, extra_stats = sources.search_plan(plan2)
        for label, n in extra_stats.items():
            por_fuente[label] = por_fuente.get(label, 0) + n
        options = _select(crudas2, titles, season, episode, huecos)
        plan = plan + plan2
    adult = is_adult(*titles) or any(o.get("adult") for o in options)
    options = order(dedupe(options), adult=adult, batch=batch)
    # El «quién tiene qué» se cuenta como dato; solo es mensaje cuando no hay nada
    # (si hay 31 opciones, decir «ninguna copia es ese capítulo» sobra y confunde).
    return {"titles": titles, "queries": [q for _s, q in plan], "options": options,
            "adulto": adult, "audio_hint": audio_hint(adult),
            "por_fuente": por_fuente,
            "mensaje": "" if options else por_fuente_message(por_fuente)}


def search_pack(tmdb_id, season=None):
    """El paquete de una temporada (o de la serie entera).

    El panel solo sabía de huecos: con una serie completa («Las chicas
    superpoderosas», 135 de 135) no había forma de pedir «todas las temporadas».
    Esto busca el paquete aunque no falte nada; `season=None` pide el de la serie.
    """
    titles = series_titles(tmdb_id) or [""]
    season = int(season) if season else None
    plan = query_plan(titles, season or 1, 1)
    crudas, por_fuente = sources.search_plan(plan)
    out, vistos = [], set()
    for option in crudas:
        if option.get("kind") not in ("series", "any"):
            continue
        page = option.get("page") or option.get("link")
        if not page or page in vistos:
            continue
        title = option.get("title") or ""
        if junk_search(title) or not _same_show(title, titles):
            continue
        # Sin huecos de referencia: aquí no se pide «cubre N», se pide el paquete.
        _prepare(option, season or 1, 1, ())
        if not option.get("pack"):
            continue
        if season and season not in (option.get("seasons") or []):
            continue      # un paquete de la T3 no es la T5
        if few_seeds(option.get("seeds")) or too_big(option.get("size")):
            continue
        vistos.add(page)
        out.append(option)
    out = dedupe(out)
    # Primero el paquete de ESA temporada; el de más temporadas, después por semillas.
    out.sort(key=lambda o: (1 if o.get("multi") else 0, -(int(o.get("seeds") or 0))))
    return {"titles": titles, "queries": [q for _s, q in plan], "options": out,
            "por_fuente": por_fuente,
            "mensaje": "" if out else por_fuente_message(por_fuente)}


def search_movie(title, year=None, extra="", kinds=("movie",)):
    """Opciones para una película (título y, si se sabe, año)."""
    titles = [title] if title else []
    plan = query_plan(titles, extra=extra, loose=len(kinds) > 1)
    if year and title:
        plan = [(slug, f"{title} {int(year)}") for slug in sources.enabled_sources()] + plan
    crudas, por_fuente = sources.search_plan(plan)
    seen, options = set(), []
    for option in crudas:
        if option.get("kind") not in kinds or not option.get("page"):
            continue
        page = option["page"]
        if page in seen or not _same_show(option.get("title"), titles):
            continue
        if junk_search(option.get("title")) or too_big(option.get("size")):
            continue
        if few_seeds(option.get("seeds")):
            continue
        seen.add(page)
        # cuantas más palabras del título traiga, más arriba va
        option["score"] = len(set(_words(option.get("title"))) & set(_words(title)))
        options.append(option)
    adult = is_adult(title, extra) or any(o.get("adult") for o in options)
    options = order(dedupe(options), adult=adult)
    options.sort(key=lambda o: -int(o.get("score") or 0))
    return {"titles": titles, "queries": [q for _s, q in plan], "options": options,
            "adulto": adult, "audio_hint": audio_hint(adult), "por_fuente": por_fuente,
            "mensaje": "" if options else por_fuente_message(por_fuente)}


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


# ---------------------------------------------------------------- limpieza

def limpiar():
    """Limpia de una vez las marcas que dejó la app vieja y no deben contar.

    Existe porque corregir el código no basta: la base sigue con «no encontrado»
    de una búsqueda que se hacía mal y con «enviado» de envíos que nunca
    llegaron (el motor era JDownloader y no había carpeta). Esos fantasmas
    bloqueaban capítulos aunque se volvieran a mandar.
    """
    hecho = {"viejas": 0, "perdidas": 0, "mensaje": ""}
    try:
        hecho.update(db.limpiar_marcas_viejas())
    except Exception as exc:  # noqa: BLE001 - se informa, no se esconde
        hecho["mensaje"] = f"No pude limpiar las marcas viejas: {exc}"
    hashes = _en_qbittorrent()
    if hashes is not None:
        try:
            hecho["perdidas"] = db.marcar_perdidas(hashes)
        except Exception as exc:  # noqa: BLE001
            hecho["mensaje"] += f" No pude revisar los envíos: {exc}"
    partes = []
    if hecho.get("viejas"):
        partes.append(f"{hecho['viejas']} «no encontrado» de la versión vieja")
    if hecho.get("perdidas"):
        partes.append(f"{hecho['perdidas']} envío(s) que qBittorrent no tenía")
    hecho["limpiado"] = bool(partes)
    hecho["mensaje"] = (", ".join(partes) + " marcados como viejos/perdidos.") if partes \
        else (hecho["mensaje"] or "No había nada viejo que limpiar.")
    return hecho


# ---------------------------------------------------------------- rescate
_HASH_RE = re.compile(r"btih:([0-9a-fA-F]{40})", re.I)


def _hash_of(link):
    """El infoHash de un imán (para saber qué opción es cuál)."""
    m = _HASH_RE.search(link or "")
    return m.group(1).lower() if m else ""


def _probadas(tmdb_id, season, episode):
    """Qué opciones ya se mandaron para este capítulo (para no repetir la misma)."""
    vistas = set()
    try:
        for row in db.list_downloads(400):
            if (row["tmdb_id"], row["season"], row["episode"]) != (tmdb_id, season, episode):
                continue
            h = _hash_of(row["link"])
            if h:
                vistas.add(h)
    except Exception:  # noqa: BLE001 - sin base no se puede deduplicar, pero se sigue
        pass
    return vistas


def rescatar(minutos=12, maximo=3):
    """Cambia un torrent muerto por otra copia con semillas.

    El problema real no era el botón: era que el sitio da copias sin nadie
    compartiendo (0.0 % para siempre). Ahora, si un capítulo mandado por la app
    lleva `minutos` sin un solo byte y sin semillas, se busca otra opción con
    semillas > 0 y se manda; la muerta se anota «reemplazado». Se prueba cada
    opción una sola vez (no entra en bucle).
    """
    from . import dota
    if not dota.heavy_ok():
        return {"ok": True, "cambiados": [], "mensaje": "Dota 2 abierto: no se toca nada."}
    data = qb_list()
    if not data.get("ok"):
        return {"ok": False, "cambiados": [], "mensaje": data.get("mensaje") or ""}
    muertos = []
    for t in data.get("items") or []:
        if t.get("progress", 0) >= 99 or (t.get("seeds") or 0) > 0:
            continue
        if t.get("state") not in ("stalledDL", "metaDL", "queuedDL"):
            continue
        # `added` viene en segundos (epoch); si no hay dato, se usa nada.
        try:
            edad = (time.time() - int(t.get("added_ts") or 0)) / 60
        except (TypeError, ValueError):
            edad = minutos
        if t.get("added_ts") and edad < minutos:
            continue
        # si el enjambre dice que hay copias (aunque no esté conectado aún), se espera
        if (item_swarm := t.get("swarm") or 0) and item_swarm > 0:
            continue
        muertos.append(t)
    cambiados = []
    for item in muertos[:maximo]:
        h = (item.get("hash") or "").lower()
        fila = None
        for row in db.list_downloads(400):
            if _hash_of(row["link"]) == h and row["tmdb_id"]:
                fila = row
                break
        if not fila or not fila["season"]:
            continue
        if fila["status"] == "reemplazado":
            continue
        probadas = _probadas(fila["tmdb_id"], fila["season"], fila["episode"])
        found = search_episode(fila["tmdb_id"], fila["season"], fila["episode"])
        candidatas = [o for o in found.get("options") or []
                      if _hash_of(o.get("link")) not in probadas]
        # Primero una copia con semillas conocidas. Si el sitio no las publica
        # (EliteTorrent no las da), antes se descartaban TODAS y el torrent muerto
        # no se cambiaba nunca: «Aída 10x35» llevaba días en 0 % con otra copia a
        # mano. `seeds` vacío no es «cero semillas»: es «no se sabe».
        nueva = next((o for o in candidatas if (o.get("seeds") or 0) > 0), None)
        if not nueva:
            nueva = next((o for o in candidatas if o.get("seeds") in (None, "")), None)
        if not nueva:
            continue
        result = send(nueva, kind="series", tmdb_id=fila["tmdb_id"],
                      season=fila["season"], episode=fila["episode"])
        if not result.get("ok"):
            continue
        try:
            db.set_download_status(fila["id"], "reemplazado",
                                   f"Sin semillas; se cambió por {nueva.get('source_label')}")
        except Exception:  # noqa: BLE001
            pass
        cambiados.append({"episodio": f"T{fila['season']}E{fila['episode']}",
                          "de": item.get("name"), "a": nueva.get("title"),
                          "semillas": nueva.get("seeds")})
    mensaje = ""
    if cambiados:
        mensaje = "; ".join(f"{c['episodio']} → {c['semillas']} semillas" for c in cambiados)
    return {"ok": True, "cambiados": cambiados, "mensaje": mensaje}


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


# ---------------------------------------------------------------- lote (Fase B)
def _reintento_dias():
    try:
        return max(0, int(_number_setting("descarga_reintento_dias")))
    except (TypeError, ValueError):
        return 7


def _en_qbittorrent():
    """Qué hashes tiene de verdad qBittorrent (la app anotó «enviado» antes
    y algunos nunca llegaron: el motor era JDownloader y no había carpeta).

    Sin esto, un envío fantasma bloquea el capítulo para siempre: el lote dice
    «ya iba» y no manda nada, y en Descargas no aparece nada.
    """
    data = qb_list()
    if not data.get("ok"):
        return None
    return {(t.get("hash") or "").lower() for t in data.get("items") or []}


def lote(tmdb_id, season=None, episodes=None, max_at_once=None, force=False):
    """Baja los capítulos que faltan, de a varios, sin repetir lo que ya va.

    - No vuelve a mandar un capítulo que ya está enviado o bajando.
    - No repite un «no lo encontré» hasta que pasen los días de reintento.
    - Si lo que hay es un paquete de la temporada, lo manda UNA vez y da por
      cubiertos los capítulos de esa temporada (no manda el paquete 6 veces).
    Devuelve el resumen para decirlo en pantalla, capítulo por capítulo.
    """
    season = int(season) if season not in (None, "", "0", 0) else None
    wanted = [(season, int(e)) for e in (episodes or [])] if season and episodes else None
    if not wanted:
        wanted = [(e["season"], e["episode"]) for e in missing_episodes(tmdb_id)]
        if season:
            wanted = [(s, e) for s, e in wanted if s == season]
    if not wanted:
        return {"ok": False, "mensaje": "No queda nada por bajar en esa temporada.",
                "enviados": [], "sin_opciones": [], "ya": []}
    dias = _reintento_dias()
    a_buscar, ya, cubiertos, perdidos = [], [], {}, 0
    en_qb = _en_qbittorrent()
    for s, e in wanted:
        if (s, e) in cubiertos:
            continue
        row = db.download_in_flight(tmdb_id, s, e)
        if row and not force:
            h = _hash_of(row["link"])
            if en_qb is None or not h or h in en_qb:
                ya.append({"season": s, "episode": e, "title": row["title"]})
                continue
            # anotado «enviado» pero qBittorrent no lo tiene: envío fantasma
            try:
                db.set_download_status(row["id"], "perdido",
                                       "Se anotó enviado pero qBittorrent no lo tiene.")
                perdidos += 1
            except Exception:  # noqa: BLE001
                pass
        if not force and dias and db.download_not_found(tmdb_id, s, e, dias):
            ya.append({"season": s, "episode": e, "title": "no encontrado hace poco"})
            continue
        a_buscar.append((s, e))
    enviados, sin_opciones = [], []
    if a_buscar:
        from concurrent.futures import ThreadPoolExecutor

        def buscar(par):
            # Lote: el paquete de la temporada sí puede adelantar a la copia suelta.
            return par, search_episode(tmdb_id, par[0], par[1], batch=len(a_buscar) > 1)

        # Un hilo por capítulo, y cada búsqueda abre su propio pool de fuentes: con
        # 63 huecos (El Chavo) eran cientos de peticiones a la vez a cuatro sitios.
        with ThreadPoolExecutor(max_workers=min(4, len(a_buscar))) as pool:
            resultados = list(pool.map(buscar, a_buscar))
        for (s, e), found in resultados:
            if (s, e) in cubiertos:
                continue      # ya lo trae el paquete que se mandó un momento antes
            opciones = found.get("options") or []
            # Dos capítulos distintos pueden acabar con la MISMA copia (un paquete
            # sin temporada en el nombre). Mandarla dos veces es mandar una y
            # creer que van dos: qBittorrent la une y la app cuenta 12 envíos.
            usadas = {_hash_of(o.get("link")) for o in enviados if o.get("hash")}
            if opciones and _hash_of(opciones[0].get("link")) in usadas:
                cubiertos[(s, e)] = True
                ya.append({"season": s, "episode": e, "title": "lo trae la misma copia"})
                continue
            if not opciones:
                sin_opciones.append({"season": s, "episode": e, "mensaje": found.get("mensaje")})
                try:
                    db.add_download(kind="series", tmdb_id=tmdb_id, season=s, episode=e,
                                    status="sin_opciones", message=found.get("mensaje"),
                                    plan=db.PLAN_VERSION)
                except Exception:  # noqa: BLE001 - el resumen ya lo dice
                    pass
                continue
            opcion = opciones[0]
            result = send(opcion, kind="series", tmdb_id=tmdb_id, season=s, episode=e)
            item = {"season": s, "episode": e, "title": opcion.get("title"),
                    "hash": _hash_of(opcion.get("link")),
                    "quality": opcion.get("quality"), "audio": opcion.get("audio"),
                    "paquete": bool(opcion.get("pack")), "cubre": opcion.get("covers") or 0,
                    "ok": bool(result.get("ok")), "mensaje": result.get("mensaje")}
            enviados.append(item)
            if result.get("ok") and opcion.get("pack"):
                # Un paquete cubre todas las temporadas que trae en el nombre (no
                # solo la que se preguntó): «Season 1-6» también llena la T4.
                trae = opcion.get("seasons") or (
                    [opcion["season"]] if opcion.get("season") else [])
                for os_, oe in wanted:
                    if os_ in trae:
                        cubiertos[(os_, oe)] = True
    buenos = [x for x in enviados if x["ok"]]
    if buenos:
        partes = [f"{len(buenos)} capítulo(s) a descargar"]
        if ya:
            partes.append(f"{len(ya)} ya iban")
        if sin_opciones:
            partes.append(f"{len(sin_opciones)} sin ninguna copia en las fuentes")
        mensaje = ", ".join(partes) + "."
    elif ya:
        # Nada que mandar, pero no es un error: se dice por qué y se ofrece
        # buscar igual (los «no encontrado» viejos fueron con la app anterior,
        # que preguntaba mal y daba 0 opciones).
        mensaje = (f"{len(ya)} ya iban o se buscaron hace poco. "
                   "Si quieres volver a buscarlos ahora, pulsa «Buscar igual».")
    else:
        mensaje = (sin_opciones[0].get("mensaje") if sin_opciones
                   else "No había nada que mandar.")
    return {"ok": bool(buenos), "mensaje": mensaje, "enviados": enviados,
            "sin_opciones": sin_opciones, "ya": ya, "perdidos": perdidos}


# ---------------------------------------------------------------- enlace a mano
_DIRECTO = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".zip", ".rar",
            ".7z", ".srt", ".ass", ".ssa", ".mp3", ".flac")


def send_link(link, name=""):
    """Pegar un enlace a mano: imán, .torrent o un archivo directo (http/https).

    Es la salida cuando el archivo no está en ningún buscador: se pega el enlace
    y la app lo baja como todo lo demás (aparece en Descargas y en la bandeja).
    """
    link = (link or "").strip()
    if not link:
        return {"ok": False, "mensaje": "Pega un enlace (imán, .torrent o http)."}
    bajo = link.lower().split("?")[0]
    nombre = (name or "").strip() or urllib.parse.unquote(link.rsplit("/", 1)[-1])[:90]
    if link.startswith("magnet:"):
        result = (send_qbittorrent(with_trackers(link), nombre) if motor() == "qbittorrent"
                  else send_crawljob(link, nombre))
    elif bajo.endswith(".torrent") or bajo.endswith("/download") or "s.php" in link:
        result = (send_qbittorrent(link, nombre) if motor() == "qbittorrent"
                  else send_crawljob(link, nombre))
    elif link.startswith(("http://", "https://")):
        # Un archivo directo (.mkv, .zip…) va al motor de turno; una PÁGINA de
        # video (Pluto, Tubi, RTVE, un sitio con cuenta…) va a yt-dlp, que la
        # entiende y baja video + audio. Así «pegar enlace» sirve para cualquier
        # cosa, no solo para lo que acaba en .mp4.
        es_archivo = bool(re.search(
            r"\.(?:mkv|mp4|avi|m4v|mov|wmv|ts|zip|rar|7z|srt|ass|ssa|mp3|flac)$", bajo))
        if es_archivo:
            if motor() == "qbittorrent":
                result = send_qbittorrent(link, nombre)
            else:
                from . import ddl
                result = ddl.add(link, nombre)
        else:
            from . import video_dl
            result = video_dl.add(link, nombre)
            if not result.get("ok") and motor() == "qbittorrent":
                result = send_qbittorrent(link, nombre)
    elif link.lower().startswith("xt=urn:btih:"):
        result = send_link("magnet:?" + link, nombre)
    else:
        return {"ok": False, "mensaje": "Ese enlace no es imán, .torrent ni http."}
    try:
        db.add_download(kind="link", title=nombre, link=link,
                        page=None, status="enviado" if result.get("ok") else "error",
                        message=result.get("mensaje"))
    except Exception:  # noqa: BLE001 - si falla el registro, el envío ya se hizo
        pass
    return result


# ---------------------------------------------------------------- enviar

def motor():
    """Quién descarga, ya resuelto (no solo lo que dice el ajuste).

    El ajuste puede decir «JDownloader» y no haber JDownloader (en el NAS pasó:
    `/descargas/detectar` devolvía `[]`), y entonces el botón Bajar fallaba con
    «no encontré la carpeta». Si está configurado qBittorrent, se usa qBittorrent:
    elegir un camino que funcione, no el que dice el ajuste.
    """
    pedido = (config.get("descarga_motor") or "carpeta").strip().lower()
    if pedido == "qbittorrent":
        return "qbittorrent"
    if (config.get("qb_url") or "").strip() and not (crawljob_dir() or "").strip():
        return "qbittorrent"
    return pedido


_FOLDERWATCH_CACHE = {}      # roots -> (cuando, resultado)
_FOLDERWATCH_TTL = 600       # 10 min: la carpeta de JDownloader no se muda


def find_folderwatch(roots=None, max_depth=4):
    """Busca la carpeta `folderwatch` de JDownloader bajo las carpetas de Docker.

    Solo mira donde suele estar (docker/@docker/homes): recorrer /volume1 entero
    con la biblioteca adentro sería lentísimo. Aun así tarda decenas de segundos,
    y Ajustes la pide al pintar: se recuerda 10 minutos.
    """
    roots = roots or ["/volume1"]
    clave = (tuple(roots), max_depth)
    guardado = _FOLDERWATCH_CACHE.get(clave)
    if guardado and (time.monotonic() - guardado[0]) < _FOLDERWATCH_TTL:
        return list(guardado[1])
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
    _FOLDERWATCH_CACHE[clave] = (time.monotonic(), list(found[:10]))
    return found[:10]


def test_sender():
    """Prueba el motor configurado sin descargar nada."""
    # Se prueba el motor que de verdad se va a usar: el ajuste puede decir
    # «carpeta» y no haber JDownloader, y entonces `motor()` manda qBittorrent.
    # Antes se probaba el ajuste y la pantalla decía que todo bien de un motor
    # que no era el que descarga.
    quien = motor()
    if quien == "qbittorrent":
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
    # El nombre lleva milisegundos: dos envíos del mismo título en el mismo
    # segundo se pisaban y uno se perdía (el .crawljob se sobrescribía).
    filename = os.path.join(target, f"{_slug(name)}-{int(time.time() * 1000)}.crawljob")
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


# Trackers públicos abiertos. Los sitios viejos ponen en sus imanes la lista de 2009
# (publicbt, exodus.h33t, pow7, bittorrent.am…), que hoy está toda muerta: sin un tracker
# vivo, el imán solo encuentra gente por DHT y el «0 semillas» se queda para siempre.
# Se probó desde el NAS el 03-12-2026: exodus.desync respondió; el resto es la lista
# abierta de siempre y se puede ampliar aquí sin tocar nada más.
QB_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
)


def with_trackers(link, trackers=None):
    """Pone los trackers vivos en un imán. A un .torrent no: su lista va adentro."""
    link = (link or "").strip()
    if not link.startswith("magnet:?"):
        return link
    extra = [t for t in (trackers or QB_TRACKERS)
             if "tr=" + urllib.parse.quote(t, safe="") not in link]
    return link + "".join("&tr=" + urllib.parse.quote(t, safe="") for t in extra)


def _qb_prefs(session):
    """Dos ajustes que la app necesita de qBittorrent.

    - `max_ratio=0`: no sembrar al terminar (la app mueve el archivo a la biblioteca).
    - `queueing_enabled=false`: sin tope de descargas a la vez. Con el tope (venía en 3),
      un torrent sin semillas ocupa su turno para siempre y todo lo demás se queda «en
      cola» aunque no haya nada bajando: eso fue lo que dejó la pantalla en 0 B/s.
    """
    try:
        session.post(session.headers["Referer"] + "/api/v2/app/setPreferences", timeout=10,
                     data={"json": json.dumps({"max_ratio_enabled": True, "max_ratio": 0.0,
                                                "max_ratio_act": 0,
                                                "queueing_enabled": False})})
    except requests.RequestException:
        pass


def save_path_ok(path):
    """La carpeta donde qBittorrent va a guardar: tiene que ser una ruta del NAS.

    Caso real (04-12-2026): la app de prueba en el PC mandó «C:/Users/…» y el
    torrent se descargó en `/downloads/C:/Users/…` (dentro del contenedor), fuera
    de la carpeta que la app vigila. El archivo bajó y no aparecía: el botón decía
    «descargado» y en la cola no había nada. Una ruta relativa o de Windows se
    descarta y se usa la de qBittorrent, que sí ve la carpeta.
    """
    path = (path or "").strip()
    if not path.startswith("/"):
        return False
    if re.search(r"/[A-Za-z]:/", path) or "\\\\" in path:
        return False       # /downloads/C:/… también es una ruta de Windows
    return True


def send_qbittorrent(link, name=None, category="nas-organizer"):
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    _qb_prefs(session)
    datos = {
        "urls": with_trackers(link),
        "category": category,
        "autoTMM": "false",
    }
    destino = config.get("downloads_dir") or ""
    if save_path_ok(destino):
        datos["savepath"] = destino.strip()
    try:
        r = session.post(session.headers["Referer"] + "/api/v2/torrents/add", timeout=20,
                         data=datos)
        r.raise_for_status()
    except requests.HTTPError as exc:
        # 409 = ese torrent ya está en qBittorrent. No es un fallo: es «ya lo
        # tenías». Antes se veía «qBittorrent no aceptó la descarga: 409» al
        # pulsar Bajar en algo que ya estaba bajando o bajado.
        codigo = getattr(getattr(exc, "response", None), "status_code", 0)
        if codigo == 409:
            return {"ok": True, "mensaje": "Ya estaba en qBittorrent: no se mandó otra vez."}
        return {"ok": False, "mensaje": f"qBittorrent no aceptó la descarga: {exc}"}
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
    # 5.x llama stop/start a pausar/reanudar: los estados cambiaron de nombre.
    "stoppedDL": "en pausa", "stoppedUP": "terminado (sembrando)",
    "stalledDL": "sin semillas, esperando", "stalledUP": "sembrando",
    "uploading": "sembrando", "error": "error", "unknown": "sin dato",
}


def qb_tracker_state(session, info_hash):
    """Cuántos trackers de ESTE torrent responden.

    Distingue dos cosas que se arreglan distinto: «nadie tiene el archivo» (enjambre
    vacío) y «la lista de trackers del sitio está muerta» (nadie le dice a qBittorrent
    dónde buscar). Sin esto las dos se ven igual: 0.0 % y 0 semillas.
    """
    base = session.headers["Referer"]
    try:
        lista = session.get(base + "/api/v2/torrents/trackers", timeout=10,
                            params={"hash": info_hash}).json()
    except (requests.RequestException, ValueError):
        return None
    reales = [t for t in lista if not str(t.get("url") or "").startswith("**")]
    return {
        "total": len(reales),
        "ok": sum(1 for t in reales if t.get("status") in (2, 3)),
        "bad": sum(1 for t in reales if t.get("status") == 4),
    }


def qb_files(info_hash):
    """Los archivos de un torrent (nombres relativos a su raíz), según qBittorrent.

    Sirve para cuando la carpeta que creó qBittorrent no se puede LISTAR desde la
    app (permisos): el recorrido no la ve, pero los nombres sí se pueden pedir.
    """
    session, _error = _qb_session()
    if not session or not info_hash:
        return []
    try:
        datos = session.get(session.headers["Referer"] + "/api/v2/torrents/files",
                            timeout=10, params={"hash": info_hash}).json()
    except (requests.RequestException, ValueError):
        return []
    return [row.get("name") or "" for row in datos if isinstance(row, dict)]


def _archivo_visible(content_path):
    """¿La app ve el archivo/carpeta que qBittorrent dice haber guardado?

    True si existe, está dentro de la carpeta vigilada y no trae basura de
    descarga a medio hacer. Si es False, el problema no es el vigilante: es el
    montaje o los permisos, y hay que decirlo en pantalla.
    """
    if not content_path:
        return None
    raiz = (config.get("downloads_dir") or "").rstrip("/")
    if raiz and not content_path.startswith(raiz + "/"):
        return False
    try:
        return os.path.exists(content_path)
    except OSError:
        return False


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
    mirar_trackers = 5   # pocas consultas por vuelta: la página pregunta cada 5 s
    for t in data if isinstance(data, list) else []:
        progress = float(t.get("progress") or 0)
        size = int(t.get("size") or 0)
        item = {
            "hash": t.get("hash"),
            "name": t.get("name") or "",
            "progress": round(progress * 100, 1),
            "size": size,
            "done": int(size * progress),
            "speed": int(t.get("dlspeed") or 0),
            "eta": int(t.get("eta") or 0),
            "state": t.get("state") or "",
            "state_label": _QB_STATE.get(t.get("state") or "", t.get("state") or ""),
            # Dónde quedó y si ESTA app lo ve: cuando qBittorrent termina y el
            # archivo no aparece en la bandeja, antes no había forma de saber si
            # era el montaje, los permisos o el vigilante.
            "content_path": t.get("content_path") or "",
            "visto": _archivo_visible(t.get("content_path") or ""),
            "seeds": int(t.get("num_seeds") or 0),
            "peers": int(t.get("num_leechs") or 0),
            # lo que dice el enjambre (los trackers), no solo lo que ya conectó:
            "swarm": int(t.get("num_complete") or 0),
            "swarm_peers": int(t.get("num_incomplete") or 0),
            # cuándo se agregó (para no rescatar uno recién mandado): segundos epoch
            "added_ts": int(t.get("added_on") or 0),
        }
        # Parado y sin avanzar: se mira si sus trackers responden (es la diferencia
        # entre «nadie lo tiene» y «la lista del sitio está muerta»).
        if mirar_trackers and not item["speed"] and item["progress"] < 100:
            mirar_trackers -= 1
            item["trackers"] = qb_tracker_state(session, item["hash"])
        items.append(item)
    items.sort(key=lambda x: x["progress"])
    # Resumen para la cabecera: cuántos, a cuánto va y cuánto falta. Sin esto
    # hay que sumar a ojo tarjeta por tarjeta.
    activos = [i for i in items if i["progress"] < 100]
    velocidad = sum(i["speed"] for i in activos)
    falta = sum(max(0, i["size"] - i["done"]) for i in activos)
    resumen = {
        "activos": len(activos),
        "bajando": sum(1 for i in activos if i["speed"] > 0),
        "velocidad": velocidad,
        "falta": falta,
        "eta": int(falta / velocidad) if velocidad else 0,
    }
    return {"ok": True, "mensaje": "", "items": items, "resumen": resumen}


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
            # Con la cola puesta, un torrent sin semillas ocupa su turno para siempre.
            "cola": bool((prefs or {}).get("queueing_enabled")),
            "cola_tope": int((prefs or {}).get("max_active_downloads") or 0),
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


def qb_fix_trackers(hashes):
    """Le pone los trackers vivos a torrents que ya están en la lista.

    Arregla lo que ya se mandó con la lista muerta del sitio, sin volver a bajarlo.
    """
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    base = session.headers["Referer"]
    try:
        r = session.post(base + "/api/v2/torrents/addTrackers", timeout=15,
                         data={"hash": hashes.split("|")[0],
                               "urls": chr(10).join(QB_TRACKERS)})
        r.raise_for_status()
    except requests.RequestException as exc:
        return {"ok": False, "mensaje": f"qBittorrent no aceptó los trackers: {exc}"}
    return {"ok": True, "mensaje": ("Trackers agregados (" + str(len(QB_TRACKERS)) +
                                    "). Dale un minuto para que el torrent hable con ellos.")}


def qb_no_queue():
    """Quita el tope de descargas a la vez (lo que deja todo «en cola»)."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    try:
        session.post(session.headers["Referer"] + "/api/v2/app/setPreferences", timeout=10,
                     data={"json": json.dumps({"queueing_enabled": False})})
    except requests.RequestException as exc:
        return {"ok": False, "mensaje": f"qBittorrent no respondió: {exc}"}
    return {"ok": True, "mensaje": "Sin cola: ahora bajan todos a la vez."}


def qb_action(hashes, action):
    """Pausa, reanuda o quita un torrent (sin borrar el archivo descargado)."""
    session, error = _qb_session()
    if not session:
        return {"ok": False, "mensaje": error}
    base = session.headers["Referer"]
    # qBittorrent 5 renombró pause/resume a stop/start (en 5.3.1 «pause» da 404).
    # Se prueban las dos formas: sirve igual con 4.x (Synology suele traer una 4)
    # y con 5.x. Antes, en 5.x, el botón Pausar no hacía nada.
    rutas = {"pausar": ("/api/v2/torrents/stop", "/api/v2/torrents/pause"),
             "reanudar": ("/api/v2/torrents/start", "/api/v2/torrents/resume"),
             "borrar": ("/api/v2/torrents/delete",), "quitar": ("/api/v2/torrents/delete",)}
    if action not in rutas:
        return {"ok": False, "mensaje": "Acción desconocida."}
    datos = {"hashes": hashes}
    # «Quitar» borra también lo bajado: si se deja con deleteFiles=false, el archivo
    # a medias (y su .!qB temporal) se quedan en la carpeta para siempre.
    # `conservar` es para cuando ya está completo y se quiere el archivo.
    datos["deleteFiles"] = "true" if action == "borrar" else "false"
    ultimo = ""
    for ruta in rutas[action]:
        try:
            r = session.post(base + ruta, timeout=15, data=datos)
            r.raise_for_status()
            return {"ok": True, "mensaje": "Listo."}
        except requests.RequestException as exc:
            ultimo = str(exc)[:80]
            continue
    return {"ok": False, "mensaje": f"qBittorrent no respondió: {ultimo}"}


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
    if season and episode and not option.get("pack"):
        name = f"{name} T{int(season):02d}E{int(episode):02d}"
    if option.get("pack"):
        # el paquete ya trae su temporada en el nombre: no se le agrega un capítulo
        name = option.get("title") or name
    notes = " · ".join(x for x in (option.get("audio") and AUDIO_LABEL.get(option["audio"]),
                                   option.get("quality"), option.get("page")) if x)
    if motor() == "qbittorrent":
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
