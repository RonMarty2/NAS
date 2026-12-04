"""Casos reales de nombres que deben reconocerse bien. Sin red ni NAS.

Cada fallo que aparezca con una descarga se agrega aquí antes de arreglarlo.
Uso: python tests/test_reconocimiento.py
"""
import os
import re
import sys
import tempfile

TMP = tempfile.mkdtemp()
DOWNLOADS = os.path.join(TMP, "descargas")
VIDEO = os.path.join(TMP, "video")
os.environ.update(NAS_DB_PATH=os.path.join(TMP, "nas.db"), NAS_DOWNLOADS_DIR=DOWNLOADS,
                  NAS_LIBRARY_ROOTS=VIDEO, TMDB_API_KEY="prueba", NAS_AUTO_REFRESH="0")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import db, identify          # noqa: E402
from app import downloads, feed_sources  # noqa: E402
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


def _archivo(carpeta, nombre):
    """Crea un archivo vacío de verdad (el catálogo comprueba que exista)."""
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, nombre)
    open(ruta, "a").close()
    return ruta


def _serie(catalog, tmdb_id, carpeta, ficha, owned):
    """Ficha en caché y archivos de la serie. owned = [(temporada, capítulo)]."""
    if ficha is not None:
        catalog._set_json(f"series:{tmdb_id}", ficha)
    for season, ep in owned:
        nombre = f"{carpeta} - S{season:02d}E{ep:02d}.mkv"
        ruta = _archivo(os.path.join(VIDEO, "series", carpeta), nombre)
        db.upsert_catalog_file(ruta, nombre, media_type="series", tmdb_id=tmdb_id,
                               season=season, episode=ep, title=ficha["title"] if ficha else carpeta)


def _ficha(nombre, temporadas, ultimo=None):
    """temporadas: [(número, capítulos, fecha de emisión)]."""
    return {
        "title": nombre, "year": 2000, "poster_url": None,
        "seasons": [{"season_number": n, "episode_count": c, "air_date": f} for n, c, f in temporadas],
        "last_aired": ultimo,
    }


def casos_catalogo(fallos):
    """Cuentas de capítulos y pantallas del catálogo. Sin red: la ficha sale de caché."""
    from fastapi.testclient import TestClient
    from app import catalog, config
    from app.main import app

    tmdb.configured = lambda: True
    tmdb.tv_details = lambda tmdb_id: None   # sin red: lo que no esté en caché queda sin revisar
    n = 0

    def revisa(ok, texto):
        nonlocal n
        n += 1
        if not ok:
            fallos.append(texto)

    # (a) Supernatural: huecos exactos por temporada.
    sn = _ficha("Supernatural", [(1, 22, "2005-09-13"), (5, 22, "2010-10-07"), (12, 23, "2017-10-12")])
    _serie(catalog, 1622, "Supernatural",
           sn, [(1, e) for e in range(1, 19)] + [(5, e) for e in range(1, 21)] + [(12, e) for e in range(1, 21)])
    catalog.invalidate_build()
    fila = [s for s in catalog.build_missing()["shows"] if s["tmdb_id"] == 1622]
    esperado = ["Temporada 1: 19-22", "Temporada 5: 21, 22", "Temporada 12: 21-23"]
    revisa(bool(fila) and fila[0]["gaps"] == esperado,
           f"(a) Supernatural gaps: {fila[0]['gaps'] if fila else 'no sale en faltantes'} != {esperado}")

    # (b) Serie sin ficha: sale como sin revisar (nunca se oculta).
    _serie(catalog, 555001, "Serie Sin Ficha", None, [(1, 1)])
    _archivo(os.path.join(VIDEO, "series", "Desconocida"), "Desconocida - S01E01.mkv")
    db.upsert_catalog_file(os.path.join(VIDEO, "series", "Desconocida", "Desconocida - S01E01.mkv"),
                           "Desconocida - S01E01.mkv", media_type="series", tmdb_id=0,
                           import_root=VIDEO, title="Desconocida")
    catalog.invalidate_build()
    sin = build_sin = catalog.build_missing()["unchecked"]
    revisa(any(s["tmdb_id"] == 555001 for s in sin),
           "(b) serie sin ficha no aparece en unchecked")
    revisa(any(s["status"] == "sin_reconocer" for s in build_sin),
           "(b) serie sin reconocer no aparece en unchecked")

    # (c) Capítulos numerados fuera de la lista no restan faltantes.
    _serie(catalog, 555002, "Serie Fuera",
           _ficha("Serie Fuera", [(1, 4, "2001-01-01")]), [(1, 1), (1, 2), (1, 5), (1, 6)])
    catalog.invalidate_build()
    det = catalog.series_episode_detail(555002)
    revisa(det["missing_total"] == 2 and det["status"] == "faltan" and det["extras_count"] == 2,
           f"(c) fuera de lista: faltan={det['missing_total']} estado={det['status']} extras={det['extras_count']}")

    # (d) Lo que aún no se estrena no cuenta como faltante.
    _serie(catalog, 555003, "Serie Estreno",
           _ficha("Serie Estreno", [(1, 10, "2020-01-01")], ultimo=[1, 6]), [(1, e) for e in range(1, 7)])
    catalog.invalidate_build()
    det = catalog.series_episode_detail(555003)
    revisa(det["status"] == "completa" and det["unaired_total"] == 4 and det["missing_total"] == 0
           and det["expected_total"] == 6,
           f"(d) por estrenar: estado={det['status']} sin_estrenar={det['unaired_total']} "
           f"faltan={det['missing_total']} esperados={det['expected_total']}")

    # (e) Episodio movido cuyo archivo se borró no cuenta; biblioteca ausente sí cuenta.
    _serie(catalog, 555005, "Serie Borrada", _ficha("Serie Borrada", [(1, 2, "2001-01-01")]), [(1, 2)])
    _archivo(os.path.join(VIDEO, "series", "Serie Borrada"), "otro.txt")
    it = db.add_item(os.path.join(DOWNLOADS, "borrada.mkv"), "borrada.mkv")
    db.update_item(it, status="done", media_type="series", tmdb_id=555005, season=1, episode=1,
                   chosen_title="Serie Borrada",
                   dest_path=os.path.join(VIDEO, "series", "Serie Borrada", "Serie Borrada - S01E01.mkv"))
    config.set("library_roots", f"{VIDEO},{os.path.join(TMP, 'ausente')}")
    _serie(catalog, 555006, "Serie Ausente", _ficha("Serie Ausente", [(1, 2, "2001-01-01")]), [])
    it = db.add_item(os.path.join(DOWNLOADS, "ausente.mkv"), "ausente.mkv")
    db.update_item(it, status="done", media_type="series", tmdb_id=555006, season=1, episode=1,
                   chosen_title="Serie Ausente",
                   dest_path=os.path.join(TMP, "ausente", "Serie Ausente", "Serie Ausente - S01E01.mkv"))
    catalog.invalidate_build()
    borrada = catalog.series_episode_detail(555005)["missing_total"]
    ausente = catalog.series_episode_detail(555006)["missing_total"]
    revisa(borrada == 1, f"(e) archivo movido y borrado cuenta como tenido: faltan={borrada} (debe ser 1; 0 si contara el borrado)")
    revisa(ausente == 1, f"(e) biblioteca ausente no cuenta como faltante: faltan={ausente} (debe ser 1)")

    # Antes de mover: si ningún capítulo cae en la lista oficial, no se afirma «completa».
    raros = [{"filename": "Serie Estreno - S01E99.mkv", "season": 1, "episode": 99}]
    estado = catalog.pending_gaps(555003, raros, {})["status"]
    revisa(estado == "sin_revisar", f"numeración fuera de lista antes de mover: {estado}")

    # (f) Pantallas: sin eventos de arranque (no usar "with").
    cliente = TestClient(app)
    for ruta, textos in [
        ("/catalog", ["Mi álbum"]),
        ("/catalog?view=series", ["Supernatural"]),
        ("/catalog?view=peliculas", ["Películas"]),
        ("/catalog?view=sagas", ["Sagas"]),
        ("/catalog?view=revisar", ["Por revisar"]),
        ("/catalog?view=descubrir", ["Descubrir"]),
        ("/catalog?view=carpetas", ["Carpetas"]),
        ("/catalog?q=super", ["Supernatural"]),
        ("/catalog/search?q=super", ["Supernatural"]),
        ("/faltantes", ["Lo que te falta"]),
        ("/catalog/series?tmdb_id=1622", ["Temporada 1", "Te faltan"]),
        ("/tab/series", ["Series pendientes"]),
    ]:
        r = cliente.get(ruta)
        cuerpo = r.text
        revisa(r.status_code == 200 and all(t in cuerpo for t in textos),
               f"(f) {ruta}: {r.status_code}, falta alguno de {textos}")
    return n


