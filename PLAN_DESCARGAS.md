# Plan: bajar los faltantes desde la propia app

Estado (auditoría 2026-12-04): **el motor funciona; la búsqueda casi nunca encuentra**. Está
probado en el NAS que qBittorrent recibe, baja (1.5 MB/s), informa progreso y guarda donde el
vigilante mira. Lo que falla es el paso anterior: el botón ⬇ de Faltantes hace **una sola consulta
en formato `7x06`**, sin el título original, y con eso 4 de 4 series reales dan **0 opciones**; con
las consultas ampliadas las mismas fuentes devuelven 108. Detalle medido y plan revisado abajo, y en
`BITACORA.md` (sesión 2026-12-04).

## Auditoría 2026-12-04: qué se probó y qué salió

Todo contra la app viva (`:8678`) y el motor real (`:8085`), con Dota cerrado.

**Funciona (medido):**
- Motor qBittorrent 5.3.1, categoría `nas-organizer`, `save_path=/volume1/descargas` (la misma
  carpeta que vigila la app). Un envío real bajó a 1.5 MB/s.
- Envío desde la app: resuelve el `.torrent` de EliteTorrent (base64 ×4 + rot13) y qBittorrent lo
  acepta. Las cinco descargas de la lista las mandó la app.
- Búsqueda libre (`kind=any`): 40 opciones en 4.8 s (TPB, con semillas).
- Panel con fichas, filtros (audio, calidad, fuente, orden) y botón ⬇ en Faltantes, Deseos,
  tarjetas y «por mejorar».
- Aviso al llegar algo a la bandeja: `notify` (ntfy/Discord/Telegram) se dispara desde `watcher`.
- Las cuatro fuentes responden hoy desde el NAS.

**No funciona (causa medida, no supuesta):**
1. **Consultas**: `build_queries` arma una sola forma, `Título 7x06`. TPB/Nyaa piden `S07E06`;
   los sitios hispanos a veces piden `Temporada N` o el título original. Prueba: Big Bang T7E6 con
   la consulta actual → 0; con local+original × (`7x06`, `S07E06`, `Temporada 7`) → **108 opciones**
   (La Niñera, 22). Es el bug que deja el botón ⬇ de adorno.
2. **Título original vacío**: la app solo probó el título traducido en las 4 series (la caché de
   TMDB no trae `original_title` o no se pobló). Sin él no se encuentra nada en fuentes en inglés.
3. **Caché de vacíos**: `_remember` guarda el `0` 10 minutos. Una búsqueda posterior respondió en
   0.1 s porque el fallo de la anterior seguía cacheado.
4. **Paquetes de temporada sin control**: `_episode_matches` acepta cualquier nombre sin número,
   así que «The Big Bang Theory 3 Temporada» entra como opción para T7E6; y el nombre no se parsea
   (`season=None`). Faltan las etiquetas «cubre N de los que te faltan».
5. **Sin tope de peso, sin semillas mínimas, sin descartar `sample`** al buscar (solo se ordena).
6. **Sin lote**: es capítulo por capítulo.
7. **Sin DDL**: no hay buscador de enlaces directos; JDownloader solo por `.crawljob` y
   `/descargas/detectar` devolvió `[]` (no encuentra su carpeta vigilada; puede que ya no esté).
8. **Imagen vieja en el NAS**: no trae `swarm`/`trackers`/cola ni el botón «Quitar la cola».
9. **Dota**: no hay límite ni pausa automática al abrir el juego.
10. **Sin login** (riesgo ya conocido).

## Estado al 2026-12-04 (tarde): fases A-D implementadas y probadas

Con la app nueva corriendo en el PC contra el qBittorrent real del NAS:

| Fase | Estado | Prueba |
|---|---|---|
| A | **hecha** | Big Bang T7E6: 31 opciones (antes 0); Sobrenatural 22; La Niñera 5; El Chavo: paquete que cubre 6; envio real a 1.1 MB/s |
| B | **hecha** | «Bajar los N» por temporada, sin repetir lo que va ni un «no encontrado» de <7 dias |
| C | **hecha (falta elegir fuentes)** | Prowlarr listo (URL+key, vacio = no se usa); descarga directa http con reanudacion, probada; «pegar enlace» en Descargas |
| D | **hecha** | Dota: pausa y reanuda (probado simulando partida); vale para varias maquinas; login opcional |

