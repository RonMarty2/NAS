# Plan: faltantes confiables y catálogo claro

Estado: HECHO el 2026-11-30 (Ronald eligió A: las dos fases juntas). Falta actualizar la app en el NAS
y comprobar Supernatural. Resultado en `BITACORA.md`.

## Pedido
«Supernatural no está completo y en mi NAS Organizer no sale; algún buscador; mi catálogo no se ve bien para saber lo que tengo».

## Diagnóstico (comprobado en la app y en el código)
- `series_progress` (`app/catalog.py:1806`) salta las series sin lista de temporadas de TMDB en caché.
  Faltantes (`build_missing`, `catalog.py:452`) usa solo ese resultado: las omite sin avisar.
- La lista solo se descarga con «Actualizar datos» (`app/main.py:1177`); mover o escanear no la pide.
- En la app: Supernatural (320) y Full Metal Panic (61) sin lista, de 23 series de la carpeta series.
  Supernatural solo aparece en la vista «Por carpeta».
- Error de la misma clase (`catalog.py:1817-1837`): capítulos numerados por encima del total de la
  temporada restan faltantes y pueden ocultar una serie incompleta.
- `catalog.py:1735`: lo movido cuenta como «lo tienes» aunque después se haya borrado.
- `/catalog` pesa 1,3 MB: 550 tarjetas y 1.635 imágenes en una página. Ya hay buscador
  (`catalog.html:65`), debajo de la cabecera y las cifras; Faltantes no tiene.

## Fase 1: faltantes confiables
1. Pedir la lista de temporadas sola al mover, al escanear y al abrir Faltantes (en segundo plano,
   solo las series que no la tengan).
2. Nunca ocultar: una serie sin datos sale como «Sin revisar», con botón para revisarla.
3. Contar faltantes por número de capítulo; lo borrado deja de contar.
4. Aviso «faltan N» en la tarjeta de la bandeja, antes de mover.
5. Casos a las pruebas (`tests/`). Control: Supernatural muestra T1 19-22, T5 21-22, T12 21-23.

## Fase 2: catálogo para saber qué tengo
- Buscador fijo arriba (películas y series), también en Faltantes.
- Pestañas: Series · Películas · Sagas · Por revisar (sin reconocer, duplicados) · Descubrir.
- Se carga solo la pestaña abierta.
- Series en cuadrícula con estado: Completa / Faltan N / Sin revisar; filtro «solo incompletas».
- Botones de mantenimiento a un menú aparte. Usable en el celular.

```
[ Buscar película o serie...                    ]
 Series 23 | Películas | Sagas | Por revisar | Descubrir
 (Todas) (Incompletas) (Sin revisar)
 [póster]        [póster]        [póster]
 Supernatural    Dr. House       Aída
 Faltan 9        Completa        Faltan 1
```

## Publicación
Una sola actualización de la app en el NAS (método de 4 pasos, `BITACORA.md` §5).
