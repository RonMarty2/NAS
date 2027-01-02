# Plan: comprimir películas grandes (pestaña "Comprimir")

Estado: PILOTO MEDIDO (2026-11-30). Ninguna película reemplazada; ayudante y pestaña sin construir.

## Resultado del piloto (2026-11-30, "Duro de matar", 41,5 GB, 3 trozos de 1 min)
| CQ | Final estimado (con inglés DTS-HD + español DDP) | VMAF medio | Peor 1 % |
|---|---|---|---|
| 19 | 17,8 GB | 97,1 | 92,2 |
| 22 (recomendado, falta verlo en la TV) | 13,2 GB | 96,4 | 90,5 |
| 25 | 9,9 GB | 95,5 | 89,1 |
| 28 | 7,6 GB | 94,5 | 87,4 |

- La película trae también inglés DDP 5.1 (0,96 Mbps): usarlo en vez de DTS-HD ahorra unos 2,8 GB (por decidir).
- Scripts: `F:\compresion_temp\piloto.py` y `remedir.py`; muestras en `F:\compresion_temp\piloto_duro_de_matar` (sin audio).
- Aprendido: medir VMAF emparejando por número de cuadro (`setpts=N*1001/24000/TB`); por marca de tiempo el trozo 3
  dio 81 con cuadros en cero (falso). El `resultado.json` conserva esas cifras falsas del trozo 3.
- Aprendido: con la tarjeta llena (modelo local en LM Studio) la conversión falló; esperar 2 GB libres y reintentar.
- Por aclarar: cada versión sale con 1 cuadro menos que los paquetes del trozo recortado (probable efecto del
  recorte, sin confirmar). El control del paso 5 debe cubrirlo en la película completa.

## Objetivo
Elegir una película con un clic, copiarla al PC, convertirla con la RTX 4070 Ti, devolverla a su
carpeta del NAS más liviana, viendo el avance y con registro de todo.

## Medido el 2026-11-29 (solo lectura)
- PC: RTX 4070 Ti; ffmpeg en `C:\ffmpeg` lista `hevc_nvenc`, `av1_nvenc`, `libvmaf` (sin probar aún).
- Discos: F: SSD NVMe 476 GB libres (usar para temporales); C: 82 GB libres. Red 1 Gbps.
- NAS: `Y:` = `\\RONNAS\video`, 96 % usado, 317 GB libres. Papelera de la app: 533 elementos (72 GB).
- Carpetas de películas (peliculas, infantiles, animadas, anime-pelis, MIDAMI): 622 videos, 2,0 TB.
- Más de 8 GB: 38 archivos, 642 GB:
  - SDR H.264/VC-1 con 15 Mbps o más: 9 / 216 GB (primeros candidatos)
  - HDR10: 7 / 169 GB (necesita prueba de metadatos HDR)
  - Dolby Vision perfil 8.1: 3 / 58 GB (no tocar por defecto: se pierde Dolby Vision)
  - SDR H.264 bajo 15 Mbps: 13 / 136 GB (ganancia menor)
  - Ya en HEVC SDR: 6 / 62 GB (no tocar)
- Idiomas que no son español/inglés/japonés/chino: 11 GB en total (casi todo en Duro de matar y El regreso del Jedi).

## Arquitectura
- Panel del NAS (puerto 8678): pestaña "Comprimir": lista, elegir, avance, historial.
- Ayudante en el PC (solo en el equipo con la 4070 Ti): hace el trabajo.
- Comunicación por archivos en una carpeta del recurso video: el panel escribe `pedido.json`,
  el ayudante escribe `estado.json`. Un solo escritor por archivo. Ignorar esa carpeta en
  vigilante, catálogo, comparador y Jellyfin.
- Un trabajo a la vez.

## Pasos de un trabajo
1. Antes: espacio en F: y en el NAS; anotar tamaño y fecha del original.
2. Copiar a F: (se reanuda desde donde quedó). Control: tamaño.
3. Muestra: 3 trozos de 1 min, puntaje VMAF y tamaño estimado. Aprobar. (HDR: además mirar en la TV.)
4. Convertir (10 bits HEVC por defecto; subtítulos y capítulos se copian). Si se corta, este paso
   se repite desde cero.
5. Control único del resultado: sin errores, duración, pistas, subtítulos, HDR.
6. Subir al NAS con nombre temporal (se reanuda). El NAS calcula la huella SHA-256 y se compara
   con la del PC.
