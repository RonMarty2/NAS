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
