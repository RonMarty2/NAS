# 📓 BITÁCORA — NAS Organizer

> Documento de continuidad del proyecto. Léelo completo antes de retomar el trabajo
> (con cualquier IA o desarrollador). Mantenlo actualizado al final de cada sesión.
>
> **Última actualización:** 2026-12-02
>
> ⚠️ **RAMA ACTIVA: `main`** (no `claude/exciting-einstein-BexEa`). Ver §4 y §11.

---

## 1. Qué es y por qué existe

**Problema original del usuario:** descarga vídeos con **MyJDownloader** (Docker en su NAS
Synology) a una carpeta con nombres arbitrarios y sin metadatos. Luego, manualmente, tiene
que mover cada archivo a las carpetas ordenadas que lee **Jellyfin** (Películas, Series,
Música), renombrarlo y buscarle metadatos. Tedioso y propenso a errores.

**Solución (este proyecto):** una app web propia, **semi-automática**, que vigila la carpeta
de descargas, identifica cada archivo (película / serie / música), propone metadatos + póster,
y deja que el usuario, con **un clic**, lo renombre y lo mueva a la carpeta correcta de
Jellyfin (eligiendo él la carpeta), refrescando Jellyfin después.

**Filosofía:** sencillez para un usuario **no técnico** y latino. UI en español. El usuario
decide; la app sugiere y ejecuta.

---

## 2. Estado actual (qué funciona) ✅

- Vigila la carpeta de descargas (sondeo cada 30 s + botón "Buscar ahora").
- Identifica tipo y datos con **guessit** (nombre) + **TheMovieDB** (vídeo) + **mutagen /
  MusicBrainz** (música).
- **Bandeja de revisión** con pestañas: Películas · Series · Música · Historial · Ajustes.
- Por cada descarga: póster + título + descripción (en **es-MX**), y botones
  Confirmar / Editar-buscar / Cambiar tipo / Omitir / Eliminar.
- **Navegador de carpetas tipo árbol** para elegir el destino (entrar/salir, crear subcarpeta)
  con **vista previa** de la ruta final.
- **Movimiento en segundo plano** (no congela la web) + **instantáneo** (montaje único de
  `/volume1`, sin copiar) + **comparación de versiones** cuando el destino ya existe.
- Arrastra **subtítulos** junto al vídeo.
- **Refresco de Jellyfin** incremental tras mover + botón "Actualizar todo".
- **PWA instalable** (icono propio, pantalla completa).
- **SQLite en modo WAL** (la web va fluida aunque el vigilante escriba).
- Re-búsqueda automática de metadatos para pendientes al poner la API key
  (con tope de **3 intentos** por item para no machacar TMDB; se reinicia al guardar Ajustes).
- **Series agrupadas**: una tarjeta por serie (no una por episodio), expandible, con
  **mover en bloque** ("Confirmar y mover los N") y verificación nombre→nombre final.
- **Detección de duplicados** entre pendientes (mismo destino + tamaño + **SHA-256**):
  comparación lado a lado, borrado individual y **en lote** (por serie y **global** en Ajustes),
  conservando siempre una copia legible. Verifica SHA antes de borrar (no corrompe).
- **Datos del archivo** (peso, calidad/resolución, códec, idioma, duración) desde el nombre
  y, si se activa, **ffprobe** (`app/filemeta.py`). Avisos si el destino ya existe (`targets.py`).
- **Notificaciones** al llegar descargas (ntfy / Discord / Telegram) — `app/notify.py`.
- **`.nfo` + póster local** al mover (`organizer.write_metadata`): Jellyfin matchea exacto.
- **Móvil**: responsivo (episodios en bloques, botones grandes), **contadores por pestaña**,
  y la auto-recarga conserva scroll + episodios abiertos (no "salta").
- **Despliegue:** imagen Docker construida sola en **GitHub Actions → GHCR (pública)**,
  corriendo en **Synology Container Manager**. La imagen trae **ffmpeg** (ffprobe).

---

## 3. Arquitectura y archivos clave

- **Backend:** FastAPI (`app/main.py`, 250 líneas) — rutas web + API.
- **Frontend:** Jinja2 + **JS vanilla** (sin build, sin CDN). Plantillas en `app/templates/`.
- **BD:** SQLite con `sqlite3` directo (`app/db.py`), modo WAL. Tabla `items` + `settings`.
- **Config:** `app/config.py` — env vars como defaults, la BD (pestaña Ajustes) tiene prioridad.

| Archivo | Responsabilidad |
|---|---|
| `app/main.py` | Rutas FastAPI (tabs, confirm, scan, settings, api/folders, sw.js). Movimiento en hilo de fondo. |
| `app/watcher.py` | Vigila descargas, identifica y enriquece. `scan_once`, `reenrich_pending`, `_loop`. |
| `app/identify.py` | guessit → tipo (movie/series/music) + título/año/temporada/episodio. |
| `app/metadata/tmdb.py` | Búsqueda en TheMovieDB (v3 api_key). `search`, `best_match`. |
| `app/metadata/music.py` | Etiquetas con mutagen + respaldo MusicBrainz. |
| `app/organizer.py` | `build_dest`/`leaf_path` (estructura Jellyfin) + `move_item` + `unique_path`. |
| `app/folders.py` | Navegador de carpetas seguro dentro de las raíces. `browse`, `ensure_folder`, `within_roots`. |
| `app/jellyfin.py` | Refresco incremental / completo vía API. |
| `app/db.py` | Acceso SQLite (WAL), migraciones por `ALTER TABLE`, `reset_processing`, `pending_counts`, `reset_match_attempts`. |
| `app/duplicates.py` | Duplicados: `analyze`, `comparison_groups`, `delete_exact_duplicate` (1), `delete_all_exact_duplicates` (lote). SHA-256 + verificación de superviviente. |
| `app/filemeta.py` | Datos del archivo (nombre + ffprobe opcional): calidad, idioma, códec, duración, `media_is_readable`. |
| `app/targets.py` | Comprueba si el destino ya existe / tiene medios (avisos antes de mover). |
| `app/notify.py` | Notificaciones ntfy / Discord / Telegram (mejor esfuerzo). |
| `app/templates/series.html` | Vista de Series agrupada + comparación de duplicados + dedup en lote. |

**Estructura destino (convención Jellyfin):**
- Películas: `…/Título (Año)/Título (Año).ext`
- Series: `…/Título/Season 01/Título S01E02.ext`
- Música: `…/Artista/Álbum/01 - Canción.ext`

**Esquema BD `items` (campos relevantes):** `original_path` (UNIQUE), `filename`, `media_type`
(movie|series|music|unknown), `status` (pending|processing|done|skipped|error),
`detected_title/year`, `season`, `episode`, `tmdb_id`, `chosen_title/year`, `poster_url`,
`overview`, `artist`, `album`, `track_no`, `dest_folder`, `dest_path`, `error`. Migraciones:
columnas añadidas con `ALTER TABLE` desde `_MIGRATIONS` en `db.py`.

---

## 4. Entorno real del usuario (para retomar)

