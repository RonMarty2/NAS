# Plan: bajar los faltantes desde la propia app

Estado: **fases 1 y 2 hechas** (2026-12-02): buscar en EliteTorrent, elegir opción y enviar a
descargar (JDownloader por carpeta vigilada, o qBittorrent). Falta que Ronald configure la carpeta
o su cliente y probar con un capítulo real en el NAS; después, progreso en el panel y el mismo
botón en películas de sagas y Deseos. Resultado en `BITACORA.md`.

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
