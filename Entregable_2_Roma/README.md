# Entregable 2: turismo y clima de Roma

Jean Iñiguez y Erick Toledo · Interoperabilidad de Datos · UTPL

Se obtienen lugares de OpenStreetMap y datos meteorológicos de Open-Meteo. Esta versión concentra el trabajo en un script y conserva los resultados de la captura original del 17 de noviembre de 2026.

## Qué contiene

| Archivo | Para qué sirve |
|---|---|
| extraer.py | Consulta las API, limpia, integra y guarda los datos. |
| requirements.txt | Las cuatro dependencias de Python. |
| 02_Extraccion_Roma.html | Explica el código y termina con tablas y gráficas de los datos extraídos. |
| 03_Modelo_Datos_Roma.html | Modelo visual corregido: clases, atributos, tipos, relaciones y cardinalidades; correspondencia completa CSV → RDF. |
| modelo.ttl | Declaraciones RDFS de las clases y propiedades propias del modelo. |
| datos/ | Seis CSV, una captura comprimida de las fuentes y un resumen JSON. |

Los HTML se abren directamente en el navegador y funcionan sin Internet. El código ejecutable es extraer.py; el script no crea notebooks ni genera HTML. Se entrega CSV, una de las alternativas aceptadas en el enunciado.

## Ejecutar

Desde esta carpeta, con Python 3.11 o 3.12:

    python -m pip install -r requirements.txt
    python extraer.py

El último comando consulta las API y actualiza datos/. No necesita claves API. Para guardar una nueva consulta sin sustituir la captura entregada:

    python extraer.py --salida datos_nuevos

Para reproducir la captura guardada sin conectarse a Internet:

    python extraer.py --reprocesar

Para elegir otra captura y otra salida:

    python extraer.py --reprocesar --captura datos/captura_fuentes.zip --salida comprobacion

Una consulta nueva puede cambiar las cantidades, fechas y valores. El mismo resultado exacto se obtiene reprocesando las respuestas guardadas, no solicitando un pronóstico nuevo. Los HTML documentan la captura incluida; no se actualizan al ejecutar el script.

## Resultados comprobados

| CSV | Filas | Columnas |
|---|---:|---:|
| osm_places | 12640 | 33 |
| weather_points | 72 | 10 |
| weather_current | 72 | 12 |
| weather_hourly | 13824 | 12 |
| weather_history_daily | 31 | 12 |
| places_weather_current | 12640 | 44 |

Se ejecutó el reprocesamiento y se compararon sus seis CSV con el paquete anterior: todos coinciden byte por byte. resumen.json guarda los SHA-256, los recuentos y la cobertura. La descarga nueva no pudo comprobarse en esta sesión por un fallo DNS; no se presenta el reprocesamiento como una nueva consulta.

## Cómo entender el código

1. obtener_fuentes consulta lugares, construye los puntos y descarga el clima.
2. limpiar_lugares normaliza espacios y valida coordenadas e identificadores.
3. agrupar_puntos asigna cada lugar a un punto de consulta de 0,05°.
4. normalizar_clima convierte las respuestas en tablas y distingue validez de descarga.
5. procesar comprueba unidades, claves y cobertura; une las tablas por point_id.
6. guardar escribe los CSV, la captura y el resumen.

Un dato ausente queda vacío. Se conservan las etiquetas originales, los horarios OSM y los distintos valores de accesibilidad. Los puntos de consulta no son estaciones físicas.

## Qué se simplificó

Se sustituyeron src/, scripts/, notebooks/, reports/ y model/ por los archivos de la tabla inicial. Se conserva una captura en lugar de tres y se evita duplicar los CSV como SQLite y SQL. Las respuestas originales siguen dentro de captura_fuentes.zip, con sus URL, parámetros, fechas y huellas. Los resultados de las doce preguntas de competencia se podrán consultar sobre el grafo en la siguiente etapa.

La muestra RDF antigua no se incluye como si fuera el RDF completo. Para el entregable 3 se deben convertir las cinco tablas base, cargar el resultado en GraphDB y obtener de esa carga real las imágenes y los totales por clase. places_weather_current es una unión de datos existentes y no debe duplicar entidades.

## Aviso para la recalificación

Mensaje propuesto para enviar después de adjuntar la corrección:

> Buenas noches, profesora. Adjunto la corrección del segundo entregable. Completamos el modelo visual con los atributos de las clases, sus tipos de datos, relaciones y cardinalidades. También simplificamos el código de extracción y limpieza y actualizamos su explicación en HTML. Le informo para que pueda revisar el nuevo modelo y considerar la recalificación. Gracias.

## Fuentes

© OpenStreetMap contributors: https://www.openstreetmap.org/copyright  
Open-Meteo: https://open-meteo.com/en/licence

La implementación y su revisión contaron con asistencia de IA, como se indicó en la versión anterior.