- **NAS:** Synology, volumen `/volume1`. Repo desplegado en `/volume1/docker/nas-organizer/`.
- **Descargas (JDownloader):** `/volume1/homes/rnd261190/jdownloader`
- **Biblioteca vídeo:** `/volume1/video` (subcarpetas `peliculas`, `series`, y más que añade).
- **Biblioteca música:** `/volume1/music`
- **Puerto de la app:** `8678`. **Jellyfin:** `8096`.
- **Acceso:** IP local (misma red) o **Tailscale** (fuera de casa; la 100.x es del NAS, NO del PC).
  También DSM por QuickConnect (`ronyrnd`).
- **Idioma metadatos:** `es-MX`.
- **Repo GitHub:** `RonMarty2/NAS` (**público**). **RAMA ACTIVA = `main`** (es la que el
  usuario tiene desplegada). La rama `claude/exciting-einstein-BexEa` quedó **obsoleta** (ver §11).
- **Imagen:** `ghcr.io/ronmarty2/nas-organizer:latest` (**paquete público**).
- **Secretos (NO versionados):** API key TMDB y API key/URL Jellyfin → se ponen en **Ajustes**
  (se guardan en la BD `/data/nas.db`). El repo es público: **nunca** commitear claves.

---

## 5. Despliegue y actualización (Synology) — TRAMPAS APRENDIDAS

- El proyecto usa **imagen** (no build). Para crearlo: Container Manager → Proyecto → Crear →
  apuntar a la carpeta con `docker-compose.yml` → pega el compose si hace falta → Listo.
- **Carpeta `data/`** debe existir junto al compose (el bind mount `./data:/data` falla si no).
  Por eso se versiona `data/.gitkeep`.