7. Cambio: comprobar que el original no cambió; original a papelera; el nuevo toma su lugar;
   refrescar Jellyfin; corregir etiquetas del nombre si cambió el audio.
8. Ronald lo mira en la TV y confirma el borrado del original (ahí se libera el espacio).

No se agregan más controles que los de arriba (pedido de Ronald: sin dobles verificaciones).

## Dota 2 primero
Con Dota abierto el ayudante no trabaja (ni red, ni GPU, ni CPU, ni disco): se suspende solo y sigue
cuando el juego lleve 60 s cerrado. El panel muestra "en pausa: estás jugando".

## Durante el trabajo
Aviso visible "NO APAGUES" con fase, porcentaje y tiempo restante; el PC no se suspende mientras
trabaja; si el ayudante deja de reportar, el panel muestra "interrumpido en el paso N" con botón
Continuar.

## Registro por película
Fecha, tamaño antes/después, ajustes, pistas conservadas, puntaje, huella, duración de cada paso,
errores y estado (en curso, interrumpido, listo para revisar, confirmado, restaurado).

## Fases
0. Piloto sin panel: muestras de "Duro de matar (1988)" (no toca el original).
1. Ayudante en el PC con una película completa.
2. Pestaña en el panel.
3. Cola de varias películas. Series: más adelante.

## Decisiones pendientes
1. Marca y modelo de la TV (y barra de sonido): define 4K/1080p, HEVC/AV1 y audio.
2. Audio: A) español latino + original (recomendada) / B) todo.
3. Dónde verlo: A) pestaña en el panel del NAS (recomendada) / B) programa aparte en el PC
   (ya existe `pc_auditor`, sin base de datos local en esta carpeta).
4. Empezar por el piloto: sí/no.

## Copia completa de «Duro de matar» en la PORTÁTIL (31-12-2026, EN CURSO; pedido de Ronald por PADRE)
- La original NO se toca. Trabajo en la portátil: LOCALAPPDATA, carpeta Temp, peli_duro (copiar.py se retoma; avance en copiar.txt).
- RTX 3070 Laptop, trozo de 40 s en el minuto 3:20: CQ 19 = 13,3 Mbps (original 32,8), VMAF 97,4, peor 1 % 94,0; CQ 17 = 17,4 Mbps, 97,8 y 94,7. Convierte a 4 veces el tiempo real: unos 33 min la película.
- Elegido CQ 19. Final estimado, unos 18 GB con inglés DTS-HD, español y todos los subtítulos. Un solo trozo: no es la película entera.
- Aprendido: con `-b:v 0` solo, el codificador se queda en 9,9 Mbps aunque se pida más calidad. Hay que poner `-maxrate 60M -bufsize 120M`. No comprobé si el piloto de noviembre tenía ese tope.
- La copia desde el NAS va por Tailscale a 3-4 MB/s, a tirones (unas 3 horas). Por la red de casa pide usuario y contraseña: lo pone Ronald.

