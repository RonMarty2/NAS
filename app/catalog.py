"""Catalogo visual: sagas, peliculas que tienes y faltantes."""
import json
import os
import re
import threading
import time

from . import config, db, episodes as epcalc, filemeta, identify
from .metadata import tmdb


STATUS_KEY = "catalog_status"
CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
SKIP_DIR_NAMES = {"@eadir", "#recycle", "@tmp", ".trash", "$recycle.bin"}
FRANCHISES_PATH = os.path.join(os.path.dirname(__file__), "franchises.json")
_franchise_cache = None

# Caché del catálogo ya armado. build_catalog recorre toda la tabla y parsea el
# JSON de cada película/saga; con bibliotecas grandes eso es caro y se repetía en
# cada apertura de la pestaña (y en cada recarga del sondeo durante una
# importación). Una caché corta lo hace fluido; se refresca solo tras unos
# segundos o cuando algo cambia (mover una peli, importar). Ver invalidate_build().
_BUILD_TTL = 15.0
_build_cache = None
_build_cache_at = 0.0
_build_lock = threading.Lock()


def invalidate_build():
    """Olvida el catálogo armado para que la próxima vista lo recalcule."""
    global _build_cache
    _build_cache = None
    try:
        from . import dashboard
        dashboard.invalidate()
    except Exception:
        pass


def status():
    raw = db.get_setting(STATUS_KEY, "")
    if not raw:
        return {"visible": False, "running": False, "message": ""}
    try:
        data = json.loads(raw)
    except Exception:
        return {"visible": False, "running": False, "message": ""}
    data["visible"] = bool(data.get("running") or data.get("message"))
    return data


def set_status(data):
    db.set_setting(STATUS_KEY, json.dumps(data or {}, ensure_ascii=False))


def owned_movie_items():
    """Compatibilidad: devuelve items movidos por el organizador."""
    return db.list_items(status="done", media_type="movie")


def owned_movie_entries(done_items=None, catalog_rows=None):
    entries = []
    seen = set()
    done_items = db.list_items(status="done", media_type="movie") if done_items is None else done_items
    catalog_rows = db.list_catalog_files(missing=False) if catalog_rows is None else catalog_rows
    gone = _gone_checker()
    for item in done_items:
        if gone(item["dest_path"]):
            continue  # se movió y luego se borró: ya no la tienes
        tmdb_id = _int(item["tmdb_id"])
        if not tmdb_id or tmdb_id in seen:
            continue  # una tarjeta por película, aunque haya varias copias/versiones
        seen.add(tmdb_id)
        entries.append(_entry_from_item(item, "organizer"))
    for row in catalog_rows:
        if row["media_type"] != "movie":
            continue
        tmdb_id = _int(row["tmdb_id"])
        if not tmdb_id or tmdb_id in seen:
            continue
        seen.add(tmdb_id)
        entries.append(_entry_from_catalog_file(row))
    return entries


def update_catalog(limit=60, progress=None):
    """Completa cache de peliculas y sagas. Corre bajo demanda."""
    if not tmdb.configured():
        return {"done": 0, "total": 0, "message": "Falta configurar la API key de TMDB."}

    items = owned_movie_entries()
    total = len(items)
    limit = max(0, int(limit or 0))
    if limit <= 0:
        return {"done": 0, "total": total, "collections": 0, "message": "Catalogo actualizado: 0 consulta(s)."}
    queries = 0
    scanned = 0
    collection_ids = set()

    # Una sola lectura de caché para todas las películas (antes eran dos
    # consultas por película: ~300 conexiones por pasada con 150 pelis).
    cached = db.get_catalog_cache_many(f"movie:{_int(it['tmdb_id'])}" for it in items)

    def _stale_row(row):
        if not row:
            return True
        try:
            return (time.time() - float(row["updated_at"] or 0)) > CACHE_TTL_SECONDS
        except (TypeError, ValueError):
            return True

    for item in items:
        scanned += 1
        tmdb_id = _int(item["tmdb_id"])
        cache_row = cached.get(f"movie:{tmdb_id}")
        detail = _json_from_row(cache_row)
        if (not detail or _stale_row(cache_row)) and queries < limit:
            detail = tmdb.movie_details(tmdb_id)
            if detail:
                _set_json(f"movie:{tmdb_id}", detail)
            queries += 1
        collection = (detail or {}).get("collection") or {}
        if collection.get("id"):
            collection_ids.add(_int(collection["id"]))
        if progress and scanned % 20 == 0:
            progress({"done": queries, "total": total, "current": item["filename"]})
        if queries >= limit:
            break

    collection_done = 0
    for collection_id in sorted(x for x in collection_ids if x):
        if queries >= limit:
            break
        if _cache_stale(f"collection:{collection_id}"):
            detail = tmdb.collection_details(collection_id)
            if detail:
                _set_json(f"collection:{collection_id}", detail)
            queries += 1
        collection_done += 1
        if progress:
            progress({"done": queries, "total": total + len(collection_ids), "current": f"Saga {collection_id}"})

    for movie_id in _custom_franchise_movie_ids():
        if queries >= limit:
            break
        if not _cache_stale(f"movie:{movie_id}"):
            continue
        detail = tmdb.movie_details(movie_id)
        if detail:
            _set_json(f"movie:{movie_id}", detail)
        queries += 1
        if progress:
            progress({"done": queries, "total": total + len(collection_ids), "current": f"Pelicula {movie_id}"})

    return {
        "done": queries,
        "total": total,
        "collections": collection_done,
        "message": f"Catalogo actualizado: {queries} consulta(s).",
    }


def build_catalog(force=False):
    """Catálogo armado, con caché corta para que la pestaña sea fluida."""
    global _build_cache, _build_cache_at
    if not force and _build_cache is not None and (time.monotonic() - _build_cache_at) < _BUILD_TTL:
        return _build_cache
    with _build_lock:
        if not force and _build_cache is not None and (time.monotonic() - _build_cache_at) < _BUILD_TTL:
            return _build_cache
        result = _build_catalog_uncached()
        _build_cache = result
        _build_cache_at = time.monotonic()
        return result


def _build_catalog_uncached():
    done_items = db.list_items(status="done", media_type="movie")
    catalog_rows = db.list_catalog_files(missing=False)
    items = owned_movie_entries(done_items=done_items, catalog_rows=catalog_rows)
    owned_by_id = {_int(item["tmdb_id"]): item for item in items if _int(item["tmdb_id"])}
    movie_cache_keys = {f"movie:{_int(item['tmdb_id'])}" for item in items if _int(item["tmdb_id"])}
    movie_cache_keys.update(f"movie:{tmdb_id}" for tmdb_id in _custom_franchise_movie_ids())
    movie_cache = db.get_catalog_cache_many(movie_cache_keys)
    movie_details = {}
    collection_ids = set()
    for item in items:
        tmdb_id = _int(item["tmdb_id"])
        detail = _json_from_row(movie_cache.get(f"movie:{tmdb_id}"))
        movie_details[tmdb_id] = detail
        collection = (detail or {}).get("collection") or {}
        if collection.get("id"):
            collection_ids.add(_int(collection["id"]))
    collection_cache = db.get_catalog_cache_many(f"collection:{collection_id}" for collection_id in collection_ids)
    collections = {}
    movies = []
    companies = {}
    uncached = 0

    for item in items:
        tmdb_id = _int(item["tmdb_id"])
        detail = movie_details.get(tmdb_id)
        if not detail:
            uncached += 1
            movies.append(_owned_movie(_movie_from_item(item, owned=True), item))
            continue
        movies.append(_owned_movie(_detail_to_movie(detail, owned=True, item=item), item,
                                   (detail.get("collection") or {}).get("name")))
        _collect_companies(companies, detail)
        collection = detail.get("collection") or {}
        collection_id = _int(collection.get("id"))
        if collection_id:
            entry = collections.setdefault(
                collection_id,
                {
                    "id": collection_id,
                    "name": collection.get("name") or "Saga",
                    "poster_url": collection.get("poster_url") or detail.get("poster_url"),
                    "backdrop_url": collection.get("backdrop_url"),
                    "parts": [],
                    "owned_count": 0,
                    "total_count": 0,
                    "missing_count": 0,
                },
            )
            collection_detail = _json_from_row(collection_cache.get(f"collection:{collection_id}"))
            if collection_detail:
                entry["name"] = collection_detail.get("name") or entry["name"]
                entry["poster_url"] = collection_detail.get("poster_url") or entry["poster_url"]
                entry["backdrop_url"] = collection_detail.get("backdrop_url")
                entry["parts"] = [_part_with_owned(part, owned_by_id) for part in collection_detail.get("parts") or []]
            else:
                entry["parts"].append(_part_with_owned(detail, owned_by_id))

    for row in catalog_rows:
        if row["media_type"] == "movie" and not _int(row["tmdb_id"]):
            uncached += 1
            entry = _entry_from_catalog_file(row)
            movies.append(_owned_movie(_movie_from_item(entry, owned=True), entry))

    _apply_custom_franchises(collections, movie_cache, owned_by_id)

    for entry in collections.values():
        unique = {}
        for part in entry["parts"]:
            unique[part["tmdb_id"]] = part
        entry["parts"] = sorted(unique.values(), key=lambda p: (p.get("release_date") or "9999", p.get("title") or ""))
        entry["total_count"] = len(entry["parts"])
        entry["owned_count"] = sum(1 for p in entry["parts"] if p.get("owned"))
        entry["missing_count"] = max(0, entry["total_count"] - entry["owned_count"])

    collections_list = sorted(
        collections.values(),
        key=lambda c: (c["missing_count"] == 0, -c["owned_count"], c["name"].lower()),
    )
    movies.sort(key=lambda m: (_norm(m.get("title")), m.get("year") or 0))
    companies_list = sorted(companies.values(), key=lambda c: (-c["count"], c["name"].lower()))[:18]
    series_prog, series_uncached = series_progress(catalog_rows=catalog_rows)

    # library_dups y by_folder viven aquí (no en llamadas sueltas del route) para
    # compartir el mismo catalog_rows ya leído, y heredar la caché de 15s de
    # build_catalog(). Antes se recalculaban en CADA carga de /catalog (sin
    # caché propia), repitiendo un recorrido completo de la tabla cada vez.
    library_dups = library_duplicates(catalog_rows=catalog_rows)
    by_folder = build_by_folder(catalog_rows=catalog_rows)
    # La lista REAL de "sin reconocer todavía" (sin tmdb_id), separada del
    # contador 'uncached' de arriba (que mezcla "sin tmdb_id" con "tiene
    # tmdb_id pero el detalle aún no se cacheó"). Esta es la que responde
    # "¿ya terminé con todo?": vacía = no queda ninguna huérfana.
    # Las series se agrupan por su carpeta (una línea por serie, no una por
    # episodio: 147 capítulos de Aída sin reconocer = 1 sola línea con el
    # conteo, y corregirla arregla todos sus episodios de una vez).
    unmatched_movies = []
    unmatched_series = {}
    for row in catalog_rows:
        if _int(row["tmdb_id"]):
            continue
        if row["media_type"] == "series":
            u_root = row["import_root"] or _nearest_root(row["path"]) or os.path.dirname(row["path"])
            folder = _series_top_folder(row["path"], u_root)
            entry = unmatched_series.setdefault((u_root, folder.lower()), {
                "title": folder, "path": row["path"], "media_type": "series",
                "episode_count": 0,
            })
            entry["episode_count"] += 1
        else:
            unmatched_movies.append({
                "title": row["title"] or row["filename"], "path": row["path"],
                "media_type": row["media_type"], "episode_count": None,
            })
    unmatched = sorted(unmatched_series.values(), key=lambda e: e["title"].lower()) + \
        sorted(unmatched_movies, key=lambda e: (e["title"] or "").lower())

    return {
        "collections": collections_list,
        "movies": movies,
        "companies": companies_list,
        "series_list": _series_list(series_prog, unmatched_series, catalog_rows),
        "series_progress": series_prog,
        "series_uncached": len(series_uncached),
        "owned_total": len(items),
        "imported_total": len(catalog_rows),
        "uncached": uncached,
        "tmdb_configured": tmdb.configured(),
        "library_dups": library_dups,
        "by_folder": by_folder,
        "unmatched": unmatched[:120],
        "unmatched_total": len(unmatched),
    }