Falta el paso manual: reconstruir la imagen en el NAS (Container Manager → Detener →
Limpiar → borrar imagen → Construir). Y decidir la Fase C de verdad: Prowlarr
(contenedor) o raspar 2-3 sitios hispanos, que es lo que falta para series viejas
españolas que no están en las cuatro fuentes públicas.

## Plan revisado (por clases, en orden de lo que desbloquea)

**Fase A — que encuentre (sin esto no hay nada que descargar).**
- A1. Consultas por clase: cada título (local, original, y variante corta sin artículos) × formato
  (`7x06`, `S07E06`, `Temporada N`, `Season N`), en paralelo, deduplicadas por infoHash/página.
  Como máximo 6-8 consultas; la variante corta solo si las anteriores dan 0.
- A2. Poblar `original_title` en la caché de TMDB (revisar la ingesta; si falta, completarla).
- A3. No cachear resultados vacíos (TTL 60 s) y cachear por fuente.
- A4. Reconocer paquete de temporada (`Temporada N`, `Season N`, `Completa`, `S01` suelto) y
  etiquetarlo: «cubre 2 de los que te faltan (y repite 20)». Descartar paquetes de otra temporada.
- A5. Semillas mínimas, tope de peso y `junk_patterns` (`sample`, `trailer`) al filtrar. Marcar
  «sin semillas» en vez de ocultar.
- A6. Cuando no haya nada, decirlo con nombres: «EliteTorrent no lo tiene; TPB tiene la temporada 7».

**Fase B — bajar de a muchos.** Lote por serie/temporada (1-2 a la vez, sin repetir lo que ya está
en curso), reintento, «no encontrado» con fecha (`recheck_days`), contador en la pestaña Descargas
y aviso al terminar (no solo al llegar a la bandeja).

**Fase C — de donde sea.** Elegir una vía para más fuentes: Prowlarr (un contenedor, Torznab,
indexadores) o raspar 2-3 sitios hispanos (MejorTorrent, DonTorrent, TodoTorrents). DDL: confirmar
si JDownloader sigue en el NAS; si no, descarga directa http desde la app. Y «pegar enlace»
(magnet/http) en Faltantes y Deseos, que quedó de la Fase 1 original.

**Fase D — convivencia.** Límite/pausa automática mientras `dota2.exe` esté abierto (el PC ya lo
detecta) y login para que no cualquiera mande descargas.

**Antes de publicar**: correr `tests/test_reconocimiento.py` y reconstruir la imagen
(Detener → Limpiar → borrar imagen → Construir). Cada caso real que falle se agrega como prueba:
`[1080p Latino]` gana, `S07E06` encuentra lo que `7x06` no, el paquete de otra temporada no cuela,
el vacío no se cachea 10 min.

## En simple (lo que se ve en pantalla)

Hoy, en **Faltantes**, de una serie solo se lee un texto: «T1: te faltan 19-22», y un botón
para copiar el nombre. Después de esto:

```
Supernatural  (faltan 4)
  T1  [19 ⬇]  [20 ⬇]  [21 ⬇]  [22 ⬇]        ← un ⬇ por capítulo que falta
  ⬇ Bajar los 4 que faltan
```

Le da al ⬇ y **la app hace sola** lo demás: busca en latino, toma la mejor calidad (1080p),
la manda al JDownloader y muestra «bajando 45 %». Cuando termina, cae en la bandeja como
cualquier descarga y un clic lo mueve a Jellyfin. **No hay nada que configurar.** Si no
encuentra nada en latino, el capítulo queda marcado «no encontrado» y se puede reintentar.

## Pedido

«Quería agregar la posibilidad de descargar los faltantes directamente desde aquí, desde este
que tenemos… obviamente en latino y la calidad que me convenga. Planifiquemos antes de hacer algo.»

Hoy la página **Faltantes** (`app/templates/missing.html`) solo deja *copiar el nombre* y salir a
buscar a mano. La idea: botón **⬇ Descargar** en cada faltante, que busque, muestre opciones en
latino con la calidad pedida, y mande la elegida al JDownloader del NAS. El resto del camino ya
existe: JDownloader deja el archivo en `/volume1/homes/rnd261190/jdownloader`, el vigilante lo
identifica, la bandeja lo muestra y un clic lo mueve a Jellyfin. **El círculo se cierra solo: al
moverlo, el episodio desaparece de Faltantes.**