## Automático, de fondo (Ronald, 31-12)
«si sale bien lo que estamos haciendo con la película, supongo que automatizarás eso para que la PC o la portátil lo hagan de manera en el fondo, sin que estorbe y así reducir el espacio de la NAS»
- EMPIEZA solo cuando él vea la primera en su tele y la apruebe. SIN CONSTRUIR.
- Corre en la portátil, de a una, con el regulador y por el cable directo. En la PC grande no: él la usa y pidió ahí solo lo ligero.
- Primero las 9 candidatas SDR de más de 15 Mbps (216 GB). HDR necesita su propia prueba; Dolby Vision y las que ya son HEVC no se tocan.
- La original se reemplaza solo si coinciden duración, audios y subtítulos y la calidad medida pasa. Falta que Ronald decida cómo se borran las originales.
- Si se corta, sigue desde donde quedó. Tarea de Windows, no un proceso de la ventana, con avance visible y botón de parar.
## Duro de matar (1988): copia LIVIANA hecha y subida (31-12-2026, 19:25)
- Archivo: video/peliculas/Duro de matar (1988)/Duro de matar (1988) - LIVIANA.mkv, con su .nfo (título «Duro de matar - LIVIANA»). 20.264.257.535 bytes (18,9 GiB) contra 44.593.879.056 (41,5): 55 % menos. La original no se tocó. Libres en el NAS: 86,5 GB.
- Comprobado: huella igual a la de la portátil; duración 7.930,56 s; audio inglés DTS-HD y español; 22 subtítulos; se abre entera. Parecido (VMAF) en 5 pedazos: 94,6 a 99,2; el peor 1 %, de 89,9 a 94,5.
- La original viene dañada (dos tramos vacíos, 64 KB y ~475 KB). En 0:05:53 la copia deja la imagen quieta 2 s (48 cuadros menos) y el audio inglés tiene 2 fallas que también están en la original. En 0:27:09 la original ya salta 4 cuadros.
- Leer con h264_cuvid para rescatar esos cuadros NO sirve: salen con manchas. Usar la lectura normal.
- Tiempos: copiar 23 min por cable directo (192.168.100.216; por Tailscale se trabó dos veces, causa sin comprobar), comparar 8, convertir 27, controlar 10, subir 6, huella en el NAS 14.
- Programas: herramientas_compresion/. Están escritos para esta película (nombres, tamaño y cuadros fijos); convertir.py quedó con h264_cuvid: quitarlo.
- DECIDE RONALD: verla en su tele y decir si seguimos con otras. No borrar ninguna original sin su sí.

## REGLA para elegir el peso (Ronald, 31-12-2026, por PADRE)
Ronald vio la LIVIANA (18,9 GB) y dijo «se ven identicos». Quiere más liviana, «7 o 6 puede ser el punto dulce», y «acepto ciertas bajadas de calidad […] pero tampoco algo inaceptable horrible». El peso lo decidimos nosotros.
- La más liviana que, en 24 trozos de 40 s repartidos, dé parecido (VMAF) promedio de 93 o más y peor 1 % de 85 o más, y que a tamaño normal no muestre bloques, bandas en lo oscuro ni caras lavadas. Se acepta perder un poco de grano.
- Apuntar a unos 7 GB. No bajar a 5 GB si se nota a la vista. No pasar de 10 GB sin avisar.
- Audio: inglés DDP 5.1 (no el DTS-HD) y español; todos los subtítulos. En esta película eso pesa unos 2,2 GB.
- La copia local de la original NO se borra hasta que Ronald apruebe la versión final (31-12: se borró antes y hubo que traerla otra vez; borrada por programa no pasa por la papelera).
- Receta elegida (31-12): hevc_nvenc p5, tune uhq, CQ 24, multipass fullres; da lo mismo que p7 y tarda 0,8 h en vez de 1,1. Medida en 24 trozos con p7: 95,8 y 87,8. Programas en herramientas_compresion/ (traer.py, medir.py, convertir.py, subir.py). x265 medium CRF 20 conserva mejor el grano en lo oscuro, pero tarda 4,2 h y pesa ~1 GB mas.

## LIVIANA 2, HECHA (31-12-2026, 21:24)
- En el NAS: Duro de matar (1988) - LIVIANA 2.mkv y su .nfo. 8.044.209.284 bytes (7,5 GiB): 82 % menos que la original. Libres: 78,4 GB.
- Comprobado: huella igual; 7.930,56 s; 190.092 cuadros; inglés y español DDP 5.1; 22 subtítulos; se abre entera. 3 avisos de orden de tiempo al comienzo del control, ninguna falla de imagen.
- Parecido (VMAF) en 5 pedazos: promedio 93,1 a 98,6. El peor 1 % da 81,8 en 1:10:00 y 82,0 en 2:01:40, bajo la meta de 85: son 2 cuadros de 160 medidos en cada uno. Mirados: la piel se ve más lisa (menos grano), sin bloques.
- Conserva el salto de 2 s en 0:05:53, que viene del daño de la original.
- CERRADO el 01-01-2027: original y LIVIANA 1 borradas del NAS por PADRE; restos de la portátil (58 GB) borrados con el sí de Ronald. Antes decía: FALTA el plan de limpieza y su sí a la lista exacta. Hasta entonces no borrar original, LIVIANA 1 ni la copia local de la portátil (Temp/peli_duro).

- 01-01, falsa alarma en Jedi: el control final daba 48 en un tramo porque las dos versiones arrancaban en cuadros distintos (sus tiempos difieren 11 ms). tanda.py ahora busca el mismo cuadro en las dos antes de comparar; la exigencia no cambió. Si un tramo sale muy bajo y los demás bien, mirar eso primero.