def _custom_franchise_movie_ids():
    ids = []
    for franchise in _custom_movie_franchises():
        for part in franchise.get("parts") or []:
            tmdb_id = _int(part.get("tmdb_id"))
            if tmdb_id:
                ids.append(tmdb_id)
    return ids


def _custom_movie_franchises():
    global _franchise_cache
    if _franchise_cache is not None:
        return _franchise_cache
    try:
        with open(FRANCHISES_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        _franchise_cache = []
        return _franchise_cache

    franchises = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        name = str(item.get("name") or "").strip()
        parts = []
        for part in item.get("parts") or []:
            if not isinstance(part, dict):
                continue
            tmdb_id = _int(part.get("tmdb_id"))
            if not tmdb_id:
                continue
            parts.append({
                "tmdb_id": tmdb_id,
                "title": str(part.get("title") or "").strip(),
                "year": part.get("year"),
                "release_date": str(part.get("release_date") or "").strip(),
            })
        if not key or not name or not parts:
            continue
        franchises.append({
            "key": key,
            "name": name,
            "replace_names": {str(name) for name in (item.get("replace_names") or []) if str(name).strip()},
            "replace_if_subset": item.get("replace_if_subset", True) is not False,
            "parts": parts,
        })
    _franchise_cache = franchises
    return _franchise_cache


def _apply_custom_franchises(collections, movie_cache, owned_by_id):
    for franchise in _custom_movie_franchises():
        part_ids = [_int(part.get("tmdb_id")) for part in franchise.get("parts") or []]
        part_ids = [tmdb_id for tmdb_id in part_ids if tmdb_id]
        if not any(tmdb_id in owned_by_id for tmdb_id in part_ids):
            continue

        _remove_replaced_collections(collections, franchise, set(part_ids))
        entry = {
            "id": f"custom:{franchise['key']}",
            "name": franchise["name"],
            "poster_url": None,
            "backdrop_url": None,
            "parts": [],
            "owned_count": 0,
            "total_count": 0,
            "missing_count": 0,
            "custom": True,
        }
        fallback_by_id = {
            _int(part.get("tmdb_id")): part
            for part in franchise.get("parts") or []
            if _int(part.get("tmdb_id"))
        }
        for tmdb_id in part_ids:
            detail = _json_from_row(movie_cache.get(f"movie:{tmdb_id}"))
            if not detail:
                detail = _fallback_franchise_detail(fallback_by_id[tmdb_id])
            part = _part_with_owned(detail, owned_by_id)
            entry["parts"].append(part)
            if not entry["poster_url"] and part.get("poster_url"):
                entry["poster_url"] = part["poster_url"]
        collections[entry["id"]] = entry


def _remove_replaced_collections(collections, franchise, part_ids):
    replace_names = {(_deaccent(name).lower().strip()) for name in franchise.get("replace_names", set())}
    replace_if_subset = franchise.get("replace_if_subset", True)
    remove_keys = []
    for key, entry in collections.items():
        name = _deaccent(entry.get("name") or "").lower().strip()
        ids = {_int(part.get("tmdb_id")) for part in entry.get("parts") or [] if _int(part.get("tmdb_id"))}
        if name in replace_names or (replace_if_subset and ids and ids.issubset(part_ids)):
            remove_keys.append(key)
    for key in remove_keys:
        collections.pop(key, None)


def _fallback_franchise_detail(part):
    return {
        "tmdb_id": _int(part.get("tmdb_id")),
        "title": part.get("title") or "",
        "year": part.get("year"),
        "release_date": part.get("release_date") or "",
        "poster_url": None,
        "overview": "",
    }


def build_missing():
    """Lista de compras: TODO lo que falta en un solo lugar.

    - Películas de sagas incompletas (separando las que aún no se estrenan,
      que no se pueden conseguir todavía).
    - Episodios que faltan por serie, temporada por temporada.
    Reusa build_catalog() (con su caché), así que no cuesta trabajo extra."""
    cat = build_catalog()
    today = time.strftime("%Y-%m-%d")

    movies = []
    upcoming = []
    for c in cat.get("collections") or []:
        for part in c.get("parts") or []:
            if part.get("owned"):
                continue
            entry = {
                "title": part.get("title") or "",
                "year": part.get("year"),
                "release_date": part.get("release_date") or "",
                "poster_url": part.get("poster_url"),
                "collection": c.get("name") or "",
            }
            date = entry["release_date"]
            if date and date > today:
                upcoming.append(entry)
            else:
                movies.append(entry)
    movies.sort(key=lambda m: (m["collection"].lower(), m["release_date"] or "9999"))
    upcoming.sort(key=lambda m: m["release_date"] or "9999")

    shows = []
    unchecked = []
    total_episodes = 0
    for show in cat.get("series_list") or []:
        if show["status"] in ("sin_revisar", "sin_reconocer"):
            unchecked.append(show)
        elif show["status"] == "faltan":
            total_episodes += show["missing_total"]
            shows.append(show)

    # Películas que YA tienes pero conviene reemplazar/mejorar: están en
    # Castellano (sin Latino), marcadas 'Por mejorar', o en baja resolución (<=720p).
    # Si ya tienes otra copia buena del mismo tmdb_id (1080p+ y sin Castellano),
    # no la listamos para mejorar.
    movie_rows = [r for r in db.list_catalog_files(missing=False) if r["media_type"] == "movie"]

    def _upgrade_reasons(row):
        langs_txt = (row["langs"] or "").lower()
        qual_txt = (row["quality"] or "").lower()
        reasons = []
        tags = []
        if "por mejorar" in langs_txt:
            reasons.append("🔄 Marcada por mejorar")
            tags.append("🔄 Por mejorar")
        if "castellano" in langs_txt and "latino" not in langs_txt and "dual" not in langs_txt:
            reasons.append("🇪🇸 Audio en Castellano (España)")
            tags.append("🇪🇸 Castellano")
        low_q = re.search(r"\b(720p|576p|480p|360p|dvdrip|cam|ts)\b", qual_txt)
        if low_q:
            reasons.append(f"📉 Calidad mejorable ({row['quality']})")
            tags.append(f"📉 {low_q.group(1)}")
        return reasons, tags

    good_tmdb_ids = set()
    for row in movie_rows:
        tid = _int(row["tmdb_id"])
        if tid and not _upgrade_reasons(row)[0]:
            good_tmdb_ids.add(tid)

    upgrades = []
    seen_upg = set()
    for row in movie_rows:
        tid = _int(row["tmdb_id"])
        if tid and tid in good_tmdb_ids:
            continue
        reasons, tags = _upgrade_reasons(row)
        if not reasons:
            continue
        key = tid or row["path"]
        if key in seen_upg:
            continue
        seen_upg.add(key)
        upgrades.append({
            "title": row["title"] or row["filename"],
            "year": row["year"],
            "poster_url": row["poster_url"],
            "quality": row["quality"] or "",
            "langs": row["langs"] or "",
            "reasons": " · ".join(reasons),
            "reason_tags": tags,
            "path": row["path"],
        })
    upgrades.sort(key=lambda u: (u["title"] or "").lower())

    return {
        "movies": movies,
        "upcoming": upcoming,
        "shows": shows,
        "unchecked": unchecked,
        "upgrades": upgrades,
        "total_movies": len(movies),
        "total_upcoming": len(upcoming),
        "total_episodes": total_episodes,
        "total_upgrades": len(upgrades),
    }


# Secciones de "Descubre": género, década, estudio y populares/taquilleras.
# Cada una es una consulta a /discover de TMDB, cacheada mucho tiempo (cambian poco).
DISCOVER_SECTIONS = [
    # Populares / taquilleras / mejor valoradas
    {"key": "pop:popular",   "group": "Populares",  "title": "Más populares",      "filters": {"sort_by": "popularity.desc"}},
    {"key": "pop:revenue",   "group": "Populares",  "title": "Más taquilleras",    "filters": {"sort_by": "revenue.desc"}},
    {"key": "pop:top",       "group": "Populares",  "title": "Mejor valoradas",    "filters": {"sort_by": "vote_average.desc", "vote_count.gte": 2000}},
    # Por género (ids de TMDB)
    {"key": "genre:28",   "group": "Géneros", "title": "Acción",           "filters": {"with_genres": "28"}},
    {"key": "genre:12",   "group": "Géneros", "title": "Aventura",         "filters": {"with_genres": "12"}},
    {"key": "genre:16",   "group": "Géneros", "title": "Animación",        "filters": {"with_genres": "16"}},
    {"key": "genre:35",   "group": "Géneros", "title": "Comedia",          "filters": {"with_genres": "35"}},
    {"key": "genre:27",   "group": "Géneros", "title": "Terror",           "filters": {"with_genres": "27"}},
    {"key": "genre:878",  "group": "Géneros", "title": "Ciencia ficción",  "filters": {"with_genres": "878"}},
    {"key": "genre:18",   "group": "Géneros", "title": "Drama",            "filters": {"with_genres": "18"}},
    {"key": "genre:53",   "group": "Géneros", "title": "Suspenso",         "filters": {"with_genres": "53"}},
    {"key": "genre:10751", "group": "Géneros", "title": "Familia",         "filters": {"with_genres": "10751"}},
    # Por década
    {"key": "decade:2020", "group": "Décadas", "title": "De los 2020s", "filters": {"primary_release_date.gte": "2020-01-01", "primary_release_date.lte": "2029-12-31", "sort_by": "revenue.desc"}},
    {"key": "decade:2010", "group": "Décadas", "title": "De los 2010s", "filters": {"primary_release_date.gte": "2010-01-01", "primary_release_date.lte": "2019-12-31", "sort_by": "revenue.desc"}},
    {"key": "decade:2000", "group": "Décadas", "title": "De los 2000s", "filters": {"primary_release_date.gte": "2000-01-01", "primary_release_date.lte": "2009-12-31", "sort_by": "revenue.desc"}},
    {"key": "decade:1990", "group": "Décadas", "title": "De los 90s",   "filters": {"primary_release_date.gte": "1990-01-01", "primary_release_date.lte": "1999-12-31", "sort_by": "revenue.desc"}},
    {"key": "decade:1980", "group": "Décadas", "title": "De los 80s",   "filters": {"primary_release_date.gte": "1980-01-01", "primary_release_date.lte": "1989-12-31", "sort_by": "revenue.desc"}},
    # Por estudio (ids de compañía de TMDB)
    {"key": "studio:420", "group": "Estudios", "title": "Marvel Studios",   "filters": {"with_companies": "420"}},
    {"key": "studio:174", "group": "Estudios", "title": "Warner Bros.",     "filters": {"with_companies": "174"}},
    {"key": "studio:3",   "group": "Estudios", "title": "Pixar",            "filters": {"with_companies": "3"}},
    {"key": "studio:33",  "group": "Estudios", "title": "Universal",        "filters": {"with_companies": "33"}},
    {"key": "studio:2",   "group": "Estudios", "title": "Walt Disney",      "filters": {"with_companies": "2"}},
]
DISCOVER_TTL_SECONDS = 7 * 24 * 60 * 60


_DUP_STRIP = re.compile(
    r"\b(1080p|2160p|720p|480p|4k|uhd|bluray|bdrip|brrip|web[- ]?dl|webrip|hdtv|dvdrip|hdrip|"
    r"x264|x265|h264|h265|hevc|avc|aac|ac3|eac3|dts|dd5\.?1|ddp5\.?1|10bit|hdr|remux|"
    r"latino|castellano|espanol|español|dual|multi|sub|subs|ingles|vose)\b",
    re.I,
)


def _dup_key(filename, year):
    """Clave 'canónica' para comparar duplicados de VERDAD: título limpio
    (sin etiquetas de calidad/códec/idioma) + año. El año SÍ importa: dos
    películas con el mismo título pero año distinto son casi siempre un
    remake (p.ej. La Momia 1999 vs 2017), no un duplicado. Así, dos archivos
    solo cuentan como duplicados si título Y año coinciden de verdad (evita
    marcar como duplicado pelis distintas de la misma saga que TMDB
    identificó con el mismo tmdb_id por error, p.ej. The Purge)."""
    name = os.path.splitext(filename or "")[0].lower()
    name = re.sub(r"\(?\b(19|20)\d{2}\b\)?", " ", name)  # año en el nombre (ruido)
    name = _DUP_STRIP.sub(" ", name)
    name = re.sub(r"[^a-z0-9à-ÿ]+", " ", name)  # signos -> espacio
    title_key = " ".join(name.split()).strip()
    if not title_key:
        return None
    return (title_key, year or None)


def unmatched_files():
    """Películas y series importadas que TMDB TODAVÍA no reconoció (sin
    tmdb_id). Es la lista real de 'huérfanas sin metadatos': la única forma
    de saber con certeza que no queda nada suelto es que esta lista esté
    vacía."""
    return [
        row for row in db.list_catalog_files(missing=False)
        if not _int(row["tmdb_id"])
    ]


def _deaccent(text):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", text or "")
                   if unicodedata.category(c) != "Mn")