def casos_confirmar(fallos):
    """Un apóstrofo en un nombre rompía el confirm() y la acción se hacía sin
    preguntar. En un on...="..." solo pueden ir números; el texto va en un
    atributo entre comillas simples y con |tojson."""
    from app.main import templates
    carpeta = os.path.join(os.path.dirname(__file__), "..", "app", "templates")
    nombres = sorted(f for f in os.listdir(carpeta) if f.endswith(".html"))
    for nombre in nombres:
        templates.env.get_template(nombre)   # falla si la plantilla no compila
        with open(os.path.join(carpeta, nombre), encoding="utf-8") as f:
            texto = f.read()
        malos = [e for atributo in re.findall(r'\bon\w+="([^"]*)"', texto)
                 for e in re.findall(r"\{\{\s*(.*?)\s*\}\}", atributo)
                 if not re.search(r"(\.count|\.id|\['id'\])$", e)]
        if malos:
            fallos.append(f"{nombre}: texto dentro de un on...=\"\": {malos}")
        # El <script> de una plantilla no se compila al renderizar: un desbalance
        # de llaves rompe la página EN EL NAVEGADOR y se ve «vacía» sin error.
        # Caso real (04-12-2026): Descargas salía sin la lista porque al insertar
        # el bloque de yt-dlp se partió en dos el bucle de las descargas directas.
        for js in re.findall(r"<script>(.*?)</script>", texto, re.S):
            if js.count("{") != js.count("}") or js.count("(") != js.count(")"):
                fallos.append(f"{nombre}: llaves o paréntesis desbalanceados en un <script>")
    return len(nombres)


# Trozo real de la ficha de una opción (el sitio escribe atributos sin comillas).
FICHA_ELITE = """
<meta property=og:image content="/wp-content/uploads/portadas/1531070721-nuestro-sitio.jpg"/>
<div class=secc-ppal>
<h4>Información técnica</h4>
<p class=descrip>
<span><b>Fecha:</b> 04-04-2017</span><br>
<span><b>Tamaño:</b> 891.25 MBs</span><br>
<span><b>Genero:</b> <a href="https://www.elitetorrent.com/genero/drama-5/" rel="category tag">Drama</a>, <a href="https://www.elitetorrent.com/genero/familia-6/">Familia</a></span><br>
<span><b>Idioma:</b> VOSE</span><br>
<span><b>Calidad:</b> 1080p</span><br>
</p>
<h4>Detalles</h4>
<p class=descrip> Todas las familias tienen secretos, pero en la familia Green están
enterrados muy profundamente. </p>
</div>
"""

