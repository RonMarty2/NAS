"""Casos reales de nombres que deben reconocerse bien. Sin red ni NAS.

Cada fallo que aparezca con una descarga se agrega aquí antes de arreglarlo.
Uso: python tests/test_reconocimiento.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp()
DOWNLOADS = os.path.join(TMP, "descargas")
os.environ.update(NAS_DB_PATH=os.path.join(TMP, "nas.db"), NAS_DOWNLOADS_DIR=DOWNLOADS,
                  NAS_LIBRARY_ROOTS=os.path.join(TMP, "video"), TMDB_API_KEY="prueba")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import db, identify          # noqa: E402
from app.metadata import tmdb          # noqa: E402

SIN = identify.NO_SERIES_TITLE

# (ruta dentro de descargas, tipo, título, temporada, episodio)
NOMBRES = [
    ("Supernatural (2005) - S01E03 - Dead in the Water.mkv", "series", "Supernatural", 1, 3),
    ("Supernatural (2005) - S00E66 - The Long Road Home.mkv", "series", "Supernatural", 0, 66),
    ("Full Metal Panic! (2002) - S02E05 - Pelea Limpia.mp4", "series", "Full Metal Panic!", 2, 5),
    ("Aida T10xC35.ts", "series", "Aida", 10, 35),
    ("Capitulo 029 - Adorada Sicilia.mp4", "series", SIN, 1, 29),
    ("Capítulo 5.mkv", "series", SIN, 1, 5),
    ("Ep.07 - Algo.mkv", "series", SIN, 1, 7),
    ("1/Capitulo 4.mkv", "series", SIN, 1, 4),
    ("Dark/Temporada 2/Capitulo 4.mkv", "series", "Dark", 2, 4),
    ("∕TERA∕ANIME∕Full Metal Panic/Capitulo 002 - X.mp4", "series", "Full Metal Panic", 1, 2),
    ("Pelicula 02 - Diablomon Contraataca.mp4", "movie", "Diablomon Contraataca", None, None),
]

# (buscado, año, [(título TMDB, título original, año)], título aceptado o None)
COINCIDENCIAS = [
    ("Supernatural", 2005, [("Supernatural", "Supernatural", 2005)], "Supernatural"),
    ("Full Metal Panic", None, [("Full Metal Panic!", "フルメタル・パニック！", 2002)], "Full Metal Panic!"),
    ("The Office", None, [("La oficina", "The Office", 2005)], "La oficina"),
    ("Pelicula", None, [("Marisol: La película", "Marisol", 2009)], None),
    ("Secuestro", None, [("Secuestro del vuelo 601", "Secuestro del vuelo 601", 2024)], None),
    ("Make My Day", 2002, [("Make My Day", "Make My Day", 2023)], None),
    ("Rocky 2", None, [("Rocky 3", "Rocky III", 1982)], None),
    # No basta con el primer resultado: se elige el que de verdad coincide.
    ("Dark", None, [("Dark Matter", "Dark Matter", 2015), ("Dark", "Dark", 2017)], "Dark"),
]


def main():
    db.init_db()
    fallos = []
    for ruta, tipo, titulo, temporada, episodio in NOMBRES:
        r = identify.identify(os.path.join(DOWNLOADS, *ruta.split("/")))
        got = (r["media_type"], r["title"], r["season"], r["episode"])
        if got != (tipo, titulo, temporada, episodio):
            fallos.append(f"{ruta}: {got}")
    for buscado, anio, respuesta, esperado in COINCIDENCIAS:
        tmdb.search = lambda q, mt, year=None, _r=respuesta: [
            {"tmdb_id": i, "title": t, "original_title": o, "year": y} for i, (t, o, y) in enumerate(_r)]
        got = tmdb.sure_match(buscado, "series", anio)
        if (got and got["title"]) != esperado:
            fallos.append(f"buscar {buscado!r}: {got}")
    for f in fallos:
        print("FALLA", f)
    print(f"{len(NOMBRES) + len(COINCIDENCIAS) - len(fallos)} bien, {len(fallos)} mal")
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