def search_candidates(query, media_type="movie"):
    """Resultados de TMDB para que el usuario elija a mano cuál es el
    correcto. Si no hay resultados, reintenta sin acentos ('Escalofríos' ->
    'Escalofrios'), que a veces desbloquea la búsqueda."""
    media_type = media_type if media_type in ("movie", "series") else "movie"
    query = (query or "").strip()
    if not query:
        return []
    try:
        results = tmdb.search(query, media_type)
        if not results:
            plain = _deaccent(query)
            if plain and plain != query:
                results = tmdb.search(plain, media_type)
    except tmdb.TmdbUnavailable:
        return []  # red caída: la página muestra 'sin resultados' en vez de romperse
    return results


def apply_manual_match(path, tmdb_id, media_type):
    """Aplica a mano la coincidencia de TMDB que el usuario eligió para un
    archivo concreto (arregla tanto 'sin reconocer' como 'reconoció mal')."""
    row = db.get_catalog_file_by_path(path)
    if not row:
        return False, "Ese archivo ya no está en el catálogo."
    tmdb_id = _int(tmdb_id)
    if not tmdb_id:
        return False, "Elige un resultado de la búsqueda."
    media_type = media_type if media_type in ("movie", "series") else row["media_type"]

    if media_type == "series":
        detail = tmdb.tv_details(tmdb_id)
        if not detail:
            return False, "No se pudo obtener esa serie de TMDB."
        _set_json(f"series:{tmdb_id}", detail)
        # Corregir una serie aplica a TODOS sus episodios (misma carpeta de
        # serie), no solo al archivo elegido: si no, una serie con 147
        # capítulos sin reconocer habría que corregirla 147 veces.
        root = row["import_root"] or _nearest_root(row["path"]) or os.path.dirname(row["path"])
        folder = _series_top_folder(row["path"], root).lower()
        fields = dict(tmdb_id=tmdb_id, media_type="series",
                      title=detail.get("title"), year=detail.get("year"),
                      poster_url=detail.get("poster_url"), overview=detail.get("overview"),
                      match_attempts=0)
        targets = []
        for r in db.list_catalog_files(missing=False):
            # Incluye también archivos marcados como 'movie' dentro de la
            # carpeta de la serie (especiales mal clasificados): al corregir
            # la serie se absorben y dejan de salir como tarjeta suelta.
            if r["media_type"] not in ("movie", "series"):
                continue
            r_root = r["import_root"] or _nearest_root(r["path"]) or os.path.dirname(r["path"])
            if r_root == root and _series_top_folder(r["path"], r_root).lower() == folder:
                targets.append(r["path"])
        updated = db.update_catalog_files_bulk(targets, **fields)
        invalidate_build()
        return True, f"Actualizado a: {detail.get('title')} ({detail.get('year') or 's/f'}) — {updated} episodio(s) de la serie."
    else:
        detail = tmdb.movie_details(tmdb_id)
        if not detail:
            return False, "No se pudo obtener esa película de TMDB."
        _set_json(f"movie:{tmdb_id}", detail)
        collection = detail.get("collection") or {}
        if collection.get("id") and _cache_stale(f"collection:{collection['id']}"):
            collection_detail = tmdb.collection_details(collection["id"])
            if collection_detail:
                _set_json(f"collection:{collection['id']}", collection_detail)
        db.update_catalog_file(path, tmdb_id=tmdb_id, media_type="movie",
                                title=detail.get("title"), year=detail.get("year"),
                                poster_url=detail.get("poster_url"), overview=detail.get("overview"),
                                match_attempts=0)
    invalidate_build()
    return True, f"Actualizado a: {detail.get('title')} ({detail.get('year') or 's/f'})."


def prune_cache():
    """Borra de la caché de TMDB lo que ya no corresponde a nada que tengas:
    películas/series que borraste de la biblioteca y sagas que ya ninguna
    película tuya referencia. Evita que la base de datos crezca para siempre.
    Corre al final de 'Actualizar datos' (barato: solo mira claves)."""
    owned_movies = owned_movie_ids()
    owned_series = set()
    for it in db.list_items(status="done", media_type="series"):
        if _int(it["tmdb_id"]):
            owned_series.add(_int(it["tmdb_id"]))
    for row in db.list_catalog_files(missing=False):
        if row["media_type"] == "series" and _int(row["tmdb_id"]):
            owned_series.add(_int(row["tmdb_id"]))

    # Sagas aún referenciadas por alguna película que sí tienes.
    used_collections = set()
    movie_cache = db.get_catalog_cache_many(f"movie:{mid}" for mid in owned_movies)
    for key, row in movie_cache.items():
        detail = _json_from_row(row) or {}
        collection = detail.get("collection") or {}
        if collection.get("id"):
            used_collections.add(_int(collection["id"]))

    stale = []
    for key in db.list_catalog_cache_keys():
        kind, _, raw_id = key.partition(":")
        if kind == "movie" and _int(raw_id) not in owned_movies:
            stale.append(key)
        elif kind == "series" and _int(raw_id) not in owned_series:
            stale.append(key)
        elif kind == "collection" and _int(raw_id) not in used_collections:
            stale.append(key)
        # discover:* y cualquier otra clave se conservan.
    return db.delete_catalog_cache_keys(stale)


def refresh_existing():
    """Revisión RÁPIDA (sin tocar TMDB): comprueba qué archivos ya catalogados
    siguen existiendo en disco y marca como faltantes los que ya no. Útil
    cuando borraste/moviste algo fuera de la app (File Station) y quieres que
    el catálogo/duplicados se actualicen sin repetir el escaneo completo."""
    removed = 0
    checked = 0
    for row in db.list_catalog_files(missing=False):
        checked += 1
        if not os.path.exists(row["path"]):
            db.delete_catalog_file(row["path"])
            removed += 1
    invalidate_build()
    return {"checked": checked, "removed": removed}


_SEQUEL_RE = re.compile(r"\b(?:parte?|part|vol(?:umen)?|cap)?\s*([2-9]|10|ii|iii|iv|v|vi)\b", re.I)


def _sequel_token(filename):
    """Extrae un posible número de entrega ('2', '3', 'ii'...) del nombre de
    archivo para evitar agrupar por error dos entregas distintas de una saga
    si TMDB les asignó el mismo tmdb_id."""
    stem = os.path.splitext(filename or "")[0]
    stem = re.sub(r"\(?\b(19|20)\d{2}\b\)?", " ", stem)
    stem = _DUP_STRIP.sub(" ", stem)
    m = _SEQUEL_RE.search(stem)
    return (m.group(1) or "").lower() if m else ""


def _enrich_copy_meta(row_dict):
    """Obtiene los datos técnicos reales (resolución, idiomas Latino/Castellano,
    pistas de audio, subtítulos, duración, salud) de una copia de biblioteca."""
    path = row_dict.get("path") or ""
    filename = row_dict.get("filename") or os.path.basename(path)
    size_bytes = _int(row_dict.get("size_bytes"))
    raw_json = row_dict.get("media_info") or ""
    info = filemeta.from_json(raw_json)
    need_probe = bool(
        path and os.path.isfile(path)
        and ("duration_seconds" not in info or "readable" not in info)
    )
    if not info or need_probe:
        probed = filemeta.inspect_file(path, filename=filename, size_bytes=size_bytes, allow_probe=True)
        prev_langs = [x.strip() for x in str(row_dict.get("langs") or "").split("·") if x.strip()]
        merged_langs = filemeta._merge_audio_languages(prev_langs, probed.get("audio_languages") or [])
        info.update(probed)
        if merged_langs:
            info["audio_languages"] = merged_langs
        if path and row_dict.get("from_catalog"):
            q_label = " · ".join(x for x in (info.get("quality"), info.get("source"), info.get("video_codec")) if x)
            l_label = " · ".join(info.get("audio_languages") or [])
            try:
                db.update_catalog_file(
                    path,
                    media_info=filemeta.to_json(info),
                    quality=q_label or row_dict.get("quality") or "",
                    langs=l_label or row_dict.get("langs") or "",
                )
            except Exception:
                pass

    langs_list = info.get("audio_languages") or [
        x.strip() for x in str(row_dict.get("langs") or "").split("·") if x.strip()
    ]
    subs_list = info.get("subtitle_languages") or []
    dur_sec = _int(info.get("duration_seconds"))
    dur_h = filemeta._format_duration(dur_sec) if dur_sec else ""
    br = _int(info.get("bitrate_kbps"))
    br_h = (f"{br / 1000:.1f} Mbps" if br >= 1000 else f"{br} kbps") if br else ""
    quality = info.get("resolution") or info.get("quality") or row_dict.get("quality") or ""
    readable = info.get("readable")
    score = filemeta.score_version(info)

    return {
        "path": path,
        "folder": os.path.dirname(path),
        "filename": filename,
        "size_bytes": info.get("size_bytes") or size_bytes,
        "size_h": _human_size(info.get("size_bytes") or size_bytes),
        "quality": quality,
        "video_codec": info.get("video_codec") or "",
        "bitrate_h": br_h,
        "langs": " · ".join(langs_list),
        "langs_list": langs_list,
        "audio_tracks": " · ".join(info.get("audio_tracks") or []),
        "subs": " · ".join(subs_list),
        "duration_seconds": dur_sec,
        "duration_h": dur_h,
        "edition": info.get("edition") or "",
        "readable": readable,
        "score": score,
        "notes": [],
        "recommended": False,
    }


def set_catalog_language(path, lang_tag):
    """Permite marcar manualmente en el inventario el idioma o estado de un
    archivo ('Latino', 'Castellano', 'Dual', 'Inglés', 'Por mejorar'), por si
    el MKV solo traía la etiqueta genérica 'spa' tras haber sido renombrado."""
    row = db.get_catalog_file_by_path(path)
    if not row:
        return False, "Ese archivo no está en el catálogo."
    lang_tag = (lang_tag or "").strip()
    info = filemeta.from_json(row["media_info"] if "media_info" in row.keys() else "")
    if lang_tag:
        info["audio_languages"] = [x.strip() for x in lang_tag.split("·") if x.strip()]
    db.update_catalog_file(
        path,
        langs=lang_tag,
        media_info=filemeta.to_json(info) if info else (row["media_info"] if "media_info" in row.keys() else None),
    )
    invalidate_build()
    return True, f"Idioma/estado actualizado a «{lang_tag or 'Sin especificar'}» para {row['title'] or row['filename']}."