## TANDA 2 (Ronald 01-01-2027, 15:45: «¿no se puede hacer más películas? siento que tenemos muchas con mucho peso»)
Medido hoy en \\RONNAS\video\peliculas: 230 archivos, 1.247 GB (incluye las 6 originales por borrar y sus livianas). Nada se borra sin su sí.
- A) Normales (1080p H.264 con bitrate alto), 13 / 152 GB, de mayor a menor: Watchmen Ultimate 16,5; El hombre araña 2 15,3; Coco 13,5; Mentiras verdaderas 13,2; El hombre araña 3 12,2; Juegos diabólicos (1982) 11,6; Thunderbolts 11,4; Spider-Man A través del Spider-Verso 11,4; Ne Zha 2 11,1; Alien vs. Depredador (2004) 10,0; Poltergeist Activity 9,0; Fairy Tail Dragon Cry 8,7; Inframundo 3 8,1. Cálculo sin probar: quedarían en unos 60 GB.
- B) 4K con HDR10, 3 / 135 GB: La Odisea (2026) 91,8 (70,9 Mbps); Superman (2025) 24,8; Scary Movie (2026) 18,4. Primero una muestra de La Odisea que conserve 4K, 10 bits y los datos HDR.
- NO tocar: Mortal Kombat II y Evil Dead En llamas (Dolby Vision: se pierde); las que ya están en HEVC 1080p (Terminator, Caracortada); las de menos de unos 10 Mbps: ganan poco.

## REGLA DE RONALD PARA LAS ORIGINALES (01-01-2027)
«Si ya se transformó, si ya se redució el peso y está bien, entonces la película original debe borrarse, tiene que borrarse». Vale para la tanda 2 y las siguientes: cuando la liviana está en el NAS, con la huella igual, la duración igual y el control aprobado, se borra del NAS ese archivo original sin volver a preguntarle, y se le cuenta. Lo borra PADRE. Si un control falla, no se borra.
- 01-01-2027: BORRADAS del NAS las 6 originales de la primera tanda (158,9 GB), comprobando tamaño, duración y liviana. Sus copias en la portátil (Temp/pelis8) se guardan hasta que Ronald diga.

- ÚNICA COPIA de las 6 originales de la tanda 1 (borradas del NAS el 01-01): portátil, AppData/Local/peliculas_originales_UNICA_COPIA. Es el mismo archivo que Temp/pelis8/<nombre>/original.mkv, con dos nombres. NO limpiar hasta que Ronald lo diga.

<!-- TANDA INICIO -->
## TANDA «LIVIANA» (avance automatico, 01-01-2027 14:25)
Programa: herramientas_compresion/tanda.py; trabajo en la portatil: AppData/Local/Temp/pelis8 (tanda.txt). Para seguir si se corto: correr tanda.py otra vez. No borra ninguna original.

| Pelicula | Original GB | Liviana GB | CQ | Parecido final (prom/peor 1 %) | En la prueba dificil | Avisos de dano | Estado |
|---|---|---|---|---|---|---|---|
| Ne Zha (2019) | 14.6 | 4.7 | 22 | 96.78/90.42 | / | 0 | EN EL NAS 31-12 22:42 |
| Deadpool (2016) | 21.4 | 5.6 | 24 | 97.66/91.37 | 96.46/88.54 | 0 | EN EL NAS 01-01 09:49 |
| ¡Marcianos al ataque! (1996) | 22.1 | 5.2 | 24 | 97.6/95.06 | 97.31/94.34 | 0 | EN EL NAS 01-01 10:40 |
| Quiero Matar a mi Jefe 2 (2014) | 25.7 | 4.5 | 24 | 97.28/94.29 | 96.65/93.64 | 0 | EN EL NAS 01-01 11:58 |
| Duna (2021) | 31.5 | 3.9 | 24 | 94.48/90.36 | 95.37/89.61 | 0 | EN EL NAS 01-01 13:13 |
| El regreso del Jedi (1983) | 43.6 | 8.7 | 24 | 95.7/89.57 | 95.05/90.89 | 0 | EN EL NAS 01-01 14:25 |
<!-- TANDA FIN -->