RESULTADO_ELITE = """
<ul class="miniboxs miniboxs-ficha">
<li>
<div class=imagen>
<a href="https://www.elitetorrent.com/series/big-bang-12x24-2/" title="Big Bang 12&#215;24">
<img src="/x.gif" data-src="https://www.elitetorrent.com/poster.png"/>
</a>
<span class="marca estreno" id=idiomacio><i><img src='lazing_new.gif' data-src='https://www.elitetorrent.com/wp-content/themes/EliteTorrent/images/latino.png' title='Pelicula en Espanol Latino'></i></span>
<span class="marca estreno" style="right:0"><i>720p</i></span>
<div class=voto1 title="Peso"><span class=dig1>290.00 MBs</span></div>
</div>
<div class=meta>
<a class=nombre href="https://www.elitetorrent.com/series/big-bang-12x24-2/" title="Big Bang 12&#215;24">Big Bang 12&#215;24</a>
</div>
</li>
</ul>
"""


def casos_descargas(fallos):
    """Buscador, orden y envío de descargas. Sin red."""
    from app import catalog, downloads, sources

    n = 0

    def revisa(ok, texto):
        nonlocal n
        n += 1
        if not ok:
            fallos.append(texto)

    # (a) Consultas: los dos nombres, en las formas que usan los sitios.
    # Caso real (04-12-2026): la app preguntaba UNA vez «Serie 7x06» y solo con el
    # título traducido; 4 de 4 series reales dieron 0 opciones. Con «S07E06» y el
    # título original, las mismas fuentes devolvieron 108 y 22.
    q = downloads.build_queries(["La Teoría del Big Bang", "The Big Bang Theory"], 12, 24)
    revisa("La Teoría del Big Bang 12x24" in q and "The Big Bang Theory S12E24" in q
           and "The Big Bang Theory 12x24" in q, f"(a) consultas: {q}")

    # (b) Orden: latino primero, luego la calidad preferida y lo más liviano.
    opciones = [
        {"audio": "vose", "quality": "720P", "size": 1342177280},
        {"audio": "latino", "quality": "720P", "size": 304108011},
        {"audio": "castellano", "quality": "1080P", "size": 900000000},
        {"audio": "", "quality": "", "size": 1},
    ]
    orden = [o["audio"] for o in downloads.order(opciones)]
    revisa(orden == ["latino", "castellano", "vose", ""], f"(b) orden de opciones: {orden}")

    # (c) Una serie no se confunde con otra.
    revisa(downloads._same_show("Big Bang 12×24", ["The Big Bang Theory"]), "(c) mismo programa")
    revisa(not downloads._same_show("Stranger Things 2×01", ["The Big Bang Theory"]),
           "(c) serie ajena aceptada")

    # (d) Tamaños del sitio (coma decimal, MB, GB).
    tamanos = [sources._num(x) for x in ["1,45 GBs", "771.41 MBs", "167 MBs"]]
    revisa(tamanos == [1556925644, 808882012, 175112192], f"(d) tamaños: {tamanos}")

    # (e) Chapitas y calidad leídas del HTML real del sitio.
    leido = sources.parse_results(RESULTADO_ELITE)
    revisa(len(leido) == 1 and leido[0]["audio"] == "latino" and leido[0]["quality"] == "720P"
           and leido[0]["season"] == 12 and leido[0]["episode"] == 24
           and 290000000 < leido[0]["size"] < 320000000,
           f"(e) lectura del sitio: {leido}")

    # (g) Porno/hentai: cualquier idioma vale, subtitulado primero; no se descarta nada.
    revisa(downloads.is_adult("Hentai XYZ 1080p") and downloads.is_adult("Porno casero")
           and not downloads.is_adult("Aladdin (2019)"), "(g) reconocer porno/hentai")
    revisa(downloads.is_adult("Algo XXX 2020") and downloads.is_adult("Sueños eróticos"),
           "(g) reconocer porno/hentai sin tildes")
    revisa(downloads.audio_hint(True) == "subtitulado primero"
           and downloads.audio_hint() == "latino primero", "(g) aviso de idioma")
    adulto = [o["audio"] for o in downloads.order(opciones, adult=True)]
    revisa(adulto[0] == "vose" and len(adulto) == len(opciones),
           f"(g) orden en porno/hentai: {adulto}")

    # (h) La ficha de la opción: carátula, año, género y sinopsis (sin red).
    ficha = sources.parse_details(FICHA_ELITE)
    revisa(ficha["poster"].endswith("/portadas/1531070721-nuestro-sitio.jpg"),
           f"(h) carátula: {ficha['poster']}")
    revisa(ficha["year"] == 2017 and ficha["genres"] == "Drama, Familia",
           f"(h) año/género: {ficha['year']} {ficha['genres']}")
    revisa(ficha["synopsis"].startswith("Todas las familias tienen secretos"),
           f"(h) sinopsis: {ficha['synopsis'][:40]}")

    # (f) El enlace del acortador (base64 x4 + rot13) vuelve a ser la ruta del .torrent.
    import base64 as _b64
    import codecs as _codecs
    ruta = "/wp-content/uploads/files/serie-1x02-abc.torrent"
    oculto = _codecs.encode(ruta, "rot13")
    for _ in range(4):
        oculto = _b64.b64encode(oculto.encode()).decode()
    enlace = sources._decode_short(oculto)
    revisa(enlace == ruta, f"(f) enlace descifrado: {enlace[:60]}")

    # (g) Capítulos que faltan, para pintar los botones (sin red: ficha en caché).
    _serie(catalog, 555010, "Serie Descarga", _ficha("Serie Descarga", [(1, 4, "2001-01-01")]), [(1, 1), (1, 2)])
    catalog.invalidate_build()
    faltan = downloads.missing_episodes(555010)
    revisa(faltan == [{"season": 1, "episode": 3}, {"season": 1, "episode": 4}],
           f"(g) capítulos faltantes: {faltan}")

    # (i) Plan por fuente: cada sitio entiende su formato, y se prueba el original.
    from app import config as _cfg
    from app import sources as _src
    plan = downloads.query_plan(["La Teoría del Big Bang", "The Big Bang Theory"], 7, 6,
                                slugs=["elitetorrent", "tpb", "nyaa"])
    elite = [q for s, q in plan if s == "elitetorrent"]
    tpb = [q for s, q in plan if s == "tpb"]
    revisa("La Teoría del Big Bang 7x06" in elite, f"(i) elite sin 7x06: {elite}")
    revisa("The Big Bang Theory S07E06" in tpb and "The Big Bang Theory 7x06" in tpb,
           f"(i) tpb no pide S07E06 ni el título original: {tpb}")
    revisa("La Teoría del Big Bang Temporada 7" in elite, f"(i) falta el paquete: {elite}")
    # 3 fuentes × 6 formas (incluye el nombre pelado, que es donde están los
    # paquetes de temporadas en las series viejas)
    revisa(0 < len(plan) <= 20, f"(i) consultas fuera de presupuesto: {len(plan)}")
    revisa(any(q.strip() == "The Big Bang Theory" for _s, q in plan),
           f"(i) falta la consulta con el nombre pelado (paquetes): {plan}")

    # (p) Caso real (04-12-2026, Las chicas superpoderosas 5x28): un capítulo doble
    # «S01E01E02» del reboot de 2016 se leyó como «sin numerar» y coló para
    # cualquier capítulo; se mandó la serie equivocada 12 veces.
    from app import feed_sources as _fs
    revisa(_fs.infer_season_episode("The.Powerpuff.Girls.2016.S01E01E02.480p.x264-mSD") == (1, 1),
           "(p) S01E01E02 tiene que dar temporada 1, capítulo 1")
    # Y en un LOTE (varios capítulos de la temporada) el paquete que llena 12
    # huecos va antes que una copia suelta de 1 semilla.
    elegido = downloads.order([
        {"title": "suelto", "audio": "", "quality": "480P", "size": 1, "seeds": 1},
        {"title": "completa", "audio": "", "quality": "1080P", "size": 23 * 1024 ** 3,
         "seeds": 81, "pack": True, "covers": 12, "season": 1}], batch=True)[0]["title"]
    revisa(elegido == "completa", f"(p) el paquete que cubre 12 quedó detrás de la copia suelta")

    # (q) Caso real (04-12-2026, «Las chicas superpoderosas», T5): con un capítulo
    # pedido a mano, «The Powerpuff Girls (1998) Season 1-6» (la serie entera, en
    # inglés, 54 GB) le ganaba a la copia del capítulo: se bajaban seis temporadas
    # por los 12 capítulos que faltaban. Manda la copia del capítulo pedido; el
    # paquete de más temporadas va último, y aun en lote pierde con el de SU
    # temporada.
    serie_entera = {"title": "serie entera", "audio": "", "quality": "1080P",
                    "size": 54 * 1024 ** 3, "seeds": 106, "pack": True,
                    "covers": 12, "multi": True}
    puesto = downloads.order([
        serie_entera,
        {"title": "capítulo", "audio": "", "quality": "720P",
         "size": 300 * 1024 ** 2, "seeds": 4, "season": 5, "episode": 28}])
    revisa(puesto[0]["title"] == "capítulo",
           f"(q) el paquete de la serie entera adelanta a la copia del capítulo: {puesto}")
    puesto = downloads.order([
        serie_entera,
        {"title": "temporada", "audio": "", "quality": "1080P",
         "size": 12 * 1024 ** 3, "seeds": 20, "pack": True,
         "covers": 12, "season": 5}], batch=True)
    revisa(puesto[0]["title"] == "temporada",
           f"(q) en lote ganó el paquete de la serie entera: {puesto}")
    # Y un paquete se marca «multi» por lo que dice su nombre, no por su tamaño.
    entera = {"title": "The Powerpuff Girls (1998).Season 1-6.COMPLETE SERIES",
              "season": None, "episode": None, "size": 54 * 1024 ** 3}
    downloads._prepare(entera, 5, 28, [(5, e) for e in range(22, 34)])
    revisa(entera.get("pack") and entera.get("multi") and entera.get("covers") == 12,
           f"(q) la serie entera quedó sin marcar: {entera}")
    una = {"title": "The Powerpuff Girls S05 COMPLETE 1080p", "season": None,
           "episode": None, "size": 12 * 1024 ** 3}
    downloads._prepare(una, 5, 28, [(5, e) for e in range(22, 34)])
    revisa(una.get("pack") and not una.get("multi"),
           f"(q) un paquete de una sola temporada se marcó multi: {una}")

    # (r) Prowlarr: si el enlace no es imán hay que pegarle la apikey. Esa rama
    # usaba `urllib.parse` sin importar `urllib`: la primera vez que Ronald
    # configurara Prowlarr (Fase C) reventaba con NameError y la fuente devolvía
    # cero opciones sin decir por qué.
    class _RespuestaProwlarr:
        def get(self, *_a, **_k):
            return self

        def raise_for_status(self):
            return None

        def json(self):
            return [{"title": "The Powerpuff Girls S05E28 1080p",
                     "downloadUrl": "http://prowlarr:9696/1/download/abc",
                     "infoUrl": "http://prowlarr:9696/1/details/abc",
                     "seeders": 5, "leechers": 1, "size": 1234,
                     "categories": [5000], "indexer": "Prueba"}]

    from app import config as _cfg
    from app import sources as _sources
    _cfg.set("prowlarr_url", "http://prowlarr:9696")
    _cfg.set("prowlarr_key", "clave")
    _sesion = _sources._session
    _sources._session = lambda: _RespuestaProwlarr()
    try:
        hallado = _sources.search_prowlarr("Powerpuff")
    finally:
        _sources._session = _sesion
        _cfg.set("prowlarr_url", "")
        _cfg.set("prowlarr_key", "")
    revisa(bool(hallado) and "apikey=clave" in (hallado[0].get("link") or ""),
           f"(r) Prowlarr no pegó la apikey en el enlace: {hallado}")

    # (s) «Pegar enlace» con qBittorrent iba SIEMPRE a JDownloader: se comparaba
    # la función `motor` con el texto "qbittorrent" (siempre falso), así que un
    # imán terminaba como .crawljob y en el NAS decía «no encontré la carpeta».
    visto = {}
    _motor, _qb, _jd = downloads.motor, downloads.send_qbittorrent, downloads.send_crawljob
    downloads.motor = lambda: "qbittorrent"
    downloads.send_qbittorrent = lambda link, name="": visto.setdefault("qb", link) and {"ok": True}
    downloads.send_crawljob = lambda link, name="": visto.setdefault("jd", link) and {"ok": True}
    try:
        downloads.send_link("magnet:?xt=urn:btih:" + "ab" * 20, "prueba")
    finally:
        downloads.motor, downloads.send_qbittorrent, downloads.send_crawljob = _motor, _qb, _jd
    revisa("qb" in visto and "jd" not in visto,
           f"(s) el enlace pegado no fue a qBittorrent: {visto}")

    # (t) Una copia sin número en el nombre no se sabe qué capítulo es: sirve de
    # último recurso, no puede ganarle a la copia de ESE capítulo.
    raro = {"title": "The.Powerpuff.Girls.2016.1080p.WEB-DL", "season": None,
            "episode": None, "size": 800 * 1024 ** 2, "seeds": 300, "audio": ""}
    justo = {"title": "Las chicas superpoderosas - 5x28", "season": 5, "episode": 28,
             "size": 800 * 1024 ** 2, "seeds": 2, "audio": ""}
    for opcion in (raro, justo):
        downloads._prepare(opcion, 5, 28, [])
    elegido = downloads.order([raro, justo])[0]["title"]
    revisa(elegido == justo["title"],
           f"(t) la copia sin número le ganó a la del capítulo: {elegido}")

    # (u) El paquete de una temporada o de la serie, aunque no falte nada: con
    # «Las chicas superpoderosas» completa (135 de 135) no había ningún botón
    # para pedir «todas las temporadas en inglés».
    _plan = _sources.search_plan
    _titulos = downloads.series_titles
    crudas = [
        {"kind": "series", "title": "The Powerpuff Girls (1998).Season 1-6.COMPLETE",
         "page": "p-serie", "link": "", "size": 54 * 1024 ** 3, "seeds": 106},
        {"kind": "series", "title": "The Powerpuff Girls Temporada 5 COMPLETA",
         "page": "p-t5", "link": "", "size": 8 * 1024 ** 3, "seeds": 3},
        {"kind": "series", "title": "The Powerpuff Girls S05E03 720p",
         "page": "p-ep", "link": "", "size": 300 * 1024 ** 2, "seeds": 9},
        {"kind": "series", "title": "The Powerpuff Girls Temporada 2 COMPLETA",
         "page": "p-t2", "link": "", "size": 8 * 1024 ** 3, "seeds": 9},
    ]
    downloads.series_titles = lambda tmdb_id: ["Las chicas superpoderosas",
                                              "The Powerpuff Girls"]
    _sources.search_plan = lambda plan: (crudas, {"The Pirate Bay": 4})
    try:
        t5 = downloads.search_pack(607, 5)
        entera = downloads.search_pack(607, None)
    finally:
        _sources.search_plan = _plan
        downloads.series_titles = _titulos
    revisa([o["page"] for o in t5["options"]] == ["p-t5", "p-serie"],
           f"(u) paquete de la T5: {[o.get('page') for o in t5['options']]}")
    revisa([o["page"] for o in entera["options"]] == ["p-t2", "p-t5", "p-serie"],
           f"(u) paquete de la serie: {[o.get('page') for o in entera['options']]}")
    from app import health as _health
    revisa(_health.search_name("/v/series/Serie.S01E02_Algo.mkv") == "Serie S01E02 Algo",
           f"(u) nombre para buscar otra copia: {_health.search_name('/v/S.S01E02_A.mkv')}")

    # (v) Caso real (05-12-2026, «La Niñera 3x14»): qBittorrent bajó el capítulo
    # dentro de una carpeta que la app puede atravesar pero no LISTAR, así que
    # `os.walk` no la veía y el archivo nunca llegaba a la bandeja. Los nombres
    # los da qBittorrent: hay que probarlos uno por uno.
    from app import watcher as _watcher
    carpeta = os.path.join(TMP, "descargas", "The.Nanny.S03E14[TGx]")
    os.makedirs(carpeta, exist_ok=True)
    pelicula = os.path.join(carpeta, "The.Nanny.S03E14.mkv")
    with open(pelicula, "wb") as fh:
        fh.write(b"x" * 2048)
    _qb_list = downloads.qb_list
    _qb_files = downloads.qb_files
    downloads.qb_list = lambda category="nas-organizer": {"ok": True, "items": [
        {"hash": "h1", "progress": 100, "content_path": carpeta},
        {"hash": "h2", "progress": 40, "content_path": carpeta},
        {"hash": "h3", "progress": 100, "content_path": "/otra/cosa"}]}
    downloads.qb_files = lambda h: ["The.Nanny.S03E14.mkv"] if h == "h1" else ["x.mkv"]
    try:
        vistos = _watcher._desde_qbittorrent(os.path.join(TMP, "descargas"))
    finally:
        downloads.qb_list, downloads.qb_files = _qb_list, _qb_files
    revisa(vistos == [pelicula],
           f"(v) qBittorrent solo debe aportar el archivo terminado y dentro: {vistos}")

    # (w) Caso real (05-12-2026, foto de la pestaña Buscar): pulsar Bajar en algo
    # que qBittorrent ya tenía daba «no aceptó la descarga: 409 Conflict». 409 es
    # «ya lo tienes», no un fallo.
    class _Sesion409:
        headers = {"Referer": "http://qb:8085"}

        def post(self, *_a, **_k):
            r = _sources.requests.Response()
            r.status_code = 409
            raise _sources.requests.HTTPError("409 Conflict", response=r)

    _sesion_qb, _prefs_qb = downloads._qb_session, downloads._qb_prefs
    downloads._qb_session = lambda: (_Sesion409(), "")
    downloads._qb_prefs = lambda session: None
    try:
        res = downloads.send_qbittorrent("magnet:?xt=urn:btih:" + "cd" * 20, "prueba")
    finally:
        downloads._qb_session, downloads._qb_prefs = _sesion_qb, _prefs_qb
    revisa(res.get("ok") and "Ya estaba" in res.get("mensaje", ""),
           f"(w) un 409 se contó como fallo: {res}")

    # (j) Paquete de temporada: se reconoce, se etiqueta y no cuela en otra temporada.
    revisa(downloads._pack_of("The Big Bang Theory 3 Temporada") == 3, "(j) temporada en nombre")
    revisa(downloads._pack_of("Dark Season 2 1080p") == 2, "(j) season en nombre")
    revisa(downloads._pack_of("Dark S02 COMPLETE") == 2, "(j) S02 suelto")
    revisa(downloads.is_pack("El Chavo Primera Y Segunda Temporada DVD"), "(j) completa")
    # Paquete con rango: «Season 1-6» son seis temporadas, no la 1.
    revisa(downloads._pack_seasons("The Powerpuff Girls (1998).Season 1-6.COMPLETE SERIES")
           == [1, 2, 3, 4, 5, 6],
           "(j) rango Season 1-6: " + str(downloads._pack_seasons("x Season 1-6")))
    revisa(downloads._same_show("The.Powerpuff.Girls.1998.1080p.HMAX.WEB-DL",
                                 ["Las chicas superpoderosas", "The Powerpuff Girls"]),
           "(j) el año (1998) no impide reconocer la serie")
    # Página de «no hay resultados» del sitio: no son resultados las sugerencias.
    from app import sources as _sources
    revisa(_sources.parse_results("<div class=not_results><h1>No se han encontrado resultados "
                                  "para \"x\"</h1></div><ul class=miniboxs><li><a class=nombre "
                                  "href=/a title=B>B</a></li></ul>") == [],
           "(j) la página de «sin resultados» devolvió sugerencias como opciones")
    otra = {"title": "The Big Bang Theory 3 Temporada", "season": None, "episode": None}
    downloads._prepare(otra, 7, 6, [(7, 1), (7, 2)])
    revisa(not downloads._episode_matches(otra, 7, 6),
           "(j) un paquete de la temporada 3 coló como opción del 7x06")
    propia = {"title": "The Big Bang Theory 7 Temporada", "season": None, "episode": None}
    downloads._prepare(propia, 7, 6, [(7, 1), (7, 2), (8, 1)])
    revisa(downloads._episode_matches(propia, 7, 6) and propia.get("covers") == 2,
           f"(j) paquete de la temporada: {propia}")

    # (k) Filtros de búsqueda: basura, tope de peso (por capítulo) y semillas.
    revisa(downloads.junk_search("Big Bang S07E06 sample"), "(k) el sample no se descarta")
    revisa(not downloads.junk_search("Big Bang S07E06 1080p"), "(k) un capítulo normal se descarta")
    _cfg.set("descarga_max_gb", "2")
    _cfg.set("descarga_min_semillas", "5")
    revisa(downloads.too_big(3 * 1024 ** 3), "(k) el tope de peso no se aplica")
    revisa(not downloads.too_big(3 * 1024 ** 3, covers=3),
           "(k) un paquete se mide por capítulo, no entero")
    revisa(downloads.few_seeds(2) and not downloads.few_seeds(None), "(k) semillas mínimas")
    _cfg.set("descarga_max_gb", "0")
    _cfg.set("descarga_min_semillas", "0")

    # (carpeta) La ruta que se le manda a qBittorrent tiene que ser del NAS.
    # Caso real (04-12-2026): una ruta de Windows dejó el episodio en
    # /downloads/C:/Users/… (dentro del contenedor): bajó y no aparecía en la cola.
    revisa(downloads.save_path_ok("/volume1/descargas") and not downloads.save_path_ok("C:/Users/x")
           and not downloads.save_path_ok("descargas") and not downloads.save_path_ok("/downloads/C:/x")
           and not downloads.save_path_ok(""), f"(carpeta) ruta de guardado mal validada")

    # (l) Un «no encontré» no se guarda 10 minutos: una fuente caída no envenena
    # la pantalla (antes, una búsqueda respondió en 0.1 s con el vacío cacheado).
    clave = ("prueba vacio", ("tpb",))
    _src._CACHE[clave] = ([], _src.time.monotonic() - 120)
    revisa(_src._cached(clave) is None, "(l) el vacío sigue cacheado a los 2 minutos")
    _src._CACHE[clave] = ([{"title": "x", "page": "y"}], _src.time.monotonic() - 120)
    revisa(_src._cached(clave) is not None, "(l) lo que sí encontró se perdió a los 2 minutos")

    # (m) Cuando no hay nada, se dice quién tiene algo y quién no.
    revisa("Ninguna" in downloads.por_fuente_message({"The Pirate Bay": 0}),
           "(m) mensaje sin resultados")
    revisa("The Pirate Bay 3" in downloads.por_fuente_message({"The Pirate Bay": 3, "Nyaa": 0}),
           "(m) mensaje con resultados")

    # (n) Lote: busca cada hueco, manda el paquete UNA vez y da la temporada por
    # cubierta (antes era capítulo por capítulo, a mano).
    llamadas = []
    buscar_original, enviar_original = downloads.search_episode, downloads.send

    def falso_buscar(tmdb_id, s, e, extra="", batch=False):
        llamadas.append((s, e))
        return {"options": [{"title": "Serie Descarga Temporada 1", "season": 1,
                             "episode": None, "pack": True, "covers": 2, "size": 10,
                             "seeds": 3, "page": "p" + str(e)}], "mensaje": ""}

    downloads.search_episode = falso_buscar
    downloads.send = lambda option, **kw: {"ok": True, "mensaje": "Enviado."}
    try:
        res = downloads.lote(555010, season=1)
    finally:
        downloads.search_episode, downloads.send = buscar_original, enviar_original
    revisa(len(llamadas) == 2 and len(res["enviados"]) == 1 and res["enviados"][0]["paquete"],
           f"(n) lote: buscó {llamadas} y mandó {res['enviados']}")

    # (o) Caso real (04-12-2026, «Las chicas superpoderosas» T5): 12 capítulos
    # marcados «sin_opciones» por la app VIEJA bloqueaban el lote 7 días, y el
    # panel decía «12 ya iban» y no mandaba nada. Con force se buscan igual; y un
    # envío anotado «enviado» que qBittorrent no tiene (envío fantasma) no bloquea.
    db.add_download(kind="series", tmdb_id=555010, season=1, episode=3, status="sin_opciones",
                    message="Encontraron algo (EliteTorrent 36) pero ninguna copia",
                    plan=db.PLAN_VERSION)
    # Y uno de la versión VIEJA (plan 0): no debe bloquear (limpieza de raíz).
    db.add_download(kind="series", tmdb_id=555010, season=1, episode=3, status="sin_opciones",
                    message="búsqueda vieja", plan=0)
    # (el plan nuevo sí bloquea; el viejo no)
    revisa(db.download_not_found(555010, 1, 3, 1) is True,
           "(o) el «no encontrado» del plan nuevo tiene que bloquear un día")
    db.add_download(kind="series", tmdb_id=555011, season=1, episode=1, status="sin_opciones",
                    message="búsqueda vieja", plan=0)
    revisa(db.download_not_found(555011, 1, 1, 7) is False,
           "(o) el «no encontrado» de la versión vieja sigue bloqueando")
    db.add_download(kind="series", tmdb_id=555010, season=1, episode=4, status="enviado",
                    title="fantasma", link="magnet:?xt=urn:btih:" + "ee" * 20)
    llamadas.clear()

    def buscar_con_opcion(tmdb_id, s, e, extra="", batch=False):
        llamadas.append((s, e))
        return {"options": [{"title": "Serie Descarga 1x0%d" % e, "season": 1, "episode": e,
                             "size": 10, "seeds": 5, "page": "p%d" % e,
                             "link": "magnet:?xt=urn:btih:" + "ab" * 20}], "mensaje": ""}

    downloads.search_episode = buscar_con_opcion
    downloads.send = lambda option, **kw: {"ok": True, "mensaje": "Enviado."}
    downloads.qb_list = lambda category="nas-organizer": {"ok": True, "items": []}
    try:
        sin_forzar = downloads.lote(555010, season=1, episodes=[3, 4])
        forzado = downloads.lote(555010, season=1, episodes=[3, 4], force=True)
    finally:
        downloads.search_episode, downloads.send = buscar_original, enviar_original
    # Sin forzar: el fantasma se manda (qBittorrent no lo tenía) y el «sin_opciones»
    # viejo sigue bloqueado, pero se dice.
    revisa(len(sin_forzar["enviados"]) == 1 and len(sin_forzar["ya"]) == 1,
           f"(o) sin forzar: mandó {len(sin_forzar['enviados'])} y bloqueó {len(sin_forzar['ya'])}")
    revisa(forzado["ok"] and len(forzado["enviados"]) == 2,
           f"(o) forzado no mandó los 2: {forzado}")

    return n