## Lo que ya tenemos (no se rehace)

- `catalog.series_episode_detail(tmdb_id)`: la lista exacta de episodios que faltan por temporada
  (`owned`, `unaired`, `extra`). Es la que arma la vista de una serie.
- `catalog.build_missing()`: películas de sagas que faltan, episodios, «por mejorar», estrenos.
- `episodes.py`: cuenta faltantes por número (no lo borrado, no lo no estrenado).
- `watcher.py` + `identify.py`: ya entiende **carpetas de paquete** (temporada completa bajada
  como carpeta) y subtítulos; `duplicates.py` resuelve lo que venga repetido.
- `db.py`: tablas + migraciones por `ALTER TABLE` (así entra la tabla nueva).
- Turno de tareas pesadas y estado en `/api/status` (para el avance en vivo).

## Cómo funcionaría (una sola tubería)

```
Faltantes / Deseos / Por mejorar
        │  ⬇ Descargar (pido calidad + audio, con valores por defecto)
        ▼
app/sources.py   busca ─┬─ Prowlarr/Jackett (Torznab)  ← recomendado
        │               └─ enlace/magnet pegado a mano ← siempre disponible
        ▼
app/releases.py  normaliza y ordena: título, calidad, audio, tamaño, seeders,
        │        si es episodio suelto o paquete de temporada
        ▼
app/jd.py        MyJDownloader: addLinks + carpeta destino + límite de velocidad
        ▼
JDownloader (NAS) → carpeta de descargas → vigilante (ya existe) → bandeja → mover
        ▼
Faltantes se recalcula y el episodio ya no aparece
```

### Reglas de elección (lo que él pidió: latino y la calidad que le convenga)

- **Audio:** `Latino` > `Dual Latino` > `Español/Castellano` (solo si se permite) >
  `Subtitulado`. Se detecta en el nombre del release (es la única fuente disponible).
- **Calidad:** objetivo por defecto **1080p**; opciones «la mejor», «720p ligera», «sin importar».
  4K solo si se pide (pesa y sus televisores/cliente pueden no moverlo).
- **Tope de peso** configurable (por episodio y por película) para no llenar el NAS de 15 GB.
- **Seeders mínimos**; descartar `sample`, `trailer`, packs de música o de otra temporada.
- **Paquete de temporada**: si el hueco son 4 de 10 capítulos, un `T01 1080p Latino` que trae la
  temporada completa es la opción real (en latino es lo más común). Se ofrece como una opción más,
  marcada «cubre 4 que te faltan (y 6 que ya tienes)»; los repetidos quedan para el borrado de
  duplicados que ya existe.
- Antes de enviar se **recalcula lo que falta en disco**: si ya lo tienes, no se baja dos veces.

### Lo que ve Ronald

1. En **Faltantes**, cada serie: `⬇ Bajar los N que faltan` y, desplegable, episodio por episodio
   (`T1 E19`, `T1 E20`…) cada uno con su ⬇. Películas de sagas y Deseos: el mismo botón.
2. Al pulsar: una ventanita con **calidad** y **audio** (recordando la última elección) → «Buscar».
3. Lista de candidatos: título, calidad, audio, tamaño, sitio, seeders, y «⬇ Descargar» /
   «🌐 Ver en el sitio» / «✍️ Pegar otro enlace».
4. Panel **Descargas** (arriba de Faltantes, mismo estilo de los banners actuales): qué se está
   bajando, %, velocidad, y «✕ Cancelar». Al terminar: «ya está en la bandeja para revisar».
5. Si no hay nada: «Sin resultados» con fecha, para no repetir la búsqueda cada rato.

## Cambios por archivo