def probe_catalog_files(limit=80, progress=None):
    """Analiza con ffprobe los archivos del Catálogo para descubrir su calidad
    real (1080p/720p/4K), idioma de audio interno (Latino / Castellano / Inglés),
    subtítulos, duración y si están íntegros."""
    rows = [
        r for r in db.list_catalog_files(missing=False)
        if r["path"] and os.path.isfile(r["path"])
    ]
    # Cruzamos con el historial de items movidos para recuperar el nombre original
    # de descarga (antes de renombrar a 'Título (Año).mkv') si traía 'Castellano' o 'Latino'.
    moved_by_dest = {
        it["dest_path"]: it for it in db.list_items(status="done") if it["dest_path"]
    }
    pending = []
    for r in rows:
        info = filemeta.from_json(r["media_info"] if "media_info" in r.keys() else "")
        if not info or "duration_seconds" not in info or not r["langs"] or not r["quality"]:
            pending.append(r)

    if limit:
        pending = pending[:max(1, int(limit))]
    total = len(pending)
    done = 0
    for r in pending:
        done += 1
        moved = moved_by_dest.get(r["path"])
        orig_name = (moved["filename"] if moved and moved["filename"] else r["filename"])
        info = filemeta.inspect_file(r["path"], filename=orig_name, size_bytes=r["size_bytes"], allow_probe=True)
        prev_raw = r["langs"] or (moved["langs"] if moved else "") or ""
        prev_langs = [x.strip() for x in str(prev_raw).split("·") if x.strip()]
        merged_langs = filemeta._merge_audio_languages(prev_langs, info.get("audio_languages") or [])
        if merged_langs:
            info["audio_languages"] = merged_langs
        q_parts = [x for x in (info.get("resolution") or info.get("quality"), info.get("source"), info.get("video_codec")) if x]
        q_label = " · ".join(q_parts) or (r["quality"] or (moved["quality"] if moved else "") or "")
        l_label = " · ".join(info.get("audio_languages") or []) or prev_raw
        db.update_catalog_file(
            r["path"],
            media_info=filemeta.to_json(info),
            quality=q_label,
            langs=l_label,
        )
        if progress and (done % 5 == 0 or done == total):
            progress({
                "done": done,
                "total": total,
                "current": r["filename"],
                "message": f"Analizando calidad e idiomas (ffprobe): {done}/{total}",
            })
    if done:
        invalidate_build()
    return {"probed": done, "total": total}


def library_duplicates(catalog_rows=None):
    """Películas de la biblioteca que están DUPLICADAS: mismo título+año o mismo
    tmdb_id (con igual número de secuela/año) en dos o más archivos reales en disco.
    Analiza cada copia con ffprobe para mostrar calidad, idioma (Latino vs Castellano),
    duración (escenas extra), salud y cuál es la versión recomendada."""
    rows = list(catalog_rows if catalog_rows is not None else db.list_catalog_files(missing=False))
    by_real_path = {}
    for r in rows:
        if r["media_type"] != "movie":
            continue
        p = r["path"]
        if not p or not os.path.isfile(p):
            continue
        rp = os.path.realpath(p)
        by_real_path[rp] = {
            "path": p,
            "filename": r["filename"],
            "size_bytes": r["size_bytes"] or 0,
            "tmdb_id": _int(r["tmdb_id"]),
            "title": r["title"] or r["filename"],
            "year": r["year"],
            "poster_url": r["poster_url"],
            "quality": r["quality"] or "",
            "langs": r["langs"] or "",
            "media_info": r["media_info"] if "media_info" in r.keys() else "",
            "from_catalog": True,
        }
    for it in db.list_items(status="done", media_type="movie"):
        p = it["dest_path"]
        if not p or not os.path.isfile(p):
            continue
        rp = os.path.realpath(p)
        if rp in by_real_path:
            continue
        by_real_path[rp] = {
            "path": p,
            "filename": os.path.basename(p),
            "size_bytes": it["size_bytes"] or 0,
            "tmdb_id": _int(it["tmdb_id"]),
            "title": it["chosen_title"] or it["detected_title"] or os.path.basename(p),
            "year": it["chosen_year"] or it["detected_year"],
            "poster_url": it["poster_url"],
            "quality": it["quality"] or "",
            "langs": it["langs"] or "",
            "media_info": it["media_info"] or "",
            "from_catalog": False,
        }

    by_key = {}
    for rp, entry in by_real_path.items():
        tid = entry["tmdb_id"]
        if tid:
            key = ("tmdb", tid, _sequel_token(entry["filename"]), entry["year"] or 0)
        else:
            dup_k = _dup_key(entry["filename"], entry["year"])
            if dup_k is None:
                continue
            key = ("name", dup_k[0], dup_k[1] or 0)
        by_key.setdefault(key, {})[rp] = entry

    groups = []
    for _key, path_map in by_key.items():
        if len(path_map) < 2:
            continue
        entries = list(path_map.values())
        copies = [_enrich_copy_meta(e) for e in entries]
        copies.sort(key=lambda c: (-c["score"], -(c["size_bytes"] or 0), c["path"]))
        if copies:
            copies[0]["recommended"] = True

        durations = [c["duration_seconds"] for c in copies if c["duration_seconds"] > 0]
        min_dur = min(durations) if len(durations) >= 2 else 0
        for c in copies:
            if c["readable"] is False:
                c["notes"].append("⚠️ Archivo dañado o ilegible")
            if "Castellano" in c["langs_list"] and "Latino" not in c["langs_list"]:
                c["notes"].append("🇪🇸 Audio en Castellano (España)")
            if min_dur > 0 and c["duration_seconds"] - min_dur >= 120:
                extra_min = round((c["duration_seconds"] - min_dur) / 60)
                c["notes"].append(f"🎬 +{extra_min} min más largo (posibles escenas extra / versión extendida)")

        first = max(entries, key=lambda r: bool(r["tmdb_id"]))
        groups.append({
            "tmdb_id": _int(first["tmdb_id"]),
            "title": first["title"] or first["filename"],
            "year": first["year"],
            "poster_url": first["poster_url"],
            "count": len(copies),
            "copies": copies,
        })
    groups.sort(key=lambda g: (g["title"] or "").lower())
    return groups


def _nearest_root(path):
    """Carpeta de biblioteca configurada que contiene `path` (la más específica).

    Respaldo para agrupar archivos que no tienen import_root guardado (se
    importaron antes de que existiera ese campo, o un re-escaneo los saltó por
    no haber cambiado). Sin esto, cada archivo caía en SU PROPIA carpeta exacta
    y una biblioteca de 200 películas se veía como 200 secciones sueltas."""
    # Comparación textual (sin realpath): esto se llama por CADA archivo del
    # catálogo al agrupar/corregir, y realpath toca el disco en cada llamada —
    # miles de accesos por pasada en un NAS modesto. Las rutas del catálogo
    # se guardan tal como se escanearon, así que el prefijo textual basta.
    if not path:
        return None
    best = None
    for root in _catalog_roots():
        rt = (root or "").rstrip("/\\")
        if rt and (path == rt or path.startswith(rt + os.sep)):
            if best is None or len(rt) > len(best):
                best = rt
    return best


def build_by_folder(catalog_rows=None):
    """Agrupa la biblioteca por la carpeta que se escaneó: una sección por cada
    carpeta importada (p.ej. 'peliculas', 'hxh'). Para archivos importados antes
    de guardar la carpeta, usa la carpeta de biblioteca configurada que la
    contiene (no la carpeta exacta del archivo, que fragmentaría todo).

    Las series se colapsan en UNA tarjeta por serie (con el nº de episodios),
    no una por episodio: si no, una sola serie con 60 capítulos llenaba toda
    la pantalla de tarjetas vacías repetidas ('Serie', S01E01, S01E02...).

    `catalog_rows` (opcional) evita un recorrido extra de la tabla."""
    groups = {}
    series_by_group = {}  # (root, clave_serie) -> tarjeta acumulada

    for row in (catalog_rows if catalog_rows is not None else db.list_catalog_files(missing=False)):
        root = row["import_root"] or _nearest_root(row["path"]) or os.path.dirname(row["path"])
        g = groups.setdefault(root, {"root": root, "name": os.path.basename(root.rstrip("/\\")) or root, "items": []})

        if row["media_type"] == "series":
            # Agrupamos SIEMPRE por la carpeta principal de la serie (la
            # primera carpeta después de la raíz escaneada): es como el
            # usuario organiza su disco y no depende ni del tmdb_id ni del
            # título adivinado. Antes se agrupaba por tmdb_id y, si episodios
            # de la MISMA carpeta recibían ids distintos (o unos sí y otros
            # no), la misma serie salía repetida ('Malcolm' x3). Y agrupar por
            # la carpeta inmediata fallaba con series donde cada episodio vive
            # en su propia subcarpeta ('Serie/S01E02/cap.mkv').
            series_folder = _series_top_folder(row["path"], root)
            key = (root, series_folder.lower())
            card = series_by_group.get(key)
            if not card:
                card = {
                    "tmdb_id": 0,
                    "title": series_folder or "Serie",
                    "year": None,
                    "poster_url": None,
                    "media_type": "series",
                    "quality": row["quality"] or "",
                    "langs": row["langs"] or "",
                    "episode_count": 0,
                    # Ruta de un episodio cualquiera: alcanza para "Corregir",
                    # porque corregir una serie aplica a toda su carpeta.
                    "path": row["path"],
                    "_tmdb_votes": {},
                }
                series_by_group[key] = card
                g["items"].append(card)
            card["episode_count"] += 1
            # Los episodios reconocidos "votan": al final la tarjeta muestra
            # el título/póster del match MÁS FRECUENTE del grupo (así un solo
            # episodio mal identificado no renombra la serie entera).
            tmdb_id = _int(row["tmdb_id"])
            if tmdb_id:
                vote = card["_tmdb_votes"].setdefault(tmdb_id, {
                    "count": 0, "title": row["title"], "year": row["year"],
                    "poster_url": row["poster_url"],
                })
                vote["count"] += 1
                if not vote["poster_url"] and row["poster_url"]:
                    vote["poster_url"] = row["poster_url"]
            continue

        row_info = filemeta.from_json(row["media_info"] if "media_info" in row.keys() else "")
        dur_h = filemeta._format_duration(_int(row_info.get("duration_seconds"))) if row_info else ""
        g["items"].append({
            "tmdb_id": _int(row["tmdb_id"]),
            "title": row["title"] or row["filename"],
            "year": row["year"],
            "poster_url": row["poster_url"],
            "media_type": row["media_type"],
            "quality": row["quality"] or "",
            "langs": row["langs"] or "",
            "size_h": _human_size(row["size_bytes"] or 0) if row["size_bytes"] else "",
            "duration_h": dur_h,
            "path": row["path"],
            "episode_count": None,
        })

    # Resuelve los "votos" de cada tarjeta de serie: el match de TMDB más
    # frecuente entre sus episodios decide título/año/póster de la tarjeta.
    for card in series_by_group.values():
        votes = card.pop("_tmdb_votes", {})
        if votes:
            best_id, best = max(votes.items(), key=lambda kv: kv[1]["count"])
            card["tmdb_id"] = best_id
            card["title"] = best["title"] or card["title"]
            card["year"] = best["year"]
            card["poster_url"] = best["poster_url"]

    sections = []
    for g in groups.values():
        g["items"].sort(key=lambda m: ((m["title"] or "").lower(), m["year"] or 0))
        g["count"] = len(g["items"])
        sections.append(g)
    sections.sort(key=lambda s: s["name"].lower())
    return sections


def _series_top_folder(path, root):
    """Primera carpeta después de la raíz escaneada: la carpeta 'de la serie'.

    /v/series/Malcolm/Season 2/cap.mkv con raíz /v/series -> 'Malcolm'.
    Si el archivo está directamente en la raíz (sin subcarpeta), usa el nombre
    del archivo sin extensión como último recurso."""
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        rel = ""
    parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
    if rel.startswith("..") or len(parts) < 2:
        return os.path.splitext(os.path.basename(path))[0]
    return parts[0]


def _human_size(n):
    n = float(n or 0)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024 or unit == "TB":
            return f"{int(n)} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def owned_movie_ids():
    """Conjunto de tmdb_id de películas que el usuario ya tiene."""
    return {_int(e["tmdb_id"]) for e in owned_movie_entries() if _int(e["tmdb_id"])}


