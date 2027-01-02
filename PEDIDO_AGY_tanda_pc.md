# Encargo: la tanda de películas también en la PC de escritorio, solo cuando Ronald no juega Dota

Adjuntos: la carpeta `herramientas_compresion` (sobre todo `tanda.py`) y `regulador_pc.py`. Hoy `tanda.py` corre en la portátil. La PC de escritorio (RTX) ayudará con OTRAS películas. Regla de Ronald: con `dota2.exe` abierto no se usa la tarjeta de video ni se bajan archivos grandes; nada debe lentear su juego.

Escribe `tanda_pc.py` COMPLETO en un solo bloque ```python (máximo 220 líneas) que reutilice las funciones de `tanda.py` importándolas, sin copiarlas ni cambiar sus controles de calidad:
1. Lista propia: El hombre araña 2, Coco, El hombre araña 3. Antes de tomar una película mira que no esté en la lista de la portátil ni ya hecha o en curso en `PLAN_COMPRESION.md`, y que no exista ya su LIVIANA en el NAS. Anota que la tiene esta PC con un archivo de reserva en la carpeta compartida.
2. Cada 3 s mira si está `dota2.exe`. Si aparece: termina en menos de 5 s ffmpeg y cualquier copia que lanzó este programa (solo esos procesos, por PID, con sus hijos). Al cerrarse Dota, espera 2 minutos y retoma: la copia sigue donde quedó si se puede comprobar, y la conversión empieza de nuevo ese paso. Nada a medias se da por bueno.
3. Trabaja en `C:\Users\lmigu\AppData\Local\peliculas_pc`, fuera de SynologyDrive. No empieza si en C: quedarían menos de 60 GB libres. Borra solo sus propios temporales después de comprobar lo subido.
4. Todo proceso pasa por `regulador_pc.regular`.
5. NUNCA borra una original del NAS. La liviana queda marcada como «lista para que PADRE compruebe».
6. Avance visible en `peliculas_pc\avance.txt` y botón de parar: si existe `peliculas_pc\PARAR`, se detiene limpio.
7. `--probar` ejecuta una prueba sin NAS ni películas reales: video sintético de 20 s, un `dota2.exe` simulado mediante una función inyectable (no crees un ejecutable con ese nombre), y comprueba que corta en menos de 5 s, que no toca procesos ajenos, que retoma y que PARAR funciona. Imprime BIEN/MAL.

Antes del código, di qué partes de `tanda.py` tienen rutas, nombres o supuestos fijos de la portátil, con su línea, y cómo los resolviste. Al final, lo que no pudiste asegurar.

SIN REGLAS: programa aislado; las reglas que aplican están completas en este pedido.