| Archivo | Cambio |
|---|---|
| `app/db.py` | tabla `descargas` + `wishlist_dl` no hace falta: la llave es `kind:tmdb:se:ep`. Estados: `buscando, sin_resultado, enviado, bajando, listo, error, cancelado`. |
| `app/sources.py` (nuevo) | backend `torznab` (Prowlarr/Jackett) y backend `manual`; devuelven una lista normalizada. |
| `app/releases.py` (nuevo) | parseo del nombre del release (calidad/audio/tamaño/idioma), filtro y orden por preferencias; arma las consultas (`Serie S01E19`, `Serie T01 Temporada 1`). |
| `app/jd.py` (nuevo) | cliente mínimo de MyJDownloader (~150 líneas: `connect`, `addLinks`, `queryLinks`, `removeLinks`, límite de velocidad). |
| `app/main.py` | rutas `/descargar/buscar`, `/descargar/enviar`, `/descargar/cancelar`, `/descargas` y el estado en `/api/status`. |
| `app/templates/missing.html` | botones, ventanita de calidad/audio, panel de descargas. |
| `app/templates/base.html` | contador de descargas activas en la pestaña. |
| `app/config.py` | `jd_email`, `jd_password`, `jd_device`, `jd_speed_limit`, `torznab_url`, `torznab_key`, `pref_audio`, `pref_quality`, `max_gb_episode`, `max_gb_movie`, `min_seeders`, `recheck_days`. |
| `tests/test_reconocimiento.py` | casos nuevos (ver abajo). |

## Fases

**Fase 1 — mandar a JDownloader (sin buscador).** Tabla, `jd.py`, `sources.manual`, botón
«Pegar enlace» en Faltantes/Deseos, panel de descargas con progreso y cancelar.
Ya sirve solo: pega el enlace que hoy copiaría a mano y la app lo baja y lo organiza.
Control: pegar un enlace cualquiera y verlo aparecer en la bandeja y moverse.

**Fase 2 — buscar y elegir (Prowlarr).** `sources.torznab` + `releases.py` + ventanita de
calidad/audio + lista de candidatos + «sin resultados» con fecha.
Control: Supernatural T1 E19–E22 (faltantes reales) → opciones en latino, bajar una, verla llegar.

**Fase 3 — lotes.** «Bajar los N que faltan» de una serie o de una temporada, en cola
(1–2 a la vez), con resumen de avance y sin bajar lo que ya está en curso.

**Fase 4 — comodidades.** Películas de sagas y Deseos con el mismo flujo; reintentos;
aviso por ntfy/Discord cuando termina una descarga; límite de velocidad (para no subir el ping del
Dota 2); «bajar también lo que tengo para mejorar» (sección 🔄).

## Pruebas que deben pasar antes de publicar

En `tests/test_reconocimiento.py` (corre en GitHub antes de construir la imagen):
- `releases.pick`: `[1080p Latino]` gana a `[720p Castellano]`; respeta el tope de peso;
  `[2160p]` no se elige si no se pidió; `sample`/`subtitulado` se descartan.
- Consultas: `Serie (Año) S01E19` y paquete `Serie T01 1080p Latino`.
- «Sin resultados» no se re-consulta antes de `recheck_days`.
- `jd`: el mismo `addLinks` para magnet y para URL http; el destino es la carpeta de descargas.
- Paquete de temporada: la app ya lo reconoce como serie (caso existente, se amplía).

## Riesgos y trampas

- **Prowlarr + Cloudflare:** varios buscadores en español piden FlareSolverr. Si un sitio falla,
  los demás siguen; el error se muestra por candidato, no rompe el botón.
- **Latino ausente:** puede que solo haya «Dual» o «Castellano». La lista lo dice claro y él elige.
- **Sin login (limitación ya conocida):** cualquiera en Tailscale podría mandar descargas.
  Se resuelve cuando se haga la autenticación (§8 E de `BITACORA.md`).
- **Dota 2:** la descarga corre en el NAS, no en el PC, pero satura la red. Límite de velocidad
  configurable (Fase 4) y «pausar descargas» a mano desde el panel.
- **Claves:** `jd_password` y `torznab_key` viven en la BD (`/data/nas.db`), nunca en el repo.
- **MyJDownloader** puede pedir captcha/2FA al conectar desde un sitio nuevo: si pasa, se abre la
  sesión desde el navegador una vez y la app reusa el token (se guarda en la BD).

## Publicación

Una sola actualización por el método de 4 pasos (`BITACORA.md` §5) cuando las fases 1 y 2 estén
probadas en local. Se avisa aquí y se actualiza `BITACORA.md` al terminar.

## Reparto del trabajo

Según `CLAUDE.md`: lectura/escritura de más de ~100 líneas en `app/` → **agy** sobre una copia, con
`tests/test_reconocimiento.py` como control; Claude decide, revisa el diff y prueba. Revisar páginas
de buscadores a mano → subagente haiku.