**Tope de la tanda 2 (01-01-2027, decision de la ventana PADRE, no de Ronald):** una pelicula pasa si el calculo queda en 60 % o menos de la original y ahorra al menos 4 GB. Antes pedia la mitad, tope que puso la misma ventana. La calidad aprobada por Ronald (CQ 24) y los controles no cambian. Mentiras (51 %) entra; Watchmen (82 %) sigue fuera.

<!-- TANDA2 INICIO -->
## TANDA 2 «LIVIANA» (avance automatico, 02-01-2027 08:21)
Programa: herramientas_compresion/tanda.py; trabajo en la portatil: AppData/Local/Temp/pelis8 (tanda.txt). Para seguir si se corto: correr tanda.py otra vez (la 2: tanda.py 2). No borra ninguna original.

| Pelicula | Original GB | Liviana GB | CQ | Parecido final (prom/peor 1 %) | En la prueba dificil | Avisos de dano | Estado |
|---|---|---|---|---|---|---|---|
| Watchmen, los vigilantes - Ultimate Edition (2009) | 16.5 |  |  |  | / | 0 | APARTADA: bajaba solo al 82 %, viene a 60 cuadros por segundo; la original se queda como esta |
| Mentiras verdaderas (1994) | 13.2 | 7.0 | 24 | 98.98/94.6 | 98.22/92.37 | 0 | EN EL NAS 01-01 17:58 |
| Thunderbolts (2025) | 11.4 | 4.9 | 24 | 97.34/91.49 | 96.4/92.13 | 0 | EN EL NAS 01-01 18:46 |
| Spider-Man - A través del Spider-Verso (2023) | 11.4 |  | 22 |  | 96.2/85.67 | 0 | APARTADA: cumple con CQ 22, pero pesaria 7.9 GB, mas del tope de 6.8 |
| Ne Zha 2 - El Renacer del Alma (2025) | 11.1 |  |  |  | / | 0 | APARTADA: no conviene (pide 60 % o menos y ahorrar 4 GB): quedaria en 6.7 GB (61 % de la original), 24.0 cuadros por segundo |
| Inframundo 3 - La rebelión de los Lycans (2009) | 8.1 |  |  |  | / | 0 | APARTADA: no conviene (pide 60 % o menos y ahorrar 4 GB): quedaria en 5.6 GB (70 % de la original), 59.9 cuadros por segundo |
| Juegos diabólicos (1982) | 11.6 | 6.0 | 24 | 96.19/90.8 | 96.92/86.45 | 0 | EN EL NAS 02-01 07:54 |
| Alien vs. Depredador (2004) | 10.0 |  |  |  | / | 0 | APARTADA: ni con CQ 18 llega al parecido pedido |
| Five Nights at Freddy's (2023) | 6.8 |  | 24 |  | 95.89/90.08 | 0 | elegido CQ 24 |
| Inframundo 5 - Guerras de sangre (2016) | 7.5 |  |  |  | / |  | copiada |
<!-- TANDA2 FIN -->

## TANDA DE LA PC DE ESCRITORIO (01-01-2027, 22:10)
Ronald pidió convertir también aquí. Solo sin Dota: `tanda_pc.py` corta todo lo suyo al aparecer dota2.exe (0,09 s en la prueba; mira cada 3 s) y retoma 2 minutos después de cerrarlo.
- Son de esta PC el segundo y el tercer filme del hombre arácnido y el de Pixar de 2017 (claves arana2, arana3 y coco). La portátil no las toma.
- Tarea de Windows «Peliculas livianas PC (sin Dota)». Avance: AppData/Local/peliculas_pc/avance.txt. Parar: crear ahí el archivo PARAR.
- No borra originales. Al terminar cada una, PADRE comprueba y borra según la regla de Ronald.
- 01-01 22:31: arana2 DESCARTADA: quedaba en 9,4 GB (61 % de la original; el límite es 60 %). Su original sigue igual en el NAS.
- 01-01 23:00: Ronald pidió apagar las dos PC. Aquí se termina coco y la tanda para; al prender e iniciar sesión sigue sola con arana3.