def owned_series_ids():
    """Conjunto de tmdb_id de series de las que el usuario ya tiene al menos un episodio."""
    ids = {
        _int(it["tmdb_id"]) for it in db.list_items(status="done", media_type="series")
        if _int(it["tmdb_id"])
    }
    for row in db.list_catalog_files(missing=False):
        if row["media_type"] == "series" and _int(row["tmdb_id"]):
            ids.add(_int(row["tmdb_id"]))
    return ids


def build_discover():
    """Arma las secciones de 'Descubre' desde la cache (sin llamar a la red).

    Marca cuáles tienes y cuáles te faltan. Devuelve grupos ordenados."""
    owned = owned_movie_ids()
    keys = [f"discover:{s['key']}" for s in DISCOVER_SECTIONS]
    cached = db.get_catalog_cache_many(keys)
    groups = {}
    any_cached = False
    for spec in DISCOVER_SECTIONS:
        movies = _json_from_row(cached.get(f"discover:{spec['key']}")) or []
        if not movies:
            continue
        any_cached = True
        cards = []
        for m in movies:
            tmdb_id = _int(m.get("tmdb_id"))
            cards.append({
                "tmdb_id": tmdb_id,
                "title": m.get("title") or "",
                "year": m.get("year"),
                "poster_url": m.get("poster_url"),
                "owned": tmdb_id in owned,
            })
        owned_count = sum(1 for c in cards if c["owned"])
        groups.setdefault(spec["group"], []).append({
            "title": spec["title"],
            "movies": cards,
            "owned_count": owned_count,
            "missing_count": len(cards) - owned_count,
        })
    ordered = []
    for group_name in ["Populares", "Géneros", "Décadas", "Estudios"]:
        if groups.get(group_name):
            ordered.append({"name": group_name, "sections": groups[group_name]})
    return {"groups": ordered, "any_cached": any_cached}


def update_discover(limit=20, progress=None):
    """Descarga/actualiza las secciones de Descubre que estén vencidas o falten.

    Bounded por `limit` consultas por ejecución para no castigar el NAS."""
    if not tmdb.configured():
        return {"done": 0, "message": "Falta configurar la API key de TMDB."}
    done = 0
    for spec in DISCOVER_SECTIONS:
        if done >= limit:
            break
        cache_key = f"discover:{spec['key']}"
        if not _cache_stale_ttl(cache_key, DISCOVER_TTL_SECONDS):
            continue
        movies = tmdb.discover_movies(spec["filters"], limit=20)
        if movies:
            _set_json(cache_key, movies)
        done += 1
        if progress:
            progress({"done": done, "total": len(DISCOVER_SECTIONS), "current": spec["title"]})
    return {"done": done, "message": f"Descubre actualizado: {done} lista(s)."}


MAX_MATCH_ATTEMPTS = 2


def _query_title_from_filename(filename):
    """Título más completo para BUSCAR en TMDB, a partir del nombre de archivo.

    guessit (usado por identify.identify) a veces corta el título en el primer
    guion, perdiendo el subtítulo que distingue películas de la misma saga
    (ej. '12 Horas para sobrevivir - El Año de la Elección (2016)' quedaba
    solo como '12 Horas para sobrevivir', y TMDB devolvía la de 2014 para las
    tres). Esta versión conserva guiones/subtítulo y solo quita ruido técnico
    (calidad, códec, idioma, año, extensión), así la búsqueda es más precisa."""
    name = os.path.splitext(filename or "")[0]
    name = re.sub(r"\(?\b(19|20)\d{2}\b\)?", " ", name)  # año (ruido para buscar)
    name = re.sub(r"\bS\d{1,2}E\d{1,3}\b", " ", name, flags=re.I)  # S05E11
    name = re.sub(r"\b\d{1,2}x\d{1,3}\b", " ", name, flags=re.I)   # 5x11
    name = _DUP_STRIP.sub(" ", name)
    name = re.sub(r"[._]+", " ", name)  # puntos/guiones bajos -> espacio
    return " ".join(name.split()).strip()


def enrich_unmatched(limit=None, progress=None):
    """Rellena póster/datos de TODAS las películas importadas sin match de TMDB
    (las que salían 'Sin imagen'). Las que TMDB no reconoce tras varios intentos
    se dejan de reintentar (para no repetir en cada actualización). Devuelve
    cuántas se reconocieron nuevas."""
    if not tmdb.configured():
        return 0
    pendientes = [
        row for row in db.list_catalog_files(missing=False)
        if row["media_type"] == "movie" and not _int(row["tmdb_id"])
        and (row["match_attempts"] or 0) < MAX_MATCH_ATTEMPTS
    ]
    if limit:
        pendientes = pendientes[:int(limit)]
    total = len(pendientes)
    matched = 0
    for i, row in enumerate(pendientes):
        title = _query_title_from_filename(row["filename"]) or row["title"] or _fallback_title(row["filename"])
        match = None
        if title:
            try:
                match = tmdb.best_match(title, "movie", row["year"])
            except tmdb.TmdbUnavailable:
                # Red/TMDB caídos: NO gastar intentos (no es culpa del título)
                # y NO seguir fila por fila esperando timeouts. Se reintenta
                # en la próxima pasada, gratis.
                break
            except Exception:
                match = None
        if not match:
            db.update_catalog_file(row["path"], match_attempts=(row["match_attempts"] or 0) + 1)
        else:
            db.update_catalog_file(row["path"], **{
                "tmdb_id": match["tmdb_id"],
                "title": match["title"] or title,
                "year": match["year"] or row["year"],
                "poster_url": match["poster_url"],
                "overview": match["overview"],
            })
            matched += 1
            detail = movie_detail(match["tmdb_id"]) or tmdb.movie_details(match["tmdb_id"])
            if detail:
                _set_json(f"movie:{match['tmdb_id']}", detail)
                collection = detail.get("collection") or {}
                if collection.get("id") and _cache_stale(f"collection:{collection['id']}"):
                    collection_detail = tmdb.collection_details(collection["id"])
                    if collection_detail:
                        _set_json(f"collection:{collection['id']}", collection_detail)
        if progress and i % 10 == 0:
            progress({"done": i + 1, "total": total, "current": title or ""})
    return matched


_SE_RE = re.compile(r"[Ss](\d{1,4})[\s._-]*[Ee](\d{1,3})")
_X_RE = re.compile(r"\b(\d{1,2})x(\d{1,3})\b")
# 'T10xC35' (Temporada 10, Capítulo 35 pegados): muy común en grabaciones
# hechas con capturadoras/IPTV en español.
_TXC_RE = re.compile(r"\b[Tt](\d{1,4})[xX][Cc](\d{1,4})\b")
# Formatos comunes en español y otros que antes quedaban 'sin número':
_CAP_RE = re.compile(r"\b[Cc]ap(?:[ií]tulo)?[\s._-]*(\d{1,4})\b")
_EP_WORD_RE = re.compile(r"\b[Ee]p(?:isodio|isode)?[\s._-]*(\d{1,4})\b")
_FOLDER_SEASON_RE = re.compile(r"(?:season|temporada|temp)[\s._-]*(\d{1,4})", re.IGNORECASE)
_LEAD_NUM_RE = re.compile(r"^\s*(\d{1,3})\b")


def _folder_season(path):
    """Temporada según la CARPETA que contiene al archivo: 'Season 2',
    'Temporada 3', 'Season 1973'. Se usa cuando el nombre del archivo no trae
    la temporada (p.ej. 'Temporada 2/05 - El regreso.mkv')."""
    parts = (path or "").replace("\\", "/").split("/")[:-1]
    for part in reversed(parts):
        m = _FOLDER_SEASON_RE.search(part)
        if m:
            return int(m.group(1))
    return None