# --- Fuentes nuevas (Nyaa/Sukebei y Pirate Bay): lo que se baja de internet se
# --- probó una vez; lo que se prueba aquí es cómo se lee (sin red).
RSS_SUKEBEI = '''<?xml version="1.0" encoding="utf-8"?>
<rss xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa" version="2.0"><channel>
<item><title>[Grupo] Hentai Ejemplo - 03 (1080p) [ABCD].mkv</title>
<link>https://sukebei.nyaa.si/download/1.torrent</link>
<guid isPermaLink="true">https://sukebei.nyaa.si/view/1</guid>
<nyaa:seeders>12</nyaa:seeders><nyaa:leechers>3</nyaa:leechers>
<nyaa:infoHash>0123456789abcdef0123456789abcdef01234567</nyaa:infoHash>
<nyaa:category>Art - Anime</nyaa:category><nyaa:size>1.5 GiB</nyaa:size>
</item></channel></rss>'''

APIBay = ('[{"id":"10","name":"Aladdin 1992 1080p BluRay","info_hash":"' + "ab" * 20 + '",'
          '"leechers":"4","seeders":"314","size":"1517317427","num_files":"2",'
          '"username":"x","added":"1688822402","status":"vip","category":"207"},'
          '{"id":"11","name":"Aladdin Parody XXX 720p","info_hash":"' + "cd" * 20 + '",'
          '"leechers":"1","seeders":"7","size":"734003200","num_files":"1",'
          '"username":"y","added":"1688822500","status":"member","category":"504"},'
          '{"id":"0","name":"No results returned","info_hash":"","leechers":"0",'
          '"seeders":"0","size":"0","num_files":"0","username":"","added":"0",'
          '"status":"member","category":"0"}]')