## TANDA DE LA PORTÁTIL: CÓMO SEGUIR (01-01-2027, 23:05)
Ronald pidió apagar las dos PC. Aquí se termina La Odisea y la tanda para; NO sigue sola al prender.
- Para seguir: borrar `AppData/Local/Temp/pelis8/PARAR` y correr, desde esa carpeta, `Python314 -B -X utf8 herramientas_compresion/tanda.py 2`. Lo hecho no se repite.
- Siguen, en orden: Spider-Verso, Ne Zha 2, Inframundo 3 (ya copiadas), Juegos diabólicos y Alien vs. Depredador (Poltergeist y Fairy Tail pasaron a la PC grande el 02-01). Lista de respaldo: `herramientas_compresion/tanda2.json`. Sus originales siguen en el NAS.
- Si Windows limpia Temp, solo hay que volver a copiarlas; no se pierde nada.
- Con el sí de Ronald (01-01, 22:36) se borraron de la portátil las 8 originales cuya liviana está en el NAS: Deadpool, Duna, El regreso del Jedi, Quiero matar a mi jefe 2, Marcianos al ataque, Ne Zha, Mentiras verdaderas y Thunderbolts. De esas ya no hay original.
- La original de La Odisea no se borra hasta que Ronald vea la liviana en su tele. Superman y Scary Movie esperan eso.
- 01-01 23:22: coco EN EL NAS: 13,5 a 5,35 GB, parecido 97,0 y peor 1 % 94,1, misma duración. PADRE recalculó la huella (igual) y borró la original a las 23:23.
- Tanda de la PC parada limpia a las 23:23. Falta arana3 (sigue sola al iniciar sesión).
- 02-01 00:11: La Odisea QUEDO EN EL NAS (02-01 00:11): liviana 19002101922 bytes (19.00 GB) de 91,84; parecido promedio 98.77, peor 1 % 94.14 (264 cuadros; medidor no hecho para HDR); dura 10355.72 s (2 h 52 min); 248289 cuadros; huella SHA-256 2ddf3010067deec816263e4695f9fee7dff4795f728177b397bcc3e39b65bcb6, comparada igual en el NAS. Su original sigue en el NAS: NO se borra hasta que Ronald la vea en su tele.

## REPARTO 02-01-2027 (06:52): UN SOLO DUEÑO POR PELÍCULA
Ronald, en la PC grande: «el de peliculas siento que tu tambien puedes hacer eso, hay potencia suficiente entre mis dispositivos».
- PORTÁTIL: Juegos diabólicos y Alien vs. Depredador (esta ya había empezado a copiarse a las 06:50).
- PC GRANDE: arana3, Poltergeist Activity y Fairy Tail Dragon Cry. La portátil no las toma: fuera de tanda2.json (respaldo .antes_ceder_0201). En la tabla de la tanda 2 salen como apartadas «la hace la PC grande»: eso no quiere decir que no convenga achicarlas.
- La PC grande empieza con esas dos solo cuando PADRE le dé el pase.

## PC GRANDE, 02-01-2027 (07:10)
- arana3 DESCARTADA a las 07:09: quedaba en 10,6 GB (87 % de la original; el límite es 60 %). Su original sigue igual en el NAS.
- tanda_pc.py ahora acepta las dos cedidas (Poltergeist y Fairy Tail); pasó su prueba. Respaldo: tanda_pc.py.antes_cedidas_0201. Relanzada a las 07:09; sigue la copia de Poltergeist desde 4,5 GB.
- En preparación, sin instalar: copiar, achicar y subir a la vez. Estado y pendientes: _AGENTES_CENTRAL/relevos/4776b81f.md.

## MEJORAS DE tanda.py, PROBADAS Y SIN INSTALAR (02-01-2027, 07:42)
- Subida en fila propia y peso con 6 trozos antes de copiar la pelicula entera. Copia: herramientas_compresion/tanda_subida_aparte_0201.py; pruebas: herramientas_compresion/mejoras_0201. Se instala al terminar la tanda de la portatil y despues de avisar a la PC grande. Detalle: _AGENTES_CENTRAL/relevos/punto_669e6c0b.md.