def _parse_season_episode(filename, path=None):
    """Saca (temporada, episodio) del nombre: 'S10E03', '5x11', 'Capítulo 12',
    'Episodio 5', 'Temporada 2/05 - título.mkv'... Regex primero (rápido);
    guessit con guardián solo como respaldo."""
    m = _SE_RE.search(filename or "") or _X_RE.search(filename or "") or _TXC_RE.search(filename or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    folder = _folder_season(path)
    # 'Capítulo 12' / 'Cap.101' / 'Episodio 5' (muy común en español).
    # 'Cap.101' sin carpeta de temporada suele significar 1x01.
    m = _CAP_RE.search(filename or "") or _EP_WORD_RE.search(filename or "")
    if m:
        num = int(m.group(1))
        if num >= 100 and folder is None:
            return num // 100, num % 100
        return (folder if folder is not None else 1), num
    g = identify.guessit_safe(filename or "")
    s, e = g.get("season"), g.get("episode")
    if isinstance(s, list):
        s = s[0] if s else None
    if isinstance(e, list):
        e = e[0] if e else None
    if e is not None and s is None:
        s = folder if folder is not None else 1  # anime/numeración corrida
    try:
        return int(s), int(e)
    except (TypeError, ValueError):
        pass
    # Último recurso: carpeta de temporada + número al inicio ('05 - título')
    if folder is not None:
        m = _LEAD_NUM_RE.match(filename or "")
        if m:
            return folder, int(m.group(1))
    return None, None


_E_EXTRA = re.compile(r"[\s._-]*[Ee](\d{1,3})")


def _episode_numbers(filename):
    """Todos los (temporada, episodio) que contiene el NOMBRE de un archivo.

    Hay archivos dobles: un solo video con dos capítulos ('S01E16 S01E17',
    'S01E01E02', '1x18 1x19'). Antes solo se contaba el primero y el segundo
    salía como 'te falta' aunque sí lo tienes dentro de ese archivo."""
    name = filename or ""
    pairs = set()
    for m in _SE_RE.finditer(name):
        season = int(m.group(1))
        pairs.add((season, int(m.group(2))))
        pos = m.end()
        while True:
            m2 = _E_EXTRA.match(name, pos)
            if not m2:
                break
            pairs.add((season, int(m2.group(1))))
            pos = m2.end()
    if not pairs:
        for m in _X_RE.finditer(name):
            pairs.add((int(m.group(1)), int(m.group(2))))
    if not pairs:
        for m in _TXC_RE.finditer(name):
            pairs.add((int(m.group(1)), int(m.group(2))))
    return pairs


def backfill_series_episode_numbers():
    """Rellena/corrige temporada-episodio de todos los episodios de serie.

    SIEMPRE recalcula desde el nombre de archivo actual, aunque la fila ya
    tenga un valor guardado: si se importó con una versión vieja del
    detector (antes de reconocer 'Capítulo X', archivos dobles, temporadas
    por año...) ese dato quedaba mal para siempre, porque el re-escaneo no
    lo tocaba de nuevo al no haber cambios en el archivo. Así cualquier
    mejora futura del detector se aplica también a lo ya importado."""
    updates = []
    for r in db.list_catalog_files(missing=False):
        if r["media_type"] != "series":
            continue
        season, episode = _parse_season_episode(r["filename"], r["path"])
        if season is not None and episode is not None and (season, episode) != (r["season"], r["episode"]):
            updates.append((season, episode, r["path"]))
    return db.set_catalog_episode_numbers(updates)


def fix_series_folder_outliers():
    """Corrige episodios 'secuestrados' por otra serie: un archivo cuyo TÍTULO
    de capítulo engañó al buscador (p.ej. 'Malcolm ... El baile de Aida' quedó
    asignado a la serie Aída) aparece como faltante en su serie real, y nada
    lo re-revisa porque ya tiene un tmdb_id (aunque sea el equivocado).

    Regla genérica y conservadora: en una carpeta de serie con >=10 episodios
    reconocidos donde >=80% apuntan a la MISMA serie, los grupos sueltos de
    1-2 archivos que apuntan a OTRA serie heredan la identidad de la carpeta.
    Grupos de 3+ archivos se respetan (p.ej. un reboot o miniserie que convive
    a propósito en la misma carpeta). Sin red: solo datos ya guardados."""
    groups = {}  # (root, carpeta) -> {tmdb_id: [rows]}
    for r in db.list_catalog_files(missing=False):
        if r["media_type"] != "series" or not _int(r["tmdb_id"]):
            continue
        root = r["import_root"] or _nearest_root(r["path"]) or os.path.dirname(r["path"])
        key = (root, _series_top_folder(r["path"], root).lower())
        groups.setdefault(key, {}).setdefault(_int(r["tmdb_id"]), []).append(r)

    fixed = 0
    for counts in groups.values():
        total = sum(len(rows) for rows in counts.values())
        if len(counts) < 2 or total < 10:
            continue
        best_id, best_rows = max(counts.items(), key=lambda kv: len(kv[1]))
        if len(best_rows) < 0.8 * total:
            continue
        proto = best_rows[0]
        for tid, outliers in counts.items():
            if tid == best_id or len(outliers) > 2:
                continue
            fixed += db.update_catalog_files_bulk(
                [r["path"] for r in outliers],
                tmdb_id=best_id, media_type="series",
                title=proto["title"], year=proto["year"],
                poster_url=proto["poster_url"], overview=proto["overview"],
                match_attempts=0)
    if fixed:
        invalidate_build()
    return fixed


def enrich_unmatched_series(limit=None, progress=None):
    """Reintenta reconocer las SERIES importadas sin tmdb_id, por carpeta.

    Primero SIN red: si en la misma carpeta hay episodios YA reconocidos, los
    pendientes heredan esa identificación (mayoría) — gratis y aunque hubieran
    agotado sus intentos. Esto cubre el caso 'Aída tiene 236 episodios
    reconocidos y 36 atascados en sin reconocer'. Solo si la carpeta no tiene
    ningún episodio reconocido se hace UNA búsqueda en TMDB por serie.
    Devuelve cuántos episodios quedaron reconocidos."""
    recognized = {}  # (root, carpeta) -> {tmdb_id: {"count", "row"}}
    groups = {}      # (root, carpeta) -> {"folder", "rows"}
    for row in db.list_catalog_files(missing=False):
        if row["media_type"] != "series":
            continue
        root = row["import_root"] or _nearest_root(row["path"]) or os.path.dirname(row["path"])
        folder = _series_top_folder(row["path"], root)
        key = (root, folder.lower())
        if _int(row["tmdb_id"]):
            vote = recognized.setdefault(key, {}).setdefault(
                _int(row["tmdb_id"]), {"count": 0, "row": row})
            vote["count"] += 1
        else:
            groups.setdefault(key, {"folder": folder, "rows": []})["rows"].append(row)

    series_list = list(groups.items())
    if limit:
        series_list = series_list[:int(limit)]
    total = len(series_list)
    matched = 0
    for i, (key, group) in enumerate(series_list):
        rows = group["rows"]

        # 1) Herencia local (sin red): la identificación mayoritaria de los
        #    episodios ya reconocidos de la misma carpeta.
        votes = recognized.get(key)
        if votes:
            best_id, best = max(votes.items(), key=lambda kv: kv[1]["count"])
            src = best["row"]
            matched += db.update_catalog_files_bulk(
                [row["path"] for row in rows],
                tmdb_id=best_id, media_type="series", title=src["title"],
                year=src["year"], poster_url=src["poster_url"],
                overview=src["overview"], match_attempts=0)
            if progress:
                progress({"done": i + 1, "total": total, "current": group["folder"]})
            continue

        # 2) Búsqueda en TMDB (una por serie), respetando el tope de intentos.
        rows_retryable = [r for r in rows if (r["match_attempts"] or 0) < MAX_MATCH_ATTEMPTS]
        if not rows_retryable or not tmdb.configured():
            continue
        query = _query_title_from_filename(group["folder"]) or \
            _query_title_from_filename(rows[0]["filename"]) or (rows[0]["title"] or "")
        match = None
        if query:
            try:
                match = tmdb.best_match(query, "series", rows[0]["year"])
            except tmdb.TmdbUnavailable:
                break  # red caída: sin castigo de intentos y sin colgarse serie por serie
            except Exception:
                match = None
        if not match:
            db.bump_catalog_match_attempts([row["path"] for row in rows_retryable])
        else:
            if _cache_stale(f"series:{match['tmdb_id']}"):
                detail = tmdb.tv_details(match["tmdb_id"])
                if detail:
                    _set_json(f"series:{match['tmdb_id']}", detail)
            matched += db.update_catalog_files_bulk(
                [row["path"] for row in rows],
                tmdb_id=match["tmdb_id"], media_type="series",
                title=match["title"] or query, year=match["year"],
                poster_url=match["poster_url"], overview=match["overview"],
                match_attempts=0)
        if progress:
            progress({"done": i + 1, "total": total, "current": group["folder"]})
    return matched


def known_roots():
    """Las carpetas de biblioteca que ya se importaron alguna vez."""
    out = []
    for row in db.list_catalog_files():
        root = row["import_root"]
        if root and root not in out and os.path.isdir(root):
            out.append(root)
    return out


def refresh_imported_roots(enrich_limit=10, progress=None):
    """Vuelve a recorrer las carpetas ya importadas para ver archivos nuevos.

    Sin esto, todo lo que se agregue al NAS después de la última importación
    figuraría como «faltante» aunque lo tengas. Es idempotente: los archivos
    sin cambios solo se marcan como vistos.
    """
    roots = known_roots()
    total = {"scanned": 0, "matched": 0, "roots": 0, "message": ""}
    for root in roots:
        result = import_folder(root, enrich_limit=enrich_limit, progress=progress)
        total["scanned"] += result.get("scanned", 0)
        total["matched"] += result.get("matched", 0)
        total["roots"] += 1
    if total["roots"]:
        invalidate_build()
    total["message"] = (f"Biblioteca revisada: {total['scanned']} archivo(s) en "
                         f"{total['roots']} carpeta(s), {total['matched']} reconocidos.")
    return total


def import_folder(root, enrich_limit=80, progress=None):
    """Importa una carpeta existente de biblioteca bajo demanda.

    Recorre nombres/tamanos/fechas y consulta TMDB solo para una cantidad limitada
    por ejecucion. Asi el usuario puede avanzar por tandas sin castigar el NAS.
    """
    root = (root or "").strip()
    if not root or not os.path.isdir(root):
        return {"scanned": 0, "matched": 0, "message": "La carpeta no existe o no es accesible."}
    if not _within_catalog_roots(root):
        return {"scanned": 0, "matched": 0, "message": "Esa carpeta esta fuera de las bibliotecas configuradas."}
    import_root = os.path.normpath(root)  # carpeta escaneada, para agrupar por carpeta
    scan_ts = time.time()
    scanned = 0
    matched = 0
    skipped = 0
    errors = 0
    touched = []  # archivos sin cambios, se marcan como vistos en lote
    tmdb_down = False  # si la red falla, se sigue escaneando sin TMDB
    enrich_limit = max(0, int(enrich_limit or 0))
    # Precargamos lo ya catalogado en un dict (una consulta) en vez de una
    # consulta por archivo. En bibliotecas grandes eso evita miles de queries.
    existing_by_path = {row["path"]: row for row in db.list_catalog_files()}
    for path in _iter_video_files(import_root):
        scanned += 1
        try:
            stat = os.stat(path)
            existing = existing_by_path.get(path)
            filename = os.path.basename(path)
            changed = not existing or existing["size_bytes"] != stat.st_size or existing["mtime_ns"] != stat.st_mtime_ns
            if existing and not changed and existing["tmdb_id"]:
                touched.append(path)
                if len(touched) >= 500:  # vaciar por tandas, no una transacción por archivo
                    db.touch_catalog_files_bulk(touched, scan_ts, import_root)
                    touched = []
                skipped += 1
                continue
            ident = identify.identify_safe(path)
            media_type = ident.get("media_type") if ident.get("media_type") in ("movie", "series") else "movie"
            quality, langs = identify.tech_info_safe(filename)
            fields = {
                "media_type": media_type,
                "title": ident.get("title") or _fallback_title(filename),
                "year": ident.get("year"),
                "quality": quality,
                "langs": langs,
                "last_seen": scan_ts,
                "missing": 0,
                "source": "scan",
                "import_root": import_root,  # carpeta que se escaneó (para agrupar)
                "season": ident.get("season"),
                "episode": ident.get("episode"),
            }
            search_query = _query_title_from_filename(filename) or fields["title"]
            if media_type == "movie" and matched < enrich_limit and tmdb.configured() and not tmdb_down:
                try:
                    match = tmdb.best_match(search_query, "movie", fields["year"])
                except tmdb.TmdbUnavailable:
                    tmdb_down = True  # sigue escaneando SIN red (rápido), sin castigos
                    match = None
                if match:
                    fields.update({
                        "tmdb_id": match["tmdb_id"],
                        "title": match["title"],
                        "year": match["year"],
                        "poster_url": match["poster_url"],
                        "overview": match["overview"],
                    })
                    detail = movie_detail(match["tmdb_id"]) or tmdb.movie_details(match["tmdb_id"])
                    if detail:
                        _set_json(f"movie:{match['tmdb_id']}", detail)
                        collection = detail.get("collection") or {}
                        if collection.get("id") and _cache_stale(f"collection:{collection['id']}"):
                            collection_detail = tmdb.collection_details(collection["id"])
                            if collection_detail:
                                _set_json(f"collection:{collection['id']}", collection_detail)
                    matched += 1
            elif (media_type == "series" and fields["title"] != identify.NO_SERIES_TITLE
                    and matched < enrich_limit and tmdb.configured() and not tmdb_down):
                try:
                    match = tmdb.best_match(search_query, "series", fields["year"])
                except tmdb.TmdbUnavailable:
                    tmdb_down = True
                    match = None
                if match:
                    fields.update({
                        "tmdb_id": match["tmdb_id"],
                        "title": match["title"],
                        "year": match["year"],
                        "poster_url": match["poster_url"],
                        "overview": match["overview"],
                    })
                    if _cache_stale(f"series:{match['tmdb_id']}"):
                        detail = tmdb.tv_details(match["tmdb_id"])
                        if detail:
                            _set_json(f"series:{match['tmdb_id']}", detail)
                    matched += 1
            db.upsert_catalog_file(
                path,
                filename,
                size_bytes=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                **fields,
            )
            if progress and scanned % 20 == 0:
                progress({
                    "done": scanned,
                    "total": 0,
                    "current": filename,
                    "message": f"Importando biblioteca: {scanned} vistos, {matched} reconocidos.",
                })
        except Exception:
            errors += 1
    if touched:
        db.touch_catalog_files_bulk(touched, scan_ts, import_root)
    db.mark_catalog_missing_under_root(import_root, scan_ts)
    return {
        "scanned": scanned,
        "matched": matched,
        "skipped": skipped,
        "errors": errors,
        "message": f"Importacion terminada: {scanned} archivo(s), {matched} reconocido(s), {skipped} ya estaban."
                   + (" ⚠️ TMDB no respondió: se escaneó sin reconocer; vuelve a intentar más tarde." if tmdb_down else ""),
    }


def suggested_roots():
    roots = []
    for path in [
        config.get("default_movie_dir"),
        config.get("default_series_dir"),
        *[x.strip() for x in config.get("library_roots").split(",") if x.strip()],
    ]:
        if path and path not in roots:
            roots.append(path)
    return roots


def _catalog_roots():
    roots = suggested_roots()
    for path in [x.strip() for x in config.get("library_roots").split(",") if x.strip()]:
        if path and path not in roots:
            roots.append(path)
    return roots


def _within_catalog_roots(path):
    try:
        rp = os.path.realpath(path)
    except (OSError, TypeError):
        return False
    for root in _catalog_roots():
        if not root:
            continue
        try:
            rr = os.path.realpath(root)
        except (OSError, TypeError):
            continue
        if rp == rr or rp.startswith(rr + os.sep):
            return True
    return False


def series_detail_cached(tmdb_id):
    return _get_json(f"series:{tmdb_id}") if tmdb_id else None


def owned_episode_map(done_series_items=None, catalog_rows=None):
    """{tmdb_id: {season_number: {episode_numbers...}}} de lo que ya tienes,
    combinando lo organizado (items) y lo importado de biblioteca (catalog_files).

    Acepta las listas ya cargadas (opcional) para no repetir consultas cuando
    el llamador (series_progress) ya las tiene."""
    owned = {}

    def _add(tmdb_id, season, episode):
        tmdb_id = _int(tmdb_id)
        try:
            season = int(season)
            episode = int(episode)
        except (TypeError, ValueError):
            return
        if not tmdb_id:
            return
        owned.setdefault(tmdb_id, {}).setdefault(season, set()).add(episode)

    done_series_items = db.list_items(status="done", media_type="series") if done_series_items is None else done_series_items
    catalog_rows = db.list_catalog_files(missing=False) if catalog_rows is None else catalog_rows
    done_series_items, catalog_rows = _present(done_series_items, catalog_rows)
    for it in done_series_items:
        _add(it["tmdb_id"], it["season"], it["episode"])
        for season, ep in _episode_numbers(it["filename"]):
            _add(it["tmdb_id"], season, ep)
    for row in catalog_rows:
        if row["media_type"] == "series":
            _add(row["tmdb_id"], row["season"], row["episode"])
            # Archivos dobles (S01E16 S01E17): cuentan TODOS sus capítulos
            for season, ep in _episode_numbers(row["filename"]):
                _add(row["tmdb_id"], season, ep)
    return owned


def _series_title_poster(tmdb_id, items_by_id, rows_by_id):
    it = items_by_id.get(tmdb_id)
    if it:
        return (it["chosen_title"] or it["detected_title"] or "", it["poster_url"])
    row = rows_by_id.get(tmdb_id)
    if row:
        return (row["title"] or "", row["poster_url"])
    return ("", None)


def _remap_year_seasons(owned_seasons, seasons_detail):
    """Series organizadas por AÑO en vez de nº de temporada ('Season 1973',
    'S1973E11' de El Chavo): el archivo dice temporada 1973 pero TMDB la llama
    'Temporada 1'. Convierte el año al nº real usando el año de emisión de
    cada temporada. Si no hay coincidencia, se deja como está."""
    year_to_num = {}
    for s in seasons_detail or []:
        y = (s.get("air_date") or "")[:4]
        if y.isdigit():
            year_to_num.setdefault(int(y), s["season_number"])
    if not year_to_num:
        return owned_seasons
    out = {}
    for season, eps in owned_seasons.items():
        num = year_to_num.get(season, season) if season >= 1900 else season
        out.setdefault(num, set()).update(eps)
    return out


def series_progress(catalog_rows=None):
    """Todas las series reconocidas (con tmdb_id) y su estado: 'completa',
    'faltan' o 'sin_revisar' (aún no hay lista oficial; NUNCA se ocultan).
    Solo usa la caché (sin llamar a la red).

    `catalog_rows` (opcional) evita un recorrido extra de catalog_files."""
    done_series_items = db.list_items(status="done", media_type="series")
    catalog_rows = db.list_catalog_files(missing=False) if catalog_rows is None else catalog_rows
    done_series_items, catalog_rows = _present(done_series_items, catalog_rows)
    owned_map = owned_episode_map(done_series_items=done_series_items, catalog_rows=catalog_rows)
    items_by_id = {}
    for it in done_series_items:
        tmdb_id = _int(it["tmdb_id"])
        if tmdb_id and tmdb_id not in items_by_id:
            items_by_id[tmdb_id] = it
    rows_by_id = {}
    for row in catalog_rows:
        if row["media_type"] != "series":
            continue
        tmdb_id = _int(row["tmdb_id"])
        if tmdb_id and tmdb_id not in rows_by_id:
            rows_by_id[tmdb_id] = row

    all_ids = set(items_by_id) | set(rows_by_id)
    cached = db.get_catalog_cache_many(f"series:{tid}" for tid in all_ids)

    out = []
    uncached_ids = []
    for tmdb_id in all_ids:
        detail = _json_from_row(cached.get(f"series:{tmdb_id}"))
        title, poster = _series_title_poster(tmdb_id, items_by_id, rows_by_id)
        owned = owned_map.get(tmdb_id, {})
        if detail:
            result = epcalc.breakdown(detail, _remap_year_seasons(owned, detail.get("seasons")))
        else:
            detail = {}
            uncached_ids.append(tmdb_id)
            result = {"status": "sin_revisar", "seasons": [], "expected_total": 0,
                      "missing_total": 0, "unaired_total": 0, "extras": [],
                      "owned_total": sum(len(v) for v in owned.values())}
        row = rows_by_id.get(tmdb_id)
        out.append({
            "tmdb_id": tmdb_id,
            "title": detail.get("title") or title,
            "year": detail.get("year") or (row["year"] if row else None),
            "poster_url": detail.get("poster_url") or poster,
            # También se busca por el nombre guardado (título local o de carpeta).
            "search": f"{title} {os.path.basename(row['path'] or '') if row else ''}",
            "gaps": _gaps(result["seasons"]),
            "extras_count": len(result["extras"]),
            **{k: result[k] for k in ("status", "seasons", "owned_total", "expected_total",
                                      "missing_total", "unaired_total")},
        })
    out.sort(key=lambda s: _norm(s["title"]))
    return out, uncached_ids


def series_episode_detail(tmdb_id):
    """Detalle de UNA serie: temporada por temporada, qué episodios tienes
    (con el archivo que corresponde) y cuáles faltan. Solo lee la base de
    datos y la caché de TMDB, sin llamadas de red (rápido en el NAS)."""
    tmdb_id = _int(tmdb_id)
    if not tmdb_id:
        return None
    detail = _get_json(f"series:{tmdb_id}") or {}
    done_items, catalog_rows = _present(db.list_items(status="done", media_type="series"),
                                        db.list_catalog_files(missing=False))

    files = {}       # (temporada, episodio) -> nombre de archivo
    unnumbered = []  # archivos de la serie sin nº de episodio detectado
    title = detail.get("title") or ""
    poster = detail.get("poster_url")
    year = detail.get("year")

    def _episode_key(season, episode):
        try:
            return (int(season), int(episode))
        except (TypeError, ValueError):
            return None

    for row in catalog_rows:
        if row["media_type"] != "series" or _int(row["tmdb_id"]) != tmdb_id:
            continue
        title = title or (row["title"] or "")
        poster = poster or row["poster_url"]
        year = year or row["year"]
        # Archivos dobles (S01E16 S01E17): un archivo cubre DOS episodios
        pairs = _episode_numbers(row["filename"])
        key = _episode_key(row["season"], row["episode"])
        if key:
            pairs.add(key)
        if pairs:
            for pair in sorted(pairs):
                files.setdefault(pair, row["filename"])
        else:
            unnumbered.append(row["filename"])
    for it in done_items:
        if _int(it["tmdb_id"]) != tmdb_id:
            continue
        title = title or (it["chosen_title"] or it["detected_title"] or "")
        poster = poster or it["poster_url"]
        pairs = _episode_numbers(it["filename"])
        key = _episode_key(it["season"], it["episode"])
        if key:
            pairs.add(key)
        for pair in sorted(pairs):
            files.setdefault(pair, it["filename"])

    if not files and not unnumbered and not detail:
        return None

    # Series organizadas por AÑO ('S1973E11'): convierte el año de la carpeta
    # al nº de temporada real de TMDB según el año de emisión.
    year_to_num = {}
    for s in detail.get("seasons") or []:
        y = (s.get("air_date") or "")[:4]
        if y.isdigit():
            year_to_num.setdefault(int(y), s["season_number"])
    if year_to_num:
        files = {(year_to_num.get(se, se) if se >= 1900 else se, ep): fn
                 for (se, ep), fn in files.items()}

    owned = {}
    for season, ep in files:
        owned.setdefault(season, set()).add(ep)
    result = epcalc.breakdown(detail, owned) if detail else None

    seasons = []
    known_seasons = set()
    for s in result["seasons"] if result else []:
        num = s["season_number"]
        known_seasons.add(num)
        total = s["total_count"]
        eps = []
        for ep in range(1, total + 1):
            filename = files.get((num, ep))
            eps.append({"number": ep, "owned": filename is not None, "filename": filename,
                        "unaired": ep in s["unaired"]})
        # Episodios que tienes por encima de lo que TMDB lista (extras/errores)
        for (season, ep), filename in sorted(files.items()):
            if season == num and (ep > total or ep < 1):
                eps.append({"number": ep, "owned": True, "filename": filename, "extra": True})
        seasons.append({**s, "episodes": eps})
    # Temporadas que tienes pero que TMDB no lista (p.ej. especiales T0)
    for num in sorted({season for (season, _e) in files if season not in known_seasons}):
        eps = [{"number": ep, "owned": True, "filename": filename}
               for (season, ep), filename in sorted(files.items()) if season == num]
        seasons.append({
            "season_number": num,
            "name": "Especiales" if num == 0 else f"Temporada {num}",
            "total_count": 0,
            "owned_count": len(eps),
            "missing_count": 0,
            "episodes": eps,
        })
    seasons.sort(key=lambda s: s["season_number"])

    return {
        "tmdb_id": tmdb_id,
        "title": title or f"Serie {tmdb_id}",
        "year": year,
        "poster_url": poster,
        "overview": detail.get("overview") or "",
        "seasons": seasons,
        "status": result["status"] if result else "sin_revisar",
        "owned_total": result["owned_total"] if result else len(files),
        "expected_total": result["expected_total"] if result else 0,
        "missing_total": result["missing_total"] if result else 0,
        "unaired_total": result["unaired_total"] if result else 0,
        "extras_count": len(result["extras"]) if result else 0,
        "gaps": _gaps(result["seasons"]) if result else [],
        "unnumbered": sorted(unnumbered)[:30],
        "unnumbered_total": len(unnumbered),
        "has_detail": bool(detail),
    }


def update_series_details(limit=40, progress=None):
    """Descarga/actualiza el detalle (temporadas/episodios) de las series que
    el usuario ya tiene y aún no tienen caché, o cuya caché venció."""
    if not tmdb.configured():
        return 0
    items_ids = {_int(it["tmdb_id"]) for it in db.list_items(status="done", media_type="series") if _int(it["tmdb_id"])}
    row_ids = {_int(r["tmdb_id"]) for r in db.list_catalog_files(missing=False) if r["media_type"] == "series" and _int(r["tmdb_id"])}
    pending = sorted(x for x in (items_ids | row_ids) if _cache_stale(f"series:{x}"))
    pending = pending[:max(0, int(limit or 0))]
    done = 0
    for tmdb_id in pending:
        detail = tmdb.tv_details(tmdb_id)
        if detail:
            _set_json(f"series:{tmdb_id}", detail)
        done += 1
        if progress:
            progress({"done": done, "total": len(pending), "current": detail.get("title", "") if detail else ""})
    return done


# ---------------- Estado de series, listas oficiales y buscador ----------------

def _norm(text):
    return _deaccent(str(text or "")).lower()


def _gone_checker():
    return epcalc.gone_checker(_catalog_roots())


def _present(done_items, catalog_rows):
    """Quita lo que ya no está en disco (borrado o renombrado fuera de la app)."""
    gone = _gone_checker()
    return (
        [it for it in done_items if not gone(it["dest_path"])],
        [r for r in catalog_rows if r["media_type"] != "series" or not gone(r["path"])],
    )


def _owned_movie(movie, source, saga=None):
    movie["path"] = _val(source, "dest_path") or ""
    movie["filename"] = _val(source, "filename") or ""
    movie["saga"] = saga or ""
    return movie


def _gaps(seasons):
    """Huecos en texto: ['Temporada 1: 19-22', 'Temporada 3: completa (16)']."""
    out = []
    for s in seasons:
        missing = s.get("missing_episodes")
        if not missing:
            continue
        if not s.get("owned_count") and len(missing) == s.get("total_count"):
            out.append(f"{s['name']}: completa ({len(missing)})")
        else:
            out.append(f"{s['name']}: {epcalc.ranges(missing)}")
    return out


def _series_list(progress, unmatched_series, catalog_rows):
    """Todas las series que tienes, reconocidas o no, en orden alfabético."""
    out = list(progress)
    unknown = [
        {"title": e["title"], "path": e["path"], "owned_total": e["episode_count"]}
        for e in unmatched_series.values()
    ]
    # Movidas sin reconocer y que todavía no se importaron como biblioteca.
    imported = {r["path"] for r in catalog_rows}
    done, _ = _present(db.list_items(status="done", media_type="series"), [])
    moved = {}
    for it in done:
        if _int(it["tmdb_id"]) or it["dest_path"] in imported:
            continue
        title = it["chosen_title"] or it["detected_title"] or it["filename"]
        entry = moved.setdefault(_norm(title), {"title": title, "path": "", "owned_total": 0})
        entry["owned_total"] += 1
    for entry in unknown + list(moved.values()):
        out.append({
            **entry, "tmdb_id": 0, "year": None, "poster_url": None, "status": "sin_reconocer",
            "search": os.path.basename(entry["path"] or ""), "seasons": [], "gaps": [], "extras_count": 0,
            "expected_total": 0, "missing_total": 0, "unaired_total": 0,
        })
    out.sort(key=lambda s: _norm(s["title"]))
    return out


# Listas oficiales de capítulos: se piden solas, sin botones.
_DETAILS_RETRY_SECONDS = 15 * 60
_details_lock = threading.Lock()
_details_fetching = set()
_details_failed = {}


def _series_ids_in_use():
    ids = owned_series_ids()
    for status_name in ("pending", "processing"):
        for it in db.list_items(status=status_name, media_type="series"):
            if _int(it["tmdb_id"]):
                ids.add(_int(it["tmdb_id"]))
    return ids


def _details_needed(ids):
    ids = {_int(i) for i in ids if _int(i)}
    cached = db.get_catalog_cache_many(f"series:{i}" for i in ids)
    out = []
    for tmdb_id in sorted(ids):
        row = cached.get(f"series:{tmdb_id}")
        detail = _json_from_row(row)
        if (not detail or "last_aired" not in detail
                or time.time() - float(row["updated_at"] or 0) > CACHE_TTL_SECONDS):
            out.append(tmdb_id)
    return out


def series_titles(tmdb_id):
    """Cómo se llama la serie aquí y en su idioma original (sin red).

    El buscador del sitio usa a veces el título traducido y a veces el original
    ('Sobrenatural' / 'Supernatural', 'Big Bang' / 'The Big Bang Theory'), así
    que se prueban los dos.
    """
    detail = _get_json(f"series:{_int(tmdb_id)}") or {}
    titles = []
    for value in (detail.get("title"), detail.get("original_title")):
        value = (value or "").strip()
        if value and value.lower() not in [t.lower() for t in titles]:
            titles.append(value)
    return titles


def fetch_series_detail(tmdb_id):
    detail = tmdb.tv_details(tmdb_id)
    if detail:
        _set_json(f"series:{tmdb_id}", detail)
        _details_failed.pop(tmdb_id, None)
        invalidate_build()
    else:
        _details_failed[tmdb_id] = time.time()
    return bool(detail)


def ensure_series_details(ids=None):
    """Pide en segundo plano las listas que falten. Devuelve cuántas se están
    pidiendo ahora (0 = nada pendiente)."""
    if not tmdb.configured():
        return 0
    needed = _details_needed(_series_ids_in_use() if ids is None else ids)
    now = time.time()
    with _details_lock:
        new = [i for i in needed
               if i not in _details_fetching
               and now - _details_failed.get(i, 0) > _DETAILS_RETRY_SECONDS]
        _details_fetching.update(new)
        total = len(_details_fetching)
    if new:
        def worker():
            for tmdb_id in new:
                try:
                    fetch_series_detail(tmdb_id)
                except Exception:
                    _details_failed[tmdb_id] = time.time()
                finally:
                    with _details_lock:
                        _details_fetching.discard(tmdb_id)

        threading.Thread(target=worker, daemon=True).start()
    return total


def pending_gaps(tmdb_id, items, owned_map):
    """Cómo quedará una serie al mover los pendientes `items`."""
    tmdb_id = _int(tmdb_id)
    detail = series_detail_cached(tmdb_id)
    if not detail:
        return {"status": "sin_revisar"}
    owned = {season: set(eps) for season, eps in owned_map.get(tmdb_id, {}).items()}
    for it in items:
        pairs = set(_episode_numbers(it["filename"]))
        if it["season"] is not None and it["episode"] is not None:
            pairs.add((_int(it["season"]), _int(it["episode"])))
        for season, ep in pairs:
            owned.setdefault(season, set()).add(ep)
    result = epcalc.breakdown(detail, _remap_year_seasons(owned, detail.get("seasons")))
    if result["status"] == "sin_revisar":
        return {"status": "sin_revisar"}
    have = [s for s in result["seasons"] if s["owned_count"]]
    missing = sum(s["missing_count"] for s in have)
    return {
        "status": "faltan" if missing else ("completa" if have else "sin_revisar"),
        "missing": missing,
        "gaps": _gaps(have),
        "absent": [s["season_number"] for s in result["seasons"]
                   if not s["owned_count"] and s["missing_count"]],
        "extras_count": len(result["extras"]),
    }


def search(query, limit=60):
    """Busca en todo: series y películas que tienes, y películas que te faltan."""
    words = _norm(query).split()
    if not words:
        return None
    cat = build_catalog()

    def hit(*parts):
        text = _norm(" ".join(str(p) for p in parts if p))
        return all(w in text for w in words)

    series = [s for s in cat["series_list"] if hit(s["title"], s["year"], s.get("search"))]
    movies = [m for m in cat["movies"]
              if hit(m["title"], m["year"], m["langs"], m["quality"], m["saga"], m["filename"])]
    candidates = [(p, c["name"]) for c in cat["collections"] for p in c["parts"]]
    for group in (build_discover() or {}).get("groups") or []:
        for section in group.get("sections") or []:
            candidates.extend((m, section.get("title") or "") for m in section.get("movies") or [])
    owned_ids = {m["tmdb_id"] for m in cat["movies"] if m["tmdb_id"]}
    missing = {}
    for movie, origin in candidates:
        key = movie.get("tmdb_id") or movie.get("title")
        if movie.get("owned") or movie.get("tmdb_id") in owned_ids or key in missing:
            continue
        if hit(movie.get("title"), movie.get("year"), origin):
            missing[key] = {**movie, "origin": origin}
    missing = list(missing.values())
    return {
        "query": query.strip(),
        "series": series[:limit], "series_total": len(series),
        "movies": movies[:limit], "movies_total": len(movies),
        "missing": missing[:limit], "missing_total": len(missing),
    }


def movie_detail(tmdb_id):
    return _get_json(f"movie:{tmdb_id}") if tmdb_id else None


def collection_detail_cached(collection_id):
    return _get_json(f"collection:{collection_id}") if collection_id else None


def _part_with_owned(part, owned_by_id):
    tmdb_id = _int(part.get("tmdb_id"))
    item = owned_by_id.get(tmdb_id)
    out = {
        "tmdb_id": tmdb_id,
        "title": part.get("title") or "",
        "year": part.get("year"),
        "release_date": part.get("release_date") or "",
        "poster_url": part.get("poster_url"),
        "overview": part.get("overview") or "",
        "owned": bool(item),
        "dest_path": item["dest_path"] if item else "",
        "langs": item["langs"] if item else "",
        "quality": item["quality"] if item else "",
        "size_h": item.get("size_h", "") if item else "",
        "duration_h": item.get("duration_h", "") if item else "",
        "source": item["source"] if item else "",
    }
    return out


def _detail_to_movie(detail, owned=False, item=None):
    return {
        "tmdb_id": _int(detail.get("tmdb_id")),
        "title": detail.get("title") or (_val(item, "title") if item else ""),
        "year": detail.get("year") or (_val(item, "year") if item else None),
        "release_date": detail.get("release_date") or "",
        "poster_url": detail.get("poster_url") or (_val(item, "poster_url") if item else None),
        "owned": owned,
        "dest_path": _val(item, "dest_path") if item else "",
        "langs": _val(item, "langs") if item else "",
        "quality": _val(item, "quality") if item else "",
        "size_h": _val(item, "size_h") if item else "",
        "duration_h": _val(item, "duration_h") if item else "",
        "source": _val(item, "source") if item else "",
    }


def _movie_from_item(item, owned=False):
    return {
        "tmdb_id": _int(_val(item, "tmdb_id")),
        "title": _val(item, "title") or _val(item, "chosen_title") or _val(item, "detected_title") or _val(item, "filename"),
        "year": _val(item, "year") or _val(item, "chosen_year") or _val(item, "detected_year"),
        "poster_url": _val(item, "poster_url"),
        "owned": owned,
        "dest_path": _val(item, "dest_path"),
        "langs": _val(item, "langs"),
        "quality": _val(item, "quality"),
        "size_h": _val(item, "size_h") or "",
        "duration_h": _val(item, "duration_h") or "",
        "source": _val(item, "source") or "organizer",
    }


def _entry_from_item(item, source):
    info = filemeta.from_json(item["media_info"] if "media_info" in item.keys() else "")
    dur_h = filemeta._format_duration(_int(info.get("duration_seconds"))) if info else ""
    return {
        "tmdb_id": _int(item["tmdb_id"]),
        "filename": item["filename"],
        "title": item["chosen_title"] or item["detected_title"] or item["filename"],
        "year": item["chosen_year"] or item["detected_year"],
        "poster_url": item["poster_url"],
        "overview": item["overview"],
        "dest_path": item["dest_path"] or item["original_path"],
        "langs": item["langs"],
        "quality": item["quality"],
        "size_h": _human_size(item["size_bytes"] or 0) if item["size_bytes"] else "",
        "duration_h": dur_h,
        "source": source,
    }


def _entry_from_catalog_file(row):
    info = filemeta.from_json(row["media_info"] if "media_info" in row.keys() else "")
    dur_h = filemeta._format_duration(_int(info.get("duration_seconds"))) if info else ""
    return {
        "tmdb_id": _int(row["tmdb_id"]),
        "filename": row["filename"],
        "title": row["title"] or row["filename"],
        "year": row["year"],
        "poster_url": row["poster_url"],
        "overview": row["overview"],
        "dest_path": row["path"],
        "langs": row["langs"],
        "quality": row["quality"],
        "size_h": _human_size(row["size_bytes"] or 0) if row["size_bytes"] else "",
        "duration_h": dur_h,
        "source": "scan",
    }


def _iter_video_files(root):
    video_exts = config.ext_list("video_exts")
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _skip_dir(d)]
        for name in files:
            if os.path.splitext(name)[1].lower() in video_exts:
                yield os.path.join(dirpath, name)


