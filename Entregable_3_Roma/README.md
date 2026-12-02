# Entregable 3: conversión a RDF y carga en GraphDB

Jean Iñiguez y Erick Toledo · Interoperabilidad de Datos · UTPL

Esta carpeta puede mantenerse dentro de la carpeta principal Entregable_2_Roma. El script también admite los dos entregables en carpetas hermanas. No hace falta volver a descargar ni enviar un ZIP.

## Archivos

| Archivo o carpeta | Contenido |
|---|---|
| convertir_rdf.py | Convierte las cinco tablas base completas, valida Turtle y permite cargar y verificar GraphDB. |
| requirements.txt | RDFLib y requests. |
| 04_Informe_Proyecto_Roma.html | Informe de las tres fases, resultados RDF, conteos por clase y estado de GraphDB. |
| datos_rdf/ | Diez Turtle, conteos_clases.csv y resumen_rdf.json. |
| evidencias/ | Estado real de la carga y lugar para las capturas de GraphDB. |

La tabla places_weather_current no se convierte nuevamente: es una unión de las tablas base y duplicaría entidades.

## Ejecutar la conversión

Desde esta carpeta, con Python 3.11 o 3.12:

    python -m pip install -r requirements.txt
    python convertir_rdf.py

El script detecta los CSV en ../datos cuando esta carpeta está dentro del proyecto. Si los entregables están en carpetas hermanas, utiliza ../Entregable_2_Roma/datos. Para indicar otra ubicación:

    python convertir_rdf.py --entrada "ruta/Entregable_2_Roma" --salida datos_rdf

Las fechas y valores corresponden a la captura del 17 de noviembre de 2026. No se consulta de nuevo a las fuentes para convertirlos.

## Resultado comprobado

- 1.722.409 triples de datos y 106 triples del modelo.
- 220.602 recursos distintos descritos en los datos.
- 12.640 lugares y 72 puntos meteorológicos.
- 97.355 observaciones y 97.355 resultados con unidad.
- Los diez Turtle se leyeron con RDFLib. Los conteos y las huellas están en resumen_rdf.json.

Los pronósticos se dividen en cuatro archivos de dos días para mantener tamaños manejables. Los instantes y los intervalos compartidos se describen una sola vez.

## Cargar en GraphDB

La carga real está pendiente. La conexión al puerto 7200 fue bloqueada por los permisos de esta sesión y no se generaron capturas ficticias.

1. Abre GraphDB en http://localhost:7200/.
2. En Setup → Repositories, crea un repositorio GraphDB vacío con ID roma_turismo_20261117. Usa ruleset empty para comparar los tipos explícitos.
3. Desde una terminal normal de tu equipo, dentro de esta carpeta, ejecuta:

       python convertir_rdf.py --solo-cargar

4. El script comprobará que el repositorio esté vacío, cargará los diez Turtle y contrastará los totales de clases y triples.
5. Si termina correctamente, evidencias/ contendrá conteos_graphdb.csv y estado_graphdb.json con verificacion=true.
6. En GraphDB, guarda las capturas reales del grafo y de los conteos indicadas en evidencias/LEEME.md.

Para otro servidor o repositorio:

    python convertir_rdf.py --solo-cargar --servidor http://localhost:7200 --repositorio otro_repositorio

Para convertir y cargar en una sola ejecución:

    python convertir_rdf.py --cargar-graphdb

El cargador no elimina datos ni utiliza repositorios que ya contienen información. Si una carga se interrumpe después de importar algún archivo, queda registrada como incompleta; usa un repositorio nuevo y vacío para repetirla.

## Cómo se representa el RDF

- Un lugar conserva su URI OSM, su categoría, sus atributos y sus coordenadas.
- ex:weatherPoint enlaza el lugar con el punto de consulta.
- Cada variable meteorológica no nula produce una sosa:Observation.
- sosa:hasResult enlaza el valor numérico y su unidad.
- La hora de validez y la de descarga se mantienen separadas.
- Las sumas y máximos usan intervalos; las variables instantáneas usan instantes.
- El histórico conserva el offset fijo de la respuesta de Open-Meteo, sin inventar límites diarios diferentes.
- Se reutilizan Schema.org, SOSA, OWL-Time, PROV-O y Dublin Core.

Los conteos locales no se presentan como resultados de GraphDB. El informe marca expresamente las evidencias que faltan para completar el enunciado.

Fuentes: © OpenStreetMap contributors, ODbL 1.0; Open-Meteo, CC BY 4.0.