## LISTA PARA LA TANDA SIGUIENTE (medida el 02-01-2027, sin repartir: la reparte PADRE)
Prueba corta: 6 trozos de 10 s leídos del NAS, CQ 24. Falta la prueba de calidad de cada una. Datos: _AGENTES_CENTRAL/_pedidos_taller/madres_0201/peliculas_pc/muestras.json.
- PASAN (6), ahorro esperado 28.2 GB:
  - Toy Story 5 (2026): 8.4 a 2.7 GB (32 %), ahorra 5.7
  - Five Nights at Freddy's (2023): 6.8 a 2.0 GB (30 %), ahorra 4.8
  - Scream 2 Grita y vuelve a Gritar (1997): 8.2 a 3.6 GB (44 %), ahorra 4.6
  - Hope El primer impacto (2026): 10.6 a 6.1 GB (57 %), ahorra 4.5
  - Inframundo 5 - Guerras de sangre (2016): 7.5 a 3.1 GB (42 %), ahorra 4.4
  - Alien³ (1992): 7.8 a 3.6 GB (46 %), ahorra 4.2
- CERCA DEL LÍMITE (4); esta prueba da más alto que la del programa (67 % contra 61 % en arana2):
  - Scream 7 (2026): 7.8 a 3.9 GB (49 %), ahorra 4.0
  - La sociedad de la nieve (2023): 9.6 a 5.8 GB (60 %), ahorra 3.9
  - Anaconda (2025): 7.1 a 3.4 GB (47 %), ahorra 3.8
  - Terror en la niebla (2005): 8.9 a 5.5 GB (61 %), ahorra 3.4
- NO CONVIENEN (19): El hombre araña 2 (2004) 67 %; La bella durmiente (1959) 60 %; Supergirl (2026) 54 %; El tiempo contigo (2019) 78 %; Alien La resurrección (1997) 67 %; Aliens El Regreso (1986) 77 %; Scream 6 (2023) 75 %; Inframundo 4 - El despertar (2012) 70 %; Inframundo 3 - La rebelión de los Lycans (2009) 75 %; Alien El Octavo Pasajero (1979) 72 %; Alien vs. Depredador 2 (2007) 74 %; Proyecto Fin del Mundo (2026) 79 %; Eternals (2021) 84 %; Inframundo - La Evolución (2006) 86 %; Aladdín y el rey de los ladrones (1996) 87 %; X-Men - The Last Stand (2006) 89 %; El hombre araña (2002) 91 %; Mulan - Ascenso de una guerrera (2009) 106 %; Inframundo (2003) 129 %

- 02-01-2027 08:02 · Juegos diabólicos (1982): liviana comprobada (huella, tamaño, duración, cuadros, control sin fallas); original BORRADA del NAS (11,6 GB). La copia de la portátil no se toca.

## PC grande · tres filas, probada en copia (02-01-2027 08:15) · INSTALADA 08:26 con el sí de Ronald
- Archivo: herramientas_compresion/tanda_pc_tres_filas_0201.py (se instala con el nombre tanda_pc.py, con respaldo, cuando no haya una conversión a medias). Sus pruebas (--probar, 10) BIEN; comprobación extra: _pedidos_taller/madres_0201/peliculas_pc/paso_tres_filas.py (copiarlo junto al programa como paso.py).
- Cola nueva: Toy Story 5, Scream 2, Hope y Alien³ (reservadas en reservas_pc). Las sigue solo la versión nueva: la que corre termina en Fairy Tail.
- Toy Story 5 y Alien³ tienen la original protegida (la cuenta SSH no la lee): se copian por \\RONNAS\video sin cambiar permisos y sin medición previa. Quitar la protección y borrar: Ronald dijo sí SOLO para Alien³ y solo con la liviana comprobada; para Toy Story 5 falta preguntar.
- Sin probar todavía contra el NAS en esta versión: la medición previa integrada (la de la portátil sí: Hope 6,1 GB, 57 %, 12 min) y la subida.
- Ojo: ffprobe por la red da mal el tamaño de archivos de más de 8 GB; el tamaño se pide siempre al NAS.

- 02-01-2027 08:30 · Poltergeist Activity (2015), PC grande: liviana comprobada por PADRE (huella d132da63… igual en el NAS, 6053,28 s, 145132 cuadros, 3 audios, subtítulo, parecido 96,3 / 90,7, sin fallas); original BORRADA del NAS (9,0 GB).
- Instalada 02-01 08:26 (respaldo tanda_pc.py.antes_tres_filas_0201; vuelta atrás: crear PARAR en AppData/Local/peliculas_pc, esperar que cierre, copiar el respaldo encima, borrar PARAR y correr la tarea). Poltergeist subida 08:26 (4,01 de 9,0 GB). Falta mirar la primera subida de la versión nueva.