def _skip_dir(name):
    low = (name or "").lower()
    return low in SKIP_DIR_NAMES or low.startswith("@eadir")


def _fallback_title(filename):
    return os.path.splitext(filename)[0].replace(".", " ").replace("_", " ").strip()


def _collect_companies(companies, detail):
    for company in detail.get("companies") or []:
        name = company.get("name")
        if not name:
            continue
        entry = companies.setdefault(name, {"name": name, "logo_url": company.get("logo_url"), "count": 0})
        entry["count"] += 1
        if not entry.get("logo_url") and company.get("logo_url"):
            entry["logo_url"] = company.get("logo_url")


def _get_json(cache_key):
    row = db.get_catalog_cache(cache_key)
    return _json_from_row(row)


def _json_from_row(row):
    if not row:
        return None
    try:
        return json.loads(row["value"])
    except Exception:
        return None


def _set_json(cache_key, value):
    db.set_catalog_cache(cache_key, json.dumps(value or {}, ensure_ascii=False), time.time())


def _cache_stale(cache_key):
    return _cache_stale_ttl(cache_key, CACHE_TTL_SECONDS)


def _cache_stale_ttl(cache_key, ttl_seconds):
    row = db.get_catalog_cache(cache_key)
    if not row:
        return True
    try:
        updated_at = float(row["updated_at"] or 0)
    except (TypeError, ValueError):
        updated_at = 0
    return (time.time() - updated_at) > ttl_seconds


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _val(item, key):
    if not item:
        return None
    try:
        return item[key]
    except (KeyError, IndexError, TypeError):
        if isinstance(item, dict):
            return item.get(key)
        return None