def casos_fuentes(fallos):
    """Nyaa/Sukebei y Pirate Bay: leer el RSS y el JSON y sacar opciones útiles."""
    def revisa(ok, texto):
        if not ok:
            fallos.append(texto)
    n = 0
    rss = feed_sources.parse_rss(RSS_SUKEBEI, "sukebei")
    revisa(len(rss) == 1, f"rss: se esperaba 1 opción, salieron {len(rss)}")
    if rss:
        o = rss[0]
        revisa(o["source"] == "sukebei" and o["adult"], "rss: la fuente o el adulto no quedó marcado")
        revisa(o["quality"] == "1080P", f"rss: calidad {o['quality']!r}")
        revisa(o["episode"] == 3, f"rss: capítulo {o['episode']!r}")
        revisa(o["seeds"] == 12 and o["peers"] == 3, f"rss: semillas {o['seeds']}/{o['peers']}")
        revisa(o["size"] == int(1.5 * 1024 ** 3), f"rss: tamaño {o['size']}")
        revisa(o["link"].startswith("magnet:?xt=urn:btih:0123456789abcdef"), "rss: sin imán")
        revisa(o["page"].endswith("/view/1"), f"rss: página {o['page']!r}")
    n += 1

    tpb = feed_sources.parse_apibay(APIBay)
    revisa(len(tpb) == 2, f"tpb: se esperaban 2 opciones, salieron {len(tpb)}")
    if tpb:
        peli, xxx = tpb[0], tpb[-1]
        revisa(peli["kind"] == "movie" and abs(peli["size"] - 1517317427) < 2,
               f"tpb: {peli['kind']} {peli['size']}")
        revisa(peli["seeds"] == 314 and "urn:btih:" + "ab" * 20 in peli["link"], "tpb: imán/semillas")
        revisa(xxx["adult"], "tpb: el porno no quedó marcado como adulto")
    n += 1

    # El mismo lanzamiento en dos fuentes es una sola fila, con las dos anotadas.
    uno = {"title": "Aladdin 1992 1080p BluRay", "quality": "1080P", "size": 1517317427,
           "source": "tpb", "source_label": "The Pirate Bay", "seeds": 5}
    dos = dict(uno, source="elitetorrent", source_label="EliteTorrent", seeds=9)
    junto = downloads.dedupe([uno, dos])
    revisa(len(junto) == 1 and len(junto[0].get("sources") or []) == 2,
           f"dedupe: salieron {len(junto)} filas {[o.get('sources') for o in junto]}")
    revisa(junto and junto[0]["seeds"] == 9, "dedupe: no se quedó con la copia más sana")
    n += 1
    return n


