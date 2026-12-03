# NAS Organizer: reglas de esta carpeta

Estado y arquitectura: `BITACORA.md`. Compresión: `PLAN_COMPRESION.md`. Descargas: `PLAN_DESCARGAS.md`.
Pendientes abiertos (03-12-2026): final de la entrada 2026-12-02 de `BITACORA.md`.

## Dota 2 primero (pedido de Ronald, 29-11-2026)
«Ten cuidado con lo que hagamos, no debe lentear para nada mi juego Dota 2 cuando esté jugando».

Con `dota2.exe` abierto en el PC no corre ningún trabajo pesado nuestro: ni copiar por la red, ni
convertir, ni medir calidad, ni subir. Antes de lanzar algo se comprueba; si Dota se abre a mitad,
el trabajo se suspende solo y sigue cuando lleve 60 s cerrado. Los procesos van en prioridad baja y
sin ventanas. La copia por red cuenta como pesada (puede subir el ping de la partida).

## Arreglos generales, no parches (pedido de Ronald, 30-11-2026)
«No quiero que arregles solo para esos casos, yo descargo varias cosas, necesito que sea robusto,
escalable, confiable lo que hacemos».

Un fallo se arregla por su clase (cualquier descarga), no por el nombre que lo destapó. Ante la duda
la app avisa y pide confirmar, nunca adivina. Cada caso real que falle se agrega a
`tests/test_reconocimiento.py`, que debe pasar antes de publicar.

## Recetas del NAS (aprendidas el 02-12-2026)
- **Container Manager se come la sangría** de un `docker-compose.yml` (al pegarlo o cargarlo): el
  YAML queda al margen y falla con «Property X is not allowed». Se escribe el mismo compose en
  **una sola línea JSON** (JSON es YAML válido) y pasa. Ejemplo: `qbittorrent/docker-compose.yml`.
- En «Crear proyecto»: **Ruta** es un selector de carpetas **del NAS** (con «Crear carpeta»), y
  **Examinar** sube un archivo **del PC**. Por eso el archivo de receta se deja en el Escritorio.
- **qBittorrent** (`lscr.io/linuxserver/qbittorrent`, web en `:8085`): la contraseña temporal sale
  en el **Registro** del contenedor y al entrar obliga a cambiarla. Para que la app no dependa de
  contraseñas: *Bypass authentication for clients in whitelisted IP subnets* + `172.16.0.0/12`.
  Y `max_ratio=0`, porque la app mueve el archivo a la biblioteca al terminar.

## Verificaciones (pedido de Ronald, 29-11-2026)
Sin dobles ni triples verificaciones sin motivo: solo las del plan.

## Delegar y no gastar de más (lección del taller, 01-12-2026)
El 30-11 una sesión gastó ~400k tokens sin pasar nada a agy (navegador MyJDownloader, leer
`app/catalog.py` por tramos de 700 líneas, escribir el arreglo a mano). Aquí: leer o recorrer código
de `app/` y escribir más de ~100 líneas → agy (receta `ejecutor-agy`, sobre una copia, con
`tests/test_reconocimiento.py` como control); mirar páginas en el navegador → subagente haiku.
Claude decide, revisa el diff y prueba.

## Nombres con ñ, tildes o mojibake (lección del taller, 01-12-2026)
Los nombres de descargas traen ñ/tildes y a veces mojibake («sueУБos»). `python -I` ignora
PYTHONUTF8/PYTHONIOENCODING: con -I va siempre `-X utf8` (`python -I -X utf8 ...`), o el print cae
en cp1252 y da UnicodeEncodeError.