- **Actualizar a la última versión** (proyecto por imagen):
  1. Acción → **Detener** (solo apaga; el contenedor SIGUE existiendo).
  2. Acción → **Limpiar** (esto SÍ borra el contenedor; necesario para liberar la imagen).
  3. Menú **Imagen** → borrar `ghcr.io/ronmarty2/nas-organizer` (ya "Sin usar").
  4. Acción → **Construir** (¡no "Iniciar"! "Iniciar" falla con *no container found* tras Limpiar).
  - ⚠️ **`pull_policy` NO sirve en Synology** (Container Manager lo rechaza: "Additional
    property is not allowed"). Se quitó del compose. La actualización es **siempre** el
    método de 4 pasos de arriba (Detener → Limpiar → borrar imagen → Construir).
- **Gotchas Synology:**
  - No existe botón "Reconstruir" en proyectos por imagen.
  - "Detener" ≠ quitar contenedor; usar "Limpiar" para liberar la imagen.
  - "Iniciar" solo enciende un contenedor existente; "Construir" lo crea (= `compose up`).
  - No hay paquete "Text Editor" por defecto (instalar desde Centro de paquetes para editar).
  - Acceso por puntos, no guiones: `192.168.100.178:8678` (no `192-168-...`).
  - **IP Tailscale del NAS:** `100.112.204.87` (la app en `:8678`, el DSM en `:5000`).
- **⚠️ EL ENTORNO DE TRABAJO SE REVIERTE SOLO:** varias veces la copia LOCAL volvió a un commit
  viejo (re-clonado del contenedor). El **remoto siempre tuvo lo bueno**. **Al iniciar sesión,
  SIEMPRE:** `git fetch origin "+refs/heads/*:refs/remotes/origin/*"` y comparar `git log` local
  vs `origin/main`; si difiere, `git reset --hard origin/main`. No fíes del estado local.
- **PWA / "instalar app" en Android:** solo con **HTTPS**. Con `http://` Chrome NO instala
  (solo "Agregar a pantalla principal", que abre como página). "No abre" suele ser **Tailscale
  apagado** o entrar al `:5000` en vez del `:8678`. Solución nativa = **Tailscale Serve** (§8 H).

---

## 6. Decisiones tomadas (y por qué)

- **App propia** en vez de FileBot/*arr: el usuario quería UI simple "revisar y aprobar";
  FileBot le resultó confuso; *arr no se integra con JDownloader.
- **El usuario elige la carpeta** (árbol) en vez de auto-decidir: tiene muchas carpetas y
  añade más; quería control.
- **Montar `/volume1` entero**: hace los movimientos instantáneos (mismo dispositivo = rename)
  y las rutas coinciden con las del NAS (menos confusión).
- **Imagen en GHCR + Actions**: actualización sin re-descargar ZIP ni SSH (repo privado→ZIP era
  tedioso; se hizo público para simplificar).
- **WAL + hilos de fondo**: la app se colgaba/iba lenta con movimientos grandes y escrituras.
- **PWA sin service worker en http**: se registra solo en contexto seguro; instalación por
  "Añadir a pantalla de inicio".

---

## 7. Problemas conocidos / limitaciones ⚠️

1. **Sin autenticación** — cualquiera en la red/Tailscale puede mover/borrar archivos. **(LO MÁS
   IMPORTANTE PENDIENTE.)**
2. **Solo HTTP** — sin cifrado; instalación PWA nativa limitada en Android (necesita Tailscale Serve).
3. **Extras se cuelan** (`T01 - Extra …`) y se marcan como "posible duplicado" del peli (el SHA
   evita borrarlos, pero confunde). El filtro de basura por nombre sí quita sample/crack/etc.
4. **Música** es "mejor esfuerzo": no escribe etiquetas/portada, matching MusicBrainz débil.
5. **Jellyfin muestra en SU idioma**, no en el de la app; hay que configurarlo en Jellyfin
   (mitigado al escribir `.nfo` con tmdbid, pero el idioma de la UI de Jellyfin manda).
6. **Sin tests** (CI solo construye la imagen).
7. **Sin "deshacer"** un movimiento. **Historial sin paginar** (crece sin límite).
8. **Sin detección de duplicados ya en la biblioteca** (solo entre pendientes). `targets.py` avisa
   si el destino existe, pero no compara contenido contra lo ya movido.
9. **Claves en texto plano** en la BD; **sin CSRF** (combinado con sin-login, una web podría
   disparar borrados). Riesgo bajo en uso personal.
10. **`ffprobe` desactivado por defecto** (`probe_media_info=false`): la calidad/idioma salen
    solo del nombre salvo que se active en Ajustes.

> **RESUELTO desde la última bitácora:** detección/borrado de duplicados (SHA-256, individual +
> lote + global), datos del archivo (peso/calidad/idioma/duración + ffprobe), `.nfo`+póster,
> notificaciones, agrupar series + mover en bloque, leetspeak, filtro de basura, vista móvil +
> contadores, y bugs (recarga infinita, cambiar-tipo re-identifica, throttle TMDB, scan vuelve a
> la pestaña).

---

## 8. ROADMAP de mejoras (priorizado)

**Ya HECHO:** A filtro de basura · B leetspeak · C notificaciones · D `.nfo`+póster ·
F/G series agrupadas + mover en bloque · J(parcial) duplicados entre pendientes (SHA-256,
individual+lote+global) · datos del archivo + ffprobe · vista móvil + contadores · varios bugs.

### 🔴 Alta prioridad (lo siguiente)
- **E. Autenticación simple** (contraseña/PIN) — **lo más importante pendiente** (acceso remoto
  por Tailscale sin login = cualquiera borra archivos).
- **H. HTTPS con Tailscale Serve** — cifrado + PWA nativa. Plan sin SSH: **Programador de tareas**
  del Synology corriendo `tailscale serve --bg 8678` (binario en `/var/packages/Tailscale/target/bin/`).
  Antes: activar MagicDNS + HTTPS Certificates en el admin de Tailscale.

### 🟡 Media prioridad
- **K. Deshacer último movimiento** + **paginar/limpiar el Historial** (crece sin fin).
- **Selección múltiple (casillas)** para confirmar/omitir un subconjunto.
- **Aviso de espacio en disco** antes de mover.
- **I. Mejorar Música:** portada, escribir etiquetas, mejor matching.
- **J2. Duplicados contra la biblioteca ya movida** (no solo pendientes).
- **L. Idioma con fallback** (es-MX → es → en) cuando no hay match en latino.
- **Optimizar:** cachear inspección de destino (hoy hace `os.listdir` por item en cada render);
  recarga parcial AJAX en vez de meta-refresh completo cada 6 s.

### 🟢 Baja prioridad / futuro
- **M. Tests automatizados** + CI. · **N. Limpiar carpetas vacías** tras mover.
- **O. Estadísticas** · **P. Película sin subcarpeta** · **Q. Sonarr/Radarr/Trakt** ·
  **R. Reintentar items con error**.

---

## 9. Cómo retomar (desarrollo local)

```bash
pip install -r requirements.txt
export NAS_DB_PATH=/tmp/nas.db NAS_DOWNLOADS_DIR=/ruta/descargas \
       NAS_LIBRARY_ROOTS=/ruta/video,/ruta/music
uvicorn app.main:app --reload --port 8678
# Abrir http://localhost:8678
```

- **Probar lógica** sin red: crear archivos de prueba en la carpeta de descargas y llamar a
  `watcher.scan_once()`; ver `app/organizer.py` para rutas destino.
- **CI/imagen:** cualquier push a la rama dispara `.github/workflows/docker.yml` →
  reconstruye `ghcr.io/ronmarty2/nas-organizer:latest`.
- **Convención de trabajo:** ramas de desarrollo según indique el usuario; commits descriptivos
  en español; no commitear secretos (repo público).

---

## 10. Registro de sesiones

### Sesión 1 — 2026-06-08 (creación completa)
Construido de cero hasta producción funcionando en el NAS del usuario:
app base → música → selector de carpeta → imagen automática (GHCR) → PWA → arreglos de
fluidez (WAL, fondo) → es-MX → protección anti-sobrescritura. Desplegado y verificado:
mueve "Striptease (1996)" y "Alerta Extinción (2026)" correctamente con póster en latino.
Pendiente: conectar Jellyfin (URL+API key), y elegir mejoras del roadmap (§8).

### Sesión 2 — 2026-06-08 (mejoras del roadmap A–D)
- Implementadas y verificadas: **A** filtro de basura (`junk_patterns`/`_is_junk`),
  **B** leetspeak (`tmdb._deleet`), **C** notificaciones (`app/notify.py`: ntfy/Discord/Telegram
  + botón de prueba), **D** `.nfo` + póster local (`organizer.write_metadata`).
- Nota operativa: el repo **local** se había revertido a `cdd01cb`; se recuperó todo con
  `git reset --hard origin/<rama>` (el remoto tenía todo). **Siempre** verificar
  `git log` vs `origin/` al iniciar sesión por si el contenedor se re-clonó atrás.
- Config nueva: `junk_patterns`, `app_url`, `ntfy_server/topic`, `discord_webhook`,
  `telegram_token/chat_id` (todo editable en Ajustes).

### Sesión 3 — 2026-06-09 (consolidación de ramas + auditoría)
- **Dos sesiones de Claude en paralelo** trabajaron el proyecto: una en `claude/exciting-einstein-BexEa`
  (esta bitácora, vista móvil, chips) y otra en **`main`** (duplicados SHA-256, `filemeta.py`,
  `targets.py`, comparación de duplicados). Ambas construían `:latest` → se pisaban. **El usuario
  decidió quedarse con `main`** (lo que ya usaba). Mis funciones de la otra rama estaban cubiertas
  por `main` a su manera, así que **no se perdió nada importante**. Ver §11.
- Sobre `main` se añadió: **borrado de duplicados en lote** (por serie) y **global** (Ajustes),
  ambos con verificación SHA-256 (`duplicates.delete_all_exact_duplicates`).
- **Auditoría** completa → se arreglaron bugs (recarga infinita tras dedup, "cambiar tipo"
  re-identifica, throttle de TMDB con `match_attempts`, "Buscar ahora" vuelve a la pestaña),
  se mejoró **móvil** (responsivo + contadores por pestaña + sin saltos al recargar), y se
  instaló **ffmpeg** con interruptor de "análisis profundo" en Ajustes.
- Commits en `main`: `…→ 68379bb → bac470c → 969ae27 → 36fd4e9 → e734042`.

> **Próximo paso sugerido:** **E. Autenticación** (contraseña/login), que el usuario aún no pidió
> pero es lo más importante de seguridad; luego HTTPS Tailscale, deshacer, paginar historial.
> Recordar al usuario: para ver lo nuevo debe **actualizar** el contenedor con el método de 4
> pasos de §5 (Detener → Limpiar → borrar imagen → Construir; `pull_policy` NO sirve en Synology).

---

## 11. Historia de las ramas (IMPORTANTE para no confundirse)

- El proyecto empezó en `claude/exciting-einstein-BexEa`. En cierto punto **otra sesión de Claude**
  empezó a trabajar en `main` y avanzó la parte de **duplicados y datos de archivo**.
- El workflow construye `:latest` desde `main` **y** desde `claude/**`, así que las dos ramas se
  pisaban la imagen desplegada (de ahí la sensación de "la app cambia sola de versión").
- **Decisión (sesión 3):** la rama **`main` es la oficial**. Ahí está todo: lo de la otra sesión
  (duplicados, `filemeta`, `targets`) **y** lo de esta (notificaciones, `.nfo`, series agrupadas,
  móvil, bugs, ffmpeg). `claude/exciting-einstein-BexEa` quedó **obsoleta** (no desarrollar ahí).
- **Punto de separación** de las ramas: commit `aa01b44`. Todo lo anterior es común.
- **Recomendación:** trabajar **solo en `main`** y mantener **una sola sesión** a la vez para no
  repetir el conflicto. Si hace falta, considerar borrar la rama vieja en GitHub.
### Sesión 4 — 2026-06-09 (mejor feedback al borrar duplicados)
- Se mejoró la UX de **borrado de duplicados** para que no parezca que "no pasa nada":
  el botón ahora se desactiva al confirmar, el estado de limpieza se muestra junto al bloque
  donde está el usuario y la página se refresca sola mientras corre la verificación.
- La limpieza sigue siendo la misma de siempre: **SHA-256**, conserva una copia legible y
  no toca archivos que no sean idénticos.
- Se mantuvo la información de estado unos segundos al terminar para que el usuario vea
  claramente que la acción sí se ejecutó.
### Sesión 5 — 2026-06-09 (progreso visible para borrado en masa)
- Se añadió **progreso real** al borrado en lote de duplicados: contador de archivos revisados,
  grupos procesados, archivos borrados y el archivo/grupo actual que se está calculando.
- La limpieza masiva ahora **recalcula SHA-256 de verdad** durante el proceso, para no depender
  de hashes viejos y mantener la verificación segura.
- Si algo falla, el banner ya no se queda mudo: muestra el **último error**, cuántos fallos hubo
  y cuántos grupos se omitieron por seguridad.

### Sesión 6 — 2026-06-09 (huérfanos y falsos duplicados)
- Se corrigió el caso en que la app seguía marcando como duplicado algo que ya no existía en disco.
- La detección de duplicados ahora **ignora archivos pendientes que ya no existen** y el escaneo
  limpia registros huérfanos antes de seguir.
- Resultado: si borras un archivo fuera de la app, en el siguiente escaneo ya no debería seguir
  apareciendo como duplicado.

### Sesión 7 — 2026-06-09 (tareas en segundo plano y continuidad)
- Se dejó documentado que las tareas largas de la app corren en el **servidor del NAS** (hilos en
  segundo plano), no dependen de que la pestaña siga abierta.
- Si el usuario cierra la página en PC o celular, el movimiento, el borrado masivo o la
  verificación de duplicados **siguen ejecutándose** mientras el contenedor siga vivo.
- Al reabrir la app, la interfaz vuelve a leer el estado guardado en la BD y muestra el progreso o
  el último resultado disponible.
- Si se reinicia o detiene el contenedor, esas tareas en curso sí se interrumpen y pueden quedar
  marcadas como pendientes para revisarlas de nuevo.

### Sesión 8 — 2026-06-09 (carátulas de música)
- Se agregó soporte de **carátula para música** en la vista de pendientes.
- La app intenta primero la portada embebida o una imagen de carpeta cercana; si no hay, prueba
  una portada de MusicBrainz / Cover Art Archive cuando el álbum se puede identificar.
- La portada encontrada se cachea en disco y se sirve desde la app para que no vuelva a descargarse
  en cada refresco.
- Al mover la música, si la portada existe, también se guarda como imagen de carpeta en el álbum
  para que Jellyfin la detecte mejor.

### Sesión 8 — 2026-06-09 (restaurar duplicados en la rama desplegada)
- El usuario reportó que ya no aparecían los duplicados lado a lado ni el botón para borrarlos
  de golpe. La causa fue que la copia local/GitHub seguía arrancando en
  `claude/exciting-einstein-BexEa`, una rama vieja sin la UI de duplicados.
- Se fusionó `origin/main` dentro de `claude/exciting-einstein-BexEa` para que, aunque Synology
  o GitHub usen la rama vieja por defecto, la imagen `latest` vuelva a incluir:
  comparación lado a lado, borrado individual verificado por SHA-256, borrado por serie y
  borrado global desde Ajustes.
- Recomendación pendiente: cambiar la rama predeterminada del repo en GitHub a **`main`** o borrar
  la rama `claude/exciting-einstein-BexEa` cuando ya no haga falta, para que no vuelva a pisar
  la imagen `latest`.

### Sesión 9 — 2026-06-09 (artwork local tipo Jellyfin)
- A partir del ejemplo del usuario (`poster`, `fanart`, `clearlogo`, `season01-poster`,
  `season-specials-poster`, `theme.mp3`), se amplió la escritura de metadata local.
- Al mover películas/series, la app ahora intenta descargar desde TMDB:
  `poster.jpg`, `fanart.jpg`, `clearlogo.png` y, para series, `seasonXX-poster.jpg`
  o `season-specials-poster.jpg` cuando la temporada es 0.
- También se enriquecen los `.nfo` con `<plot>` además del `uniqueid` de TMDB.
- Pendiente: `theme.mp3` no sale de TMDB. Para eso hace falta otra estrategia:
  subir/copiar un archivo manualmente, buscar una fuente externa, o integrarlo como opción
  avanzada más adelante.

### Sesión 10 — 2026-06-09 (destino existente y relojes atascados)
- Si un episodio/película ya tiene el archivo final exacto en destino, la app **ya no decide sola**:
  permite comparar existente vs nuevo y elegir entre borrar pendiente, reemplazar o conservar ambos.
- En Series se añadió botón para **borrar de golpe los pendientes que ya existen en destino**.
  Solo borra la descarga pendiente; no toca la biblioteca.
- Si un item queda con reloj (`processing`) demasiado tiempo, aparece una acción para devolverlo
  a pendiente y poder decidir de nuevo. Al actualizar/reiniciar contenedor, `reset_processing`
  también recupera esos casos.
- Se optimizó la descarga de artwork: no consulta imágenes de TMDB por cada episodio cuando los
  archivos locales (`poster`, `fanart`, `clearlogo`, temporada) ya existen.

### Sesión 11 — 2026-06-09 (feedback visible de "Buscar ahora")
- El botón **Buscar ahora** antes corría el escaneo en segundo plano pero no mostraba estado,
  así que parecía que no hacía nada.
- Se añadió estado persistido en BD (`scan_status`): muestra banner global de
  "Buscando archivos nuevos", auto-recarga mientras corre y luego indica cuántos archivos revisó
  y si encontró pendientes nuevos.
- El botón queda deshabilitado y cambia a "Buscando..." mientras hay un escaneo manual en curso,
  para evitar doble-clicks y dar feedback inmediato.

### Sesión 12 — 2026-06-09 (metadata y miniaturas por episodio)
- Se añadió metadata local por episodio para series: junto a cada MKV se crea
  `<episodio>.nfo` y, si TMDB tiene imagen fija, `<episodio>-thumb.jpg`.
- El `.nfo` de episodio incluye título, showtitle, temporada, episodio, sinopsis, fecha de emisión,
  runtime y uniqueid TMDB del episodio cuando existe.
- En Ajustes se añadió **Generar metadata local de lo ya movido**. Recorre el Historial (`done`)
  y crea metadata/artwork faltante sin mover ni borrar videos. Sirve para carpetas como Zatch Bell
  que ya estaban organizadas antes de esta mejora.
- El proceso corre en segundo plano con banner de avance y reutiliza la misma escritura de metadata
  usada al mover archivos nuevos.

### Sesion 2026-11-30: videos sin nombre de serie
- `Capitulo 029 - Titulo.mp4` tomaba el titulo del capitulo como serie (62 tarjetas sueltas y
  coincidencias ajenas en TMDB). Ahora: serie = carpeta del paquete si la hay; si no, una sola tarjeta
  "Sin nombre de serie", sin busqueda en TMDB y sin boton de mover hasta ponerle nombre.
- `Pelicula 02 - Titulo` se trata como pelicula.
- "Corregir serie" aplica a todos los episodios marcados de la tarjeta (antes solo al primero).
- Descargas nuevas: TMDB solo se acepta si el titulo coincide (`tmdb.sure_match`); si no, la tarjeta
  dice "Sin confirmar". `tests/test_reconocimiento.py` corre en GitHub antes de publicar la imagen.
- Hecho (ver abajo): aviso de capitulos faltantes en la tarjeta de la serie.
- 30-11: 62 de Full Metal Panic y 2 de Digimon renombrados en descargas (deshacer: data/renombrado_2026-11-30.csv).
- Pendiente: guessit corta titulos que contienen 'hd' ('Hurricane Touchdown' queda 'Hurricane Touc'); arreglar y agregar el caso a tests/test_reconocimiento.py.

### Sesion 2026-11-30: faltantes confiables y catalogo claro
- Causa de que Supernatural no saliera en Faltantes: sin lista de temporadas en cache la serie se omitia
  sin avisar. Ahora la lista se pide sola (al abrir, escanear y mover) y sin datos sale «Sin revisar».
- Cuentas de capitulos en un solo sitio (`app/episodes.py`): por numero de capitulo; lo no estrenado no
  falta; lo borrado no cuenta; si la numeracion no cae en la lista oficial no se afirma «completa».
- Catalogo por pestanas (`/catalog?view=`), solo se pinta la abierta; buscador arriba en Catalogo y
  Faltantes; aviso «te faltaran N» en la tarjeta de la bandeja antes de mover; boton copiar (funciona por http).
- Pruebas: 39 casos (`casos_catalogo`); GitHub instala `httpx` solo para probar. Revisado con capturas en
  computadora y celular con datos de prueba.
- Menor pendiente: la pestana «Descubrir» no lleva contador.

### Sesion 2026-12-01 (taller): nombres con ñ y python -I
- Error UnicodeEncodeError al imprimir nombres con ñ/mojibake: `python -I` ignora PYTHONUTF8. Desde hoy se usa
  `python -I -X utf8 ...`; el hook `comando_pesado.py` avisa si falta. Lecciones nuevas en `CLAUDE.md`
  («Delegar y no gastar de más» y «Nombres con ñ, tildes o mojibake»).

### Sesion 2026-12-02: descargar los faltantes desde la app
- Nuevo: en **Faltantes**, cada serie trae `⬇ Descargar los N que faltan`; al abrirlo salen los
  capitulos sueltos, se elige uno, la app busca en **EliteTorrent** y muestra las opciones
  (**Latino primero**, luego Castellano y Subtitulado, con calidad y tamano) para que Ronald elija
  una y se mande a descargar. Plan y decisiones en `PLAN_DESCARGAS.md`.
- Piezas: `app/sources.py` (buscador; el enlace del sitio va escondido tras un acortador y se
  descifra con base64 x4 + rot13), `app/downloads.py` (orden, envio, buscar `folderwatch`),
  tabla `descargas`, rutas `/descargas/*`, seccion nueva en Ajustes y 7 casos nuevos en
  `tests/test_reconocimiento.py` (71 bien, 0 mal).
- Dos motores de envio: **carpeta** (escribe un `.crawljob` donde JDownloader lo recoge; no pide
  claves) y **qBittorrent** (API web, con progreso). Se elige en Ajustes; el boton «Buscar en el
  NAS» localiza la carpeta `folderwatch` de JDownloader.
- Tambien sirve fuera de Faltantes: peliculas de sagas que faltan, la seccion «ya las tienes para
  mejorar» (baja una version latino/1080p y luego la app avisa que el destino ya existe para
  reemplazar) y la lista de Deseos. El panel de elegir opcion es uno solo (`descargas_panel.html`)
  y entiende series, peliculas y anime (una serie es una serie, con o sin dibujos).
- **Listo y probado:** buscador real contra EliteTorrent (devuelve latino/castellano/vose con
  calidad y tamano), envio a qBittorrent (probado contra un servidor simulado), y `tests/` con
  **77 casos, 0 mal**.
- **Pantallas nuevas:** pestana **Buscar** (cualquier cosa, sin TMDB, con busqueda libre que
  acorta el nombre si no hay coincidencia) y pestana **Descargas** (progreso en vivo cada 5 s,
  pausar/reanudar/quitar, y lista de lo mandado). Botones ⬇ tambien en la ficha de la serie,
  en el catalogo, en el buscador, en «por mejorar» y en Deseos.
- **Bug de fondo arreglado:** el catalogo solo miraba la biblioteca cuando se pulsaba «Importar
  carpeta»; lo agregado despues salia como «faltante» aunque estuviera en el NAS (caso Aladdin).
  Ahora `catalog.refresh_imported_roots()` vuelve a recorrer las carpetas ya importadas al abrir
  Catalogo/Faltantes (como mucho cada 15 min, en hilo aparte, `NAS_AUTO_REFRESH=0` lo apaga en
  pruebas). De paso: `import_folder` ya recorre con la misma forma de ruta que guarda (antes podia
  dejar filas repetidas en Windows).

### Lo aprendido hoy (para no repetirlo)
- **Container Manager se come la sangria** al cargar/pegar un `docker-compose.yml`: el YAML queda
  al margen y falla con "Property X is not allowed". Solucion que funciona: el mismo compose
  escrito en **una sola linea JSON** (JSON es YAML valido). Archivo listo: `qbittorrent/docker-compose.yml`.
- En Container Manager, **Ruta** es un selector de carpetas del NAS (con «Crear carpeta»), y
  **Examinar** sube un archivo **del PC** (el Escritorio), no del NAS. Mezclar eso hace perder
  media hora.
- **qBittorrent** (imagen `lscr.io/linuxserver/qbittorrent`): puerto web 8085, usuario `admin`, y
  la contrasena temporal sale en el **Registro** del contenedor. Al entrar obliga a cambiarla.
  qB 5.x responde **401** si el usuario/contrasena no coinciden y **403** si bloquea la IP por
  intentos fallidos (se limpia reiniciando el contenedor). Solucion estable: marcar *Bypass
  authentication for clients in whitelisted IP subnets* y agregar `172.16.0.0/12` (la app entra
  sin contrasena). Se le puso `max_ratio=0` para que deje de sembrar al terminar: la app mueve el
  archivo a la biblioteca y si no, el torrent queda en error.
- **EliteTorrent** (`app/sources.py`): busqueda `?s=`, los episodios se llaman `Serie NNxNN` y
  cada uno tiene hasta tres versiones (chapita `latino.png` / `espanol.png` / `vose.png`); el
  enlace de descarga va tras `acortame-esto.com/s.php?i=`, que es **base64 x4 + rot13** y termina
  en `/wp-content/uploads/files/<algo>.torrent`. El tamano y la calidad salen en la lista.
- `python -I` ignora los paquetes del usuario: para probar localmente con `requests`/`bs4` hay que
  usar `python -X utf8` sin `-I`.

### Sesion 2026-12-03 (noche): «no esta descargando ninguno» — el motor estaba bien
- **Medido, no supuesto.** Con la pantalla en 0.0 % y «0 semillas», se preguntó a qBittorrent por
  su API: `connected`, sin firewalled, 359 nodos DHT, sin limite, puerto 6881. Despues se le metio
  un iman de prueba (Pirate Bay, 9374 semillas, **sin trackers**) y bajo a **5 MB/s**: el motor y
  el DHT estan perfectos. El problema era lo que le mandamos.
- **Causa 1 — la cola.** qBittorrent venia con `max_active_downloads=3` y
  `dont_count_slow_torrents=false`: un torrent **sin semillas ocupa su turno para siempre**, asi
  que los otros dos quedaban «en cola» aunque no hubiera nada bajando. `_qb_prefs()` ahora apaga
  la cola (`queueing_enabled=false`) en cada envio, y hay boton **Quitar la cola** en Descargas.
- **Causa 2 — trackers muertos.** Los imanes de EliteTorrent traen la lista de 2009 (publicbt,
  openbittorrent, exodus.h33t, pow7, bittorrent.am, h3q, prq.to, istole.it): de 7 a 12 trackers
  **ninguno responde** («timed out», «Host not found», «Connection refused»). Sin tracker vivo el
  iman solo encuentra gente por DHT, y en enjambres viejos ni eso. `downloads.QB_TRACKERS` es
  ahora una lista de trackers abiertos y `with_trackers()` se los pone a **todo iman** que se
  envie (los `.torrent` no se tocan: su lista va adentro). Boton **🔧 Arreglar trackers** para lo
  que ya estaba en la lista.
- **Prueba real:** con los dos arreglos, «Mom Wants Butt Sex 2» paso de «en cola 0 B/s» a
  **bajando a 310 KB/s con 4 semillas** (enjambre de 57). Los otros cuatro siguen en 0 semillas
  con sus trackers ya respondiendo (2 a 4): a esos **nadie los esta compartiendo**, no es la app.
- **La pantalla ahora dice la causa medida**, no un «0 semillas» generico: «En cola: espera su
  turno», «Ninguno de sus N trackers responde (lista vieja del sitio)» + arreglar, «El enjambre no
  tiene semillas: N esperando como tu», «Pidiendo la ficha: nadie con el archivo contesto». Para
  eso `qb_list()` suma `swarm`/`swarm_peers` (lo que dicen los trackers) y `trackers`
  (`ok`/`bad`/`total`, solo para los parados, tope 5 consultas por vuelta).
- `tests/test_reconocimiento.py`: **101 bien, 0 mal** (nuevos: iman con trackers vivos,
  idempotencia, `.torrent` intacto, y el conteo de trackers ok/muertos).
- **Pendiente:** reconstruir la imagen y actualizar el NAS (Detener → Limpiar → borrar imagen →
  Construir) para que la app use esto. Los ajustes al contenedor (cola apagada y trackers en los 5
  torrentes) ya quedaron aplicados a mano desde el PC.

### Sesion 2026-12-04: auditoria del sistema de descargas — el motor esta bien, el buscador no encuentra

Probado contra la app viva (`:8678`) y el motor real (`:8085`), con Dota cerrado. No se invento
nada: cada punto salio de una consulta o de leer el codigo.

- **El motor funciona.** qBittorrent 5.3.1, categoria `nas-organizer`, `save_path=/volume1/descargas`
  (la misma carpeta que vigila la app). Un envio real bajo a 1.5 MB/s. Las cinco descargas de la
  lista las mando la app, y la busqueda libre devuelve 40 opciones con semillas.
- **El buscador por episodio casi nunca encuentra.** Big Bang T7E6, T7E7, T8E14, Supernatural
  S1E4, El Chavo y La Ninera dieron **0 opciones** en la app. La causa es de clase: `build_queries`
  arma **una sola** consulta, `Titulo 7x06`, y no usa el titulo original (la cache TMDB no lo trae).
  Con local+original × (`7x06`, `S07E06`, `Temporada N`), las mismas fuentes devuelven **108** para
  Big Bang y 22 para La Ninera. El filtro no estaba mal; la consulta si.
- **Cacho de vacios**: `_remember` guarda el `0` 10 minutos (una busqueda posterior respondio en
  0.1 s por eso). Una fuente caida envenena la pantalla.
- **Paquete de temporada sin control**: `_episode_matches` acepta cualquier nombre sin numero, asi
  que «The Big Bang Theory 3 Temporada» entra como opcion para T7E6 (y ni se parsea: `season=None`).
  No hay etiqueta «cubre N de los que te faltan».
- **Faltan los filtros del plan**: tope de peso, semillas minimas y descartar `sample` al buscar
  (solo se ordena). Tampoco hay lote, ni DDL, ni «pegar enlace».
- **Imagen vieja en el NAS**: no trae `swarm`/`trackers`/cola ni el boton «Quitar la cola».
- **JDownloader**: `/descargas/detectar` devuelve `[]` (no encuentra su carpeta vigilada); puede que
  ya no este instalado. Queda por confirmar antes de prometer DDL.
- **Dota**: no hay limite ni pausa automatica en la app (la regla esta escrita, no implementada).

El plan por fases quedo en `PLAN_DESCARGAS.md` (Fase A: que encuentre; B: lotes; C: mas fuentes y
DDL; D: Dota y login).

### Sesion 2026-12-04 (tarde): las cuatro fases hechas y probadas contra el NAS

Implementado en `main` (commits af2b5b9 y siguientes) y probado con la app nueva
corriendo en el PC contra el qBittorrent real del NAS (5.3.1), no en teoria:

- **A, consultas por clase**: cada sitio en su formato (`S07E06` para TPB/Nyaa,
  `7x06` para EliteTorrent) y con los dos nombres (de casa y original). Medido:
  Big Bang T7E6 **31 opciones** (antes 0), Sobrenatural 22, La Niñera 5, El Chavo
  el paquete que cubre sus 6. Segundo intento con nombre corto si no hay nada.
- **A, paquetes**: `Temporada 3`, `S02`, `8va`, `1 y 2 temporada`, `Primera Y
  Segunda Temporada`, `Temporadas 1 a 3`; se etiquetan («cubre N que te faltan»)
  y no cuelan de otra temporada. Nombre comparado por prefijo (The Killer Nanny no
  es The Nanny).
- **A, filtros y cache**: tope de peso por capitulo, semillas minimas, fuera
  `sample`/`trailer`; el vacio se guarda 60 s (antes 10 min) y por fuente; turno y
  reintento por sitio (apibay devolvia vacio en rafaga). Mensaje con nombre cuando
  no hay nada: «Encontraron algo (EliteTorrent 14) pero…; no tienen nada: Nyaa».
- **Envio real**: busque T7E06, mande la mejor opcion y el NAS bajo a 1.1 MB/s
  (801 MB, ETA 14 min).
- **B, lote**: «Bajar los N» por temporada; no repite lo que ya va ni un «no
  encontrado» de los ultimos 7 dias; el paquete se manda una sola vez.
- **C**: Prowlarr como fuente opcional (URL + API key, Ajustes) y descarga directa
  http con reanudacion (`app/ddl.py`), probada bajando un archivo real. «Pegar
  enlace» (iman/.torrent/http) en la pestana Descargas.
- **D, Dota 2**: `POST /dota` con el nombre de la maquina; el agente (`dota_agent.py`)
  lo llama cada minuto desde el PC (tarea programada «NAS Organizer - aviso Dota 2»,
  cada minuto; sin permisos de admin se crea asi). Probado simulando una partida: 5
  torrents pausados y reanudados 60 s despues. **Vale para cualquier maquina**: si
  el portatil tambien juega, se copia el mismo agente alla y avisa con su nombre.
- **D, login** opcional por cabecera Basic (vacio = sin contrasena).
- **Arreglo de paso**: en qBittorrent 5 `pause`/`resume` dieron 404 (se llaman
  `stop`/`start`): el boton Pausar no hacia nada en el NAS. Se probaron las dos
  formas y los estados nuevos (`stoppedDL`/`stoppedUP`).
- `tests/test_reconocimiento.py`: **121 bien, 0 mal** (12 casos nuevos).

**Falta el paso manual**: el NAS sigue con la imagen vieja. Container Manager →
proyecto `nas-organizer` → **Detener → Limpiar → borrar la imagen → Construir**.

**Visto y sin cerrar**: 5 torrents viejos en 0 % (Aida 10x35 y 11x35, «La joya del
Nilo», dos del 30-11). Sus imanes traen la lista de trackers de 2009, muerta. Con la
imagen nueva sale «🔧 Arreglar trackers» y «buscar otra opcion» en cada tarjeta.

### Pendientes abiertos (04-12-2026, al cerrar)
1. **Reconstruir la imagen en el NAS** (manual, Container Manager): Detener → Limpiar → borrar la
   imagen → Construir. Todo lo de la sesion de hoy (y lo de anoche: trackers, cola, `swarm`) vive
   en `main` pero el NAS corre la imagen del 03-12.
2. **Fin de punta a punta**: el envio y el progreso ya estan probados (1.1 MB/s real). Falta ver un
   capitulo terminar, llegar a la bandeja, moverse a Jellyfin y dejar de aparecer en Faltantes.
3. **5 torrents en 0 %** (Aida 10x35 y 11x35, «La joya del Nilo» y dos del 30-11): sus imanes traen
   la lista de trackers de 2009, muerta. Con la imagen nueva: «🔧 Arreglar trackers» en la tarjeta, o
   quitar y buscar otra opcion.
4. **Aviso al terminar** (no solo al llegar a la bandeja) y contador en la pestana Descargas.
5. **Aladdin**: confirmar que al reabrir Faltantes ya no sale; si sigue, su carpeta nunca se
   importo y hay que agregarla a las raices/importar una vez.
6. **Archivos rotos** (pantalla Salud): todavia no tienen boton ⬇.
7. **Agente de Dota en el portatil** (si Ronald juega ahi): copiar `dota_agent.py` y crear la misma
   tarea; avisa con el nombre de su maquina y la app ya entiende varias.
8. **JDownloader**: sigue sin carpeta vigilada (`/descargas/detectar` = `[]`). Ya no estorba (si no
   hay carpeta, la app usa qBittorrent), pero si se quiere DDL con JD hay que arreglarlo o usar la
   descarga directa nueva.

### Sesion 2026-12-03: el panel se ve entero y las opciones se reconocen
- **Bug (foto del telefono):** en Faltantes/Catalogo el panel de descargas quedaba cortado y el
  boton **Bajar** no se veia. Causa medida con Chrome: la tarjeta (`.lib-card`) mide **114 px**
  en el telefono, tiene `overflow:hidden` y `content-visibility:auto` (que ademas ancla a la
  tarjeta cualquier `position:fixed` de adentro). Arreglo: al abrirse, el panel **se muda al
  `body`** y se muestra como ventana centrada con fondo oscuro, titulo (nombre de la serie o
  pelicula) y ✕; se cierra con Esc o tocando afuera. Vale para todas las tarjetas a la vez
  (catalogo, faltantes, deseos, ficha de serie). Ojo: no usar la clase `modal` a secas
  (`style.css` ya la define con `display:flex`); la del panel es **`dl-modal`**.
- **Bug:** en **Buscar** salian 5-6 resultados iguales sin forma de saber cual era. Ahora cada
  opcion trae **caratula, año, genero y sinopsis**, leidos de la ficha del sitio
  (`sources.parse_details` / `sources.details`, con cache en memoria y 6 hilos en paralelo).
  La fila de opcion es una sola (`window.dlOptionRow`) y la usan tanto el panel como la
  pestana Buscar.
- **Regla nueva de Ronald (porno/hentai):** esas si llevan **cualquier idioma**, con
  **subtitulado primero** y si no hay, lo que haya (nada se descarta). `downloads.is_adult()`
  lo reconoce por las palabras de Ajustes (por defecto: hentai, xxx, porno, adulto, erotico,
  +18, 18+) o por el genero de la ficha; y para cualquier titulo hay un boton
  **«Cualquier idioma»** (panel) y una casilla en Buscar. El resto sigue igual: latino primero.
- **qBittorrent:** `torrents/add` responde **200 con «Fails.»**; antes se daba por enviado.
  Ahora se mira el texto. Y **Descargas** ya no dice «No hay descargas en curso» cuando el
  motor no responde: lo avisa y manda a Ajustes.
- `tests/test_reconocimiento.py`: **84 bien, 0 mal** (casos nuevos: porno/hentai y ficha).
- **Pendiente:** actualizar el NAS (Detener → Limpiar → borrar imagen → Construir) y probar en
  el telefono. **qBittorrent esta caido** (`192.168.100.216:8085` no responde): la descarga
  «Nuestro Sitio» quedo como «enviado» y nunca empezo; hay que levantar el contenedor en
  Container Manager y volver a mandarla.

### Sesion 2026-12-04 (madrugada): lo que faltaba de la lista
- **Bajar la serie / la temporada entera:** `downloads.search_pack()` + `POST /descargas/paquete`
  + botones «⬇ Serie completa» y «⬇ Temporada» en la ficha de serie (la caja de descargas ya
  no vive dentro de «te faltan»). Es lo que pidio Ronald: la serie en otro idioma aunque este
  completa. Caso (u) del test, con paquetes de prueba (sin red).
- **Salud → «🔎 Otra copia»:** cada archivo roto lleva a `/buscar?q=<nombre limpio>`
  (`health.search_name`), y el aviso de arriba ya no se queda con el número viejo al borrar
  (`health.refresh_message`).
- **Rescate de torrents muertos:** exigia `seeds > 0`, y EliteTorrent no publica semillas →
  `Aida 10x35` no se cambiaba nunca. Ahora vale una copia sin dato de semillas, y las que
  tienen semillas van primero.
- **`/descargas/detectar`** recorria `/volume1` en cada visita: se recuerda 10 min.
- **`/descargas/qb`** dice ahora `content_path` y `visto` (¿la app ve el archivo que
  qBittorrent guardo?): Descargas avisa en rojo cuando un torrent terminó y la app no lo
  encuentra. Antes el archivo bajaba, no llegaba a la bandeja y no había ni una pista.
- `tests/test_reconocimiento.py`: **142 bien, 0 mal**; `pyflakes` limpio; las 19 paginas y el
  JS de las tres plantillas con script, probados.
- **Prueba de punta a punta REAL (y lo que salio mal):** mande «La Niñera 3x14» (442 MB) con
  el boton Bajar; qBittorrent lo bajo entero a 2.3 MB/s. **No llego a la bandeja:** el
  vigilante dice «revisé 141 archivo(s), no encontré pendientes nuevos» mientras
  qBittorrent dice que el archivo esta en `/volume1/descargas/The.Nanny...FLUX[TGx]/`. Las
  dos montan `/volume1:/volume1` y la app corre como root, asi que falta verlo en vivo con la
  imagen nueva (el aviso rojo de Descargas dira si lo ve o no). Es el pendiente #2 de la lista.

### Sesion 2026-12-04 (noche): auditoria del motor, el panel y las fuentes
- **Auditoria en paralelo** (dos subagentes sobre `downloads/sources/feed_sources` y sobre
  `main.py` + plantillas). 24 hallazgos; los que se vieron en la app viva o en el codigo se
  arreglaron en el commit `8c82bc6`.
- **«Pegar enlace» estaba muerto con qBittorrent:** `send_link` comparaba la *funcion* `motor`
  con el texto `"qbittorrent"` (siempre falso), asi que todo iman/.torrent terminaba como
  `.crawljob` para JDownloader y en el NAS decia «no encontre la carpeta». Son cuatro compares;
  ahora `motor()`. Caso (s) del test.
- **Prowlarr habria reventado al configurarlo:** `search_prowlarr` usaba `urllib.parse` sin
  `import urllib` → `NameError` tragado por el `except` → «Prowlarr no tiene nada» para todo.
  Importado y con caso (r), que le pega la apikey al enlace.
- **El boton ⬇ de una tarjeta funcionaba una vez:** al mudarse el panel al `body`, `panelOf`
  lo buscaba dentro de la tarjeta y no estaba → segundo clic muerto hasta recargar. La caja
  recuerda su panel (`box.__panel`).
- **En la ficha de serie el primer chip de capitulo reventaba:** `boxOf` no seguia
  `data-dl-target` → `box` nulo → `box.dataset` sobre null. Ahora lo sigue, y `openEpisode`
  se defiende.
- **Dos controles de adorno:** «Ordenar:» y «Incluir porno/hentai» se pintaban y nadie los
  escuchaba (no habia listener de `change`); ademas ordenar por «Idioma» ponia latino al
  final (`0 || 3`). Los tres arreglados.
- **La cache de fuentes se entregaba viva:** `_cached` copiaba la lista, no las opciones, y
  `_prepare` les escribe encima → dos busquedas en paralelo compartian el mismo dict. Ahora
  se copia cada opcion.
- **La pantalla de fuentes decia «✖» a una fuente sana** (EliteTorrent es castellano y la
  consulta de prueba va en ingles: siempre 0). Ahora distingue «encontro / contesto y no lo
  tiene / no responde».
- **Menores:** test del motor probaba el ajuste y no el motor que descarga; un lanzamiento
  sin numero en el nombre ya no le gana a la copia del capitulo pedido (va despues); semillas y
  tamanos ilegibles ya no pueden tumbar la busqueda; el lote abre 4 hilos, no uno por capitulo;
  el `.crawljob` lleva milisegundos (dos envios en el mismo segundo se pisaban); el panel manda
  `pack`/`covers` y el registro no miente; Buscar pinta el texto como texto (no HTML).
- `tests/test_reconocimiento.py`: **139 bien, 0 mal**. `pyflakes` limpio en `app/`.
- **Segunda pasada** (misma noche, otros dos subagentes sobre el diff y sobre el JS nuevo): sin
  regresiones. Se cerraron tres cosas mas: el segundo clic en un capitulo de la ficha de serie
  (`panelOf` no miraba `host.__panel`), tres handlers que desreferenciaban sin guarda
  (`search`, `again`, `todoSwitch`) y `sin_numero` marcandose tambien en paquetes.
- **Dos consecuencias de la regla nueva, para decidir:** (1) el idioma manda antes que el
  paquete, asi que en un lote una copia suelta **latino** gana a un paquete **sin idioma
  conocido**; (2) `#dlSeries` lleva `data-kind="episode"` (latente: si algun dia tiene boton
  `.dl-open`, pediria una busqueda sin capitulo).
- **Sin tocar (decision pendiente):** una serie COMPLETA no se puede bajar desde el panel (solo
  lista huecos): Ronald pidio «todas las temporadas en ingles» y hoy no hay boton para eso.
- **Pendiente:** reconstruir la imagen en el NAS (sigue en `147dc7d`; `main` va por `8c82bc6`).

### Sesion 2026-12-04 (tarde): el paquete le ganaba al capitulo
- **Bug que vio Ronald:** «las chicas superpoderosas, todas las temporadas, no solo las que
  faltan». Pidio los 12 capitulos que le faltaban de la T5 y se le bajaba **la serie entera**
  (`The.Powerpuff.Girls.1998.1080p.HMAX.WEB-DL`, seis temporadas, en ingles).
- **Causa (medida en el codigo):** en `downloads.order()` un paquete que cubre 3 o mas huecos
  iba **antes** que la copia del capitulo pedido (`pack_rank 0` contra `1`), y `_prepare()`
  contaba un paquete sin temporada en el nombre como «cubre todos los huecos de la serie».
  El lote manda `opciones[0]`: por eso nunca bajaba el capitulo, bajaba el paquete.
- **Arreglo (por clase, no por serie):** el paquete lleva `multi` cuando trae temporadas de
  mas; manda la copia del capitulo pedido, y un paquete solo adelanta en un **lote** y si es
  de **esa** temporada. Un paquete marca cubiertas todas las temporadas que trae en el nombre.
  `search_episode(..., batch=)`; el panel y el boton de un capitulo van con `batch=False`.
- `tests/test_reconocimiento.py`: **136 bien, 0 mal** (caso (q) nuevo: la serie entera no
  adelanta al capitulo, y en lote gana el paquete de su temporada).
- **Pendiente:** reconstruir la imagen en el NAS (detener → limpiar → borrar imagen → construir).

### Sesion 2026-12-03 (tarde): cuatro fuentes, filtros en la mano y descargas honestas
- **Bug del capítulo 35 (foto):** al abrir el panel el `<body>` recibía la clase `dl-open`, y
  de ahí en adelante *cualquier* clic (el chip del capítulo incluido) coincidía con
  `.dl-open`: llamaba a `openBox` con el body, que no tiene caja, y reventaba con
  `dataset` de null. Arreglado: la clase del body es **`dl-bloqueado`** y `openBox` se
  defiende si no hay panel o caja. (Antes de esto, en Faltantes ni siquiera corría el
  script: el `{% include "descargas_panel.html" %}` estaba dentro de un `<script>`.)
- **Fuentes nuevas** (`app/feed_sources.py`): **Sukebei** (hentai), **Nyaa** (anime) y
  **The Pirate Bay** (`apibay.org`) por RSS/JSON, todas públicas, todas con **imán directo**
  (enviar ya no pide leer la ficha). `sources.py` es ahora el **agregador**: las consulta en
  paralelo con tiempo límite por fuente, cachea 10 min y Etiqueta; `source_table()` y
  `enabled_sources()` leen Ajustes (`descarga_fuentes`).
- **Filtros** en el panel y en la pestaña Buscar (misma función `window.dlRenderOptions`):
  idioma, calidad, fuente (con cuentas), orden (semillas/calidad/tamaño/idioma/reciente) y
  «incluir porno/hentai»; se recuerdan en `localStorage`. La app ya no esconde nada: ordena.
- **Salud primero:** `order()` desempata por semillas; `dedupe()` junta el mismo lanzamiento
  de dos fuentes en una fila con «2 fuentes»; una opción **sin dato** de semillas no cuenta
  como muerta (EliteTorrent no las publica).
- **Pantalla Descargas:** dice el estado en palabras (sin semillas, en cola, pausado…), muestra
  velocidad aun en 0, semillas y conectados; avisa cuando está parado por falta de semillas.
  **«Quitar y borrar»** ahora borra de verdad (`deleteFiles=true`, se van los `.!qB`);
  «Quitar sin borrar» deja el archivo. No se pregunta a qBittorrent con la pestaña oculta.
- `tests/test_reconocimiento.py`: **87 bien, 0 mal** (nuevos: RSS de Sukebei, JSON de apibay y
  el dedupe).
- **Pendiente:** reconstruir la imagen y probar en el NAS; «quitar» de lo mandado a
  JDownloader (la app solo borra su fila); Pornolab/Empornium si algún día se quiere cuenta.