def casos_biblioteca(fallos):
    """Lo que se agrega al NAS debe aparecer solo (sin reimportar a mano).

    El caso real: «la app dice que me falta una película y la estoy viendo».
    """
    from app import catalog, config
    from app.metadata import tmdb

    n = 0

    def revisa(ok, texto):
        nonlocal n
        n += 1
        if not ok:
            fallos.append(texto)

    tmdb.configured = lambda: True
    tmdb.best_match = lambda *a, **k: None  # sin red
    config.set("library_roots", VIDEO)

    root = os.path.normpath(os.path.join(VIDEO, "peli_nuevas"))
    _archivo(root, "Aladdin (1992).mkv")
    catalog.import_folder(root, enrich_limit=0)
    _archivo(root, "Aladdin y el rey de los ladrones (1996).mkv")
    resultado = catalog.refresh_imported_roots(enrich_limit=0)

    nombres = [r["filename"] for r in db.list_catalog_files() if r["path"].startswith(root)]
    revisa("Aladdin y el rey de los ladrones (1996).mkv" in nombres,
           f"biblioteca: el archivo nuevo no apareció ({nombres})")
    revisa(len(nombres) == len(set(nombres)), f"biblioteca: filas repetidas {nombres}")
    revisa(resultado["roots"] >= 1, "biblioteca: no revisó ninguna carpeta")
    return n


