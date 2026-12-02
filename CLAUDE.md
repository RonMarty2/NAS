# NAS Organizer: reglas de esta carpeta

Estado y arquitectura: `BITACORA.md`. Compresión de películas: `PLAN_COMPRESION.md`.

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