def casos_imanes(fallos):
    """Lo que se manda a qBittorrent tiene que llevar trackers vivos.

    Caso real (03-12-2026): todo en 0 B/s. El motor estaba bien (bajó 5 MB/s con un imán
    de prueba); los imanes de EliteTorrent traían la lista de 2009 (publicbt, h33t, pow7…),
    toda muerta, así que el torrent nunca supo dónde buscar copias.
    """
    n = 0

    def revisa(ok, texto):
        nonlocal n
        n += 1
        if not ok:
            fallos.append(texto)

    viejo = ("magnet:?xt=urn:btih:" + "ab" * 20 + "&dn=Aida" +
             "&tr=" + "udp%3A%2F%2Ftracker.publicbt.com%3A80%2Fannounce")
    nuevo = downloads.with_trackers(viejo)
    revisa("publicbt" in nuevo, "imán: se perdió el tracker original")
    for vivo in downloads.QB_TRACKERS:
        revisa("tr=" + vivo.replace("/", "%2F").replace(":", "%3A") in nuevo,
               f"imán: falta el tracker vivo {vivo}")
    revisa(downloads.with_trackers(nuevo) == nuevo, "imán: se duplican los trackers al repetir")

    solo_hash = "magnet:?xt=urn:btih:" + "cd" * 20
    revisa(downloads.with_trackers(solo_hash).count("&tr=") == len(downloads.QB_TRACKERS),
           "imán: un imán sin trackers tiene que salir con todos")
    revisa(downloads.with_trackers("https://sitio/x.torrent") == "https://sitio/x.torrent",
           "imán: un .torrent no se toca (su lista va adentro)")
    revisa(downloads.with_trackers("") == "", "imán: vacío se queda vacío")

    # Estado de los trackers de un torrent: separa «responde» de «muerto».
    class Falsa:
        headers = {"Referer": "http://x"}

        @staticmethod
        def get(url, timeout=0, params=None):
            class R:
                @staticmethod
                def json():
                    return [{"url": "** [DHT] **", "status": 2},
                            {"url": "udp://vivo:1/announce", "status": 2},
                            {"url": "udp://muerto:2/announce", "status": 4},
                            {"url": "udp://espera:3/announce", "status": 1}]
            return R()

    estado = downloads.qb_tracker_state(Falsa(), "ab" * 20)
    revisa(estado == {"total": 3, "ok": 1, "bad": 1}, f"trackers: contó {estado}")
    return n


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
    total = (len(NOMBRES) + len(COINCIDENCIAS) + casos_catalogo(fallos) + casos_confirmar(fallos)
             + casos_descargas(fallos) + casos_biblioteca(fallos) + casos_fuentes(fallos)
             + casos_imanes(fallos))
    for f in fallos:
        print("FALLA", f)
    print(f"{total - len(fallos)} bien, {len(fallos)} mal")
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
