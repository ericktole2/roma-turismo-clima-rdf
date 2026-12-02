"""Convierte los CSV completos de Roma a RDF Turtle y permite cargarlos en GraphDB."""
import argparse
import csv
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests
from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, XSD
from rdflib.store import Store

CARPETA = Path(__file__).resolve().parent
BASE = "https://example.org/roma/"
EX, SCHEMA = Namespace(BASE), Namespace("https://schema.org/")
SOSA = Namespace("http://www.w3.org/ns/sosa/")
TIME = Namespace("http://www.w3.org/2006/time#")
PROV = Namespace("http://www.w3.org/ns/prov#")
DCT = Namespace("http://purl.org/dc/terms/")
PREFIJOS = {"ex": EX, "schema": SCHEMA, "sosa": SOSA, "time": TIME,
            "prov": PROV, "dct": DCT, "rdf": RDF, "rdfs": RDFS, "xsd": XSD}
NOMBRES = ["osm_places", "weather_points", "weather_current", "weather_hourly", "weather_history_daily"]
ACTUAL = ["temperature_2m", "precipitation", "rain", "weather_code", "wind_speed_10m", "wind_gusts_10m"]
HORARIO = ACTUAL + ["precipitation_probability"]
DIARIO = ["temperature_2m_max", "temperature_2m_min", "precipitation_sum",
          "wind_speed_10m_max", "wind_gusts_10m_max"]
VARIABLES = {
    "temperature_2m": ("Temperatura a 2 m", "°C"),
    "precipitation": ("Precipitación acumulada", "mm"),
    "rain": ("Lluvia acumulada", "mm"),
    "weather_code": ("Condición meteorológica WMO", "WMO code"),
    "wind_speed_10m": ("Velocidad del viento a 10 m", "km/h"),
    "wind_gusts_10m": ("Ráfaga máxima a 10 m", "km/h"),
    "precipitation_probability": ("Probabilidad de precipitación", "%"),
    "temperature_2m_max": ("Temperatura máxima diaria", "°C"),
    "temperature_2m_min": ("Temperatura mínima diaria", "°C"),
    "precipitation_sum": ("Precipitación total diaria", "mm"),
    "wind_speed_10m_max": ("Velocidad máxima diaria del viento", "km/h"),
    "wind_gusts_10m_max": ("Ráfaga máxima diaria", "km/h"),
}
TIPOS_LUGAR = {"museo": SCHEMA.Museum, "galeria": SCHEMA.ArtGallery, "hotel": SCHEMA.Hotel,
               "hostal": SCHEMA.Hostel, "casa_huespedes": SCHEMA.LodgingBusiness,
               "restaurante": SCHEMA.Restaurant, "cafeteria": SCHEMA.CafeOrCoffeeShop,
               "bar": SCHEMA.BarOrPub, "pub": SCHEMA.BarOrPub, "iglesia": SCHEMA.Church,
               "parque": SCHEMA.Park, "teatro": SCHEMA.PerformingArtsTheater}
TIPOS_CLIMA = {"current_model": EX.CurrentModelObservation, "forecast": EX.ForecastObservation,
              "historical_model": EX.HistoricalModelObservation}
ACUMULADAS = {"precipitation", "rain", "precipitation_probability", "wind_gusts_10m"}


# 1. Leer y comprobar los datos de entrada.
def leer_csv(ruta):
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        return list(csv.DictReader(archivo))


def escribir_csv(ruta, columnas, filas):
    with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
        escritor = csv.writer(archivo, lineterminator="\n")
        escritor.writerow(columnas)
        escritor.writerows(filas)


def huella(ruta):
    with ruta.open("rb") as archivo:
        return hashlib.file_digest(archivo, "sha256").hexdigest()


def fecha(valor):
    resultado = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    if resultado.tzinfo is None:
        raise ValueError(f"Fecha sin zona horaria: {valor}")
    return resultado.astimezone(timezone.utc)


def decimal(valor):
    numero = Decimal(str(valor))
    if not numero.is_finite():
        raise ValueError(f"Número no finito: {valor}")
    return Literal(format(numero, "f"), datatype=XSD.decimal)


def cadena(valor):
    return Literal(valor, datatype=XSD.string) if valor not in ("", None) else None


def booleano(valor):
    if valor == "":
        return None
    if valor.lower() not in {"true", "false"}:
        raise ValueError(f"Booleano inválido: {valor}")
    return Literal(valor.lower() == "true", datatype=XSD.boolean)


def fecha_literal(valor):
    return Literal(fecha(valor).isoformat(), datatype=XSD.dateTime)


def enlace(valor):
    """Los sitios web sin una URL absoluta se conservan solo en osmTags."""
    if not valor:
        return None
    partes = urlsplit(valor)
    if partes.scheme not in {"http", "https"} or not partes.netloc or re.search(r"\s", valor):
        return None
    return URIRef(quote(valor, safe=":/?#[]@!$&'()*+,;=%-._~"))


def uri(tipo, *partes):
    return URIRef(BASE + tipo + "/" + "/".join(quote(str(p), safe="-_.~") for p in partes))


def entradas(carpeta):
    datos = carpeta / "datos"
    resumen = json.loads((datos / "resumen.json").read_text(encoding="utf-8"))
    for nombre, esperado in resumen["sha256_csv"].items():
        if huella(datos / nombre) != esperado:
            raise ValueError(f"El CSV cambió desde la extracción: {nombre}")
    with zipfile.ZipFile(datos / "captura_fuentes.zip") as archivo:
        captura = json.loads(archivo.read("captura.json"))
    for nombre, respuesta in captura["respuestas"].items():
        contenido = respuesta["contenido"].encode("utf-8")
        if hashlib.sha256(contenido).hexdigest() != respuesta["meta"]["sha256"]:
            raise ValueError(f"Respuesta original modificada: {nombre}")
    tablas = {n: leer_csv(datos / f"{n}.csv") for n in NOMBRES}
    for nombre, filas in tablas.items():
        if len(filas) != resumen["tablas"][nombre]["filas"]:
            raise ValueError(f"Cantidad de filas inesperada: {nombre}")
    return tablas, captura, resumen


def validar_entradas(tablas):
    puntos = {r["point_id"] for r in tablas["weather_points"]}
    if len(puntos) != len(tablas["weather_points"]):
        raise ValueError("Puntos duplicados.")
    claves = {"osm_places": ["place_id"], "weather_current": ["point_id", "time_utc"],
              "weather_hourly": ["point_id", "time_utc"],
              "weather_history_daily": ["point_id", "date_local"]}
    for tabla, campos in claves.items():
        vistos = set()
        for fila in tablas[tabla]:
            clave = tuple(fila[c] for c in campos)
            if clave in vistos or not all(clave):
                raise ValueError(f"Clave vacía o duplicada en {tabla}: {clave}")
            vistos.add(clave)
            if fila["point_id"] not in puntos:
                raise ValueError(f"Punto desconocido: {fila['point_id']}")
    for fila in tablas["osm_places"]:
        if fila["place_id"] != f"osm_{fila['osm_type']}_{fila['osm_id']}":
            raise ValueError("Identificador OSM inconsistente.")
        json.loads(fila["tags_json"])
    for tabla, lat, lon in [("osm_places", "lat", "lon"),
                            ("weather_points", "requested_lat", "requested_lon"),
                            ("weather_points", "model_lat", "model_lon"),
                            ("weather_history_daily", "model_lat", "model_lon")]:
        for fila in tablas[tabla]:
            a, b = Decimal(fila[lat]), Decimal(fila[lon])
            if not a.is_finite() or not b.is_finite() or not (-90 <= a <= 90 and -180 <= b <= 180):
                raise ValueError(f"Coordenadas inválidas en {tabla}")


# 2. Escribir Turtle sin mantener millones de triples en memoria.
class Turtle:
    def __init__(self, carpeta):
        self.carpeta = carpeta
        self.archivos = {}
        self.triples = Counter()
        self.sujetos = set()
        self.clases = defaultdict(set)
        self.instantes = {}
        self.intervalos = {}
        self.cabecera = f"@base <{BASE}> .\n" + "".join(
            f"@prefix {p}: <{n}> .\n" for p, n in PREFIJOS.items()) + "\n"

    def termino(self, valor):
        if isinstance(valor, Literal):
            tipo = valor.datatype
            sufijo = "^^" + self.termino(tipo) if tipo else ""
            if valor.language:
                sufijo = "@" + valor.language
            return json.dumps(str(valor), ensure_ascii=False) + sufijo
        texto = str(valor)
        for prefijo, espacio in PREFIJOS.items():
            if texto.startswith(str(espacio)):
                local = texto[len(str(espacio)):]
                if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", local):
                    return f"{prefijo}:{local}"
        return "<" + (texto[len(BASE):] if texto.startswith(BASE) else texto) + ">"

    def nodo(self, archivo, sujeto, propiedades):
        if sujeto in self.sujetos:
            raise ValueError(f"Recurso emitido dos veces: {sujeto}")
        self.sujetos.add(sujeto)
        pares = list(dict.fromkeys((p, o) for p, o in propiedades if o is not None))
        if archivo not in self.archivos:
            self.archivos[archivo] = (self.carpeta / archivo).open("w", encoding="utf-8", newline="\n")
            self.archivos[archivo].write(self.cabecera)
        salida = self.archivos[archivo]
        salida.write(self.termino(sujeto) + "\n    " + " ;\n    ".join(
            self.termino(p) + " " + self.termino(o) for p, o in pares) + " .\n\n")
        self.triples[archivo] += len(pares)
        for p, o in pares:
            if p == RDF.type:
                self.clases[str(o)].add(str(sujeto))

    def geo(self, archivo, sujeto, latitud, longitud):
        coordenadas = URIRef(str(sujeto) + "/geo")
        self.nodo(archivo, coordenadas, [(RDF.type, SCHEMA.GeoCoordinates),
                  (SCHEMA.latitude, decimal(latitud)), (SCHEMA.longitude, decimal(longitud))])
        return coordenadas

    def instante(self, momento):
        texto = momento.astimezone(timezone.utc).isoformat()
        if texto not in self.instantes:
            sujeto = uri("time", "instant", int(momento.timestamp()))
            self.nodo("01_metadatos_y_tiempos.ttl", sujeto, [
                (RDF.type, TIME.Instant), (TIME.inXSDDateTimeStamp, Literal(texto, datatype=XSD.dateTimeStamp))])
            self.instantes[texto] = sujeto
        return self.instantes[texto]

    def intervalo(self, inicio, fin):
        clave = (int(inicio.timestamp()), int(fin.timestamp()))
        if fin <= inicio:
            raise ValueError("Intervalo sin duración positiva.")
        if clave not in self.intervalos:
            sujeto = uri("time", "interval", *clave)
            self.nodo("01_metadatos_y_tiempos.ttl", sujeto, [(RDF.type, TIME.Interval),
                      (TIME.hasBeginning, self.instante(inicio)), (TIME.hasEnd, self.instante(fin))])
            self.intervalos[clave] = sujeto
        return self.intervalos[clave]

    def cerrar(self):
        for archivo in self.archivos.values():
            archivo.close()


def metadatos(salida, tablas, captura, identificador):
    fuentes = {}
    urls = {"osm_places": "https://www.openstreetmap.org/",
            "weather_current": "https://api.open-meteo.com/v1/forecast",
            "weather_hourly": "https://api.open-meteo.com/v1/forecast",
            "weather_history_daily": "https://archive-api.open-meteo.com/v1/archive"}
    for nombre, url in urls.items():
        sujeto = uri("dataset", identificador, nombre)
        fuentes[nombre] = sujeto
        licencia = ("https://opendatacommons.org/licenses/odbl/1-0/" if nombre == "osm_places"
                    else "https://creativecommons.org/licenses/by/4.0/")
        descarga = max(fecha(r["retrieved_at_utc"]) for r in tablas[nombre])
        salida.nodo("01_metadatos_y_tiempos.ttl", sujeto, [
            (RDF.type, SCHEMA.Dataset), (SCHEMA.name, cadena(nombre)),
            (SCHEMA.url, URIRef(url)), (DCT.license, URIRef(licencia)),
            (PROV.generatedAtTime, fecha_literal(descarga.isoformat()))])
    procedimiento = uri("procedure", "OpenMeteoModel")
    salida.nodo("01_metadatos_y_tiempos.ttl", procedimiento, [(RDF.type, SOSA.Procedure),
                (RDFS.label, cadena("Cálculo meteorológico de Open-Meteo; no sensor físico"))])
    for variable, (nombre, _) in VARIABLES.items():
        salida.nodo("01_metadatos_y_tiempos.ttl", uri("variable", variable), [
            (RDF.type, SOSA.ObservableProperty), (SCHEMA.identifier, cadena(variable)),
            (RDFS.label, cadena(nombre))])
    return fuentes, procedimiento


# 3. Convertir lugares y puntos con los atributos del modelo validado.
def lugares_rdf(salida, filas, fuente):
    archivo = "02_lugares.ttl"
    for fila in filas:
        sujeto = uri("place", fila["place_id"])
        propiedades = [(RDF.type, EX.TourismPlace), (RDF.type, SCHEMA.Place)]
        if fila["category"] in TIPOS_LUGAR:
            propiedades.append((RDF.type, TIPOS_LUGAR[fila["category"]]))
        propiedades += [(SCHEMA.identifier, cadena(fila["place_id"])),
                        (EX.osmId, Literal(int(fila["osm_id"]), datatype=XSD.integer)),
                        (SCHEMA.geo, salida.geo(archivo, sujeto, fila["lat"], fila["lon"])),
                        (EX.weatherPoint, uri("point", fila["point_id"])),
                        (PROV.wasDerivedFrom, fuente), (PROV.wasDerivedFrom, enlace(fila["source_url"])),
                        (EX.retrievedAt, fecha_literal(fila["retrieved_at_utc"])),
                        (SCHEMA.url, enlace(fila["website"]))]
        for campo, predicado in [("name", SCHEMA.name), ("category", EX.category), ("osm_type", EX.osmType),
                                 ("address", SCHEMA.address), ("coordinate_method", EX.coordinateMethod),
                                 ("tags_json", EX.osmTags), ("opening_hours", EX.osmOpeningHours),
                                 ("wheelchair_access", EX.wheelchairAccess)]:
            propiedades.append((predicado, cadena(fila[campo])))
        for campo, predicado in [("outdoor_seating_explicit", EX.outdoorSeating),
                                 ("hotel_restaurant_explicit", EX.hotelRestaurant)]:
            propiedades.append((predicado, booleano(fila[campo])))
        for campo, predicado in [("distance_colosseum_m", EX.distanceToColosseumM),
                                 ("distance_to_query_point_m", EX.distanceToQueryPointM)]:
            propiedades.append((predicado, decimal(fila[campo])))
        salida.nodo(archivo, sujeto, propiedades)


def puntos_rdf(salida, filas, fuente):
    archivo = "03_puntos.ttl"
    for fila in filas:
        sujeto = uri("point", fila["point_id"])
        propiedades = [(RDF.type, EX.WeatherPoint), (RDF.type, SCHEMA.Place), (RDF.type, SOSA.FeatureOfInterest),
                       (SCHEMA.identifier, cadena(fila["point_id"])), (SCHEMA.name, cadena(fila["label"])),
                       (SCHEMA.geo, salida.geo(archivo, sujeto, fila["requested_lat"], fila["requested_lon"])),
                       (EX.pointKind, cadena(fila["kind"])), (EX.sourceFile, cadena(fila["raw_file"])),
                       (EX.modelLatitude, decimal(fila["model_lat"])), (EX.modelLongitude, decimal(fila["model_lon"])),
                       (EX.retrievedAt, fecha_literal(fila["retrieved_at_utc"])), (PROV.wasDerivedFrom, fuente)]
        if fila["elevation_m"] != "":
            propiedades.append((EX.modelElevationM, decimal(fila["elevation_m"])))
        salida.nodo(archivo, sujeto, propiedades)


# 4. Una observación y un resultado por cada variable meteorológica no nula.
def clima_rdf(salida, filas, variables, tabla, fuente, procedimiento, identificador, offset_historico):
    primer_dia = min(fecha(r["time_utc"]).date() for r in filas) if tabla == "weather_hourly" else None
    total = 0
    for fila in filas:
        tipo = fila["record_kind"]
        if tipo not in TIPOS_CLIMA:
            raise ValueError(f"Tipo de registro inesperado: {tipo}")
        diario = tipo == "historical_model"
        if diario:
            # Se respeta el offset fijo reportado por la API histórica.
            inicio = datetime.combine(datetime.fromisoformat(fila["date_local"]).date(), time(),
                                      timezone(timedelta(seconds=offset_historico)))
            inicio = inicio.astimezone(timezone.utc)
            fin = inicio + timedelta(days=1)
            clave = fila["date_local"]
            archivo = "06_clima_historico.ttl"
        else:
            fin = fecha(fila["time_utc"])
            clave = int(fin.timestamp())
            if tabla == "weather_hourly":
                bloque = (fin.date() - primer_dia).days // 2 + 1
                archivo = f"05_clima_horario_{bloque:02d}.ttl"
            else:
                archivo = "04_clima_actual.ttl"
        for variable in variables:
            if fila[variable] == "":
                continue
            valor = decimal(fila[variable])
            numero = valor.toPython()
            if variable.startswith(("rain", "wind_", "precipitation")) and numero < 0:
                raise ValueError(f"Valor negativo: {variable}")
            if variable == "precipitation_probability" and not (0 <= numero <= 100):
                raise ValueError("Probabilidad fuera de 0–100.")
            if variable == "weather_code" and numero not in {
                    0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67,
                    71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99}:
                raise ValueError("Código WMO desconocido.")
            sujeto = uri("observation", identificador, tipo, fila["point_id"], clave, variable)
            resultado = URIRef(str(sujeto) + "/result")
            if diario:
                temporal = salida.intervalo(inicio, fin)
            elif variable in ACUMULADAS:
                segundos = int(fila["interval_seconds"]) if tipo == "current_model" else 3600
                temporal = salida.intervalo(fin - timedelta(seconds=segundos), fin)
            else:
                temporal = salida.instante(fin)
            propiedades = [(RDF.type, SOSA.Observation), (RDF.type, TIPOS_CLIMA[tipo]),
                           (SCHEMA.identifier, cadena(str(sujeto)[len(BASE):])),
                           (EX.recordKind, cadena(tipo)), (EX.retrievedAt, fecha_literal(fila["retrieved_at_utc"])),
                           (SOSA.hasFeatureOfInterest, uri("point", fila["point_id"])),
                           (SOSA.observedProperty, uri("variable", variable)),
                           (SOSA.hasResult, resultado), (SOSA.usedProcedure, procedimiento),
                           (SOSA.phenomenonTime, temporal), (PROV.wasDerivedFrom, fuente)]
            if diario:
                propiedades += [(EX.localDate, Literal(fila["date_local"], datatype=XSD.date)),
                                (EX.timeZone, cadena(fila["timezone"])),
                                (EX.modelLatitude, decimal(fila["model_lat"])),
                                (EX.modelLongitude, decimal(fila["model_lon"]))]
            else:
                propiedades.append((EX.validTime, fecha_literal(fila["time_utc"])))
                if tipo == "current_model" and fila["interval_seconds"]:
                    propiedades.append((EX.intervalSeconds, Literal(int(fila["interval_seconds"]), datatype=XSD.integer)))
            salida.nodo(archivo, sujeto, propiedades)
            salida.nodo(archivo, resultado, [(RDF.type, SCHEMA.QuantitativeValue),
                        (SCHEMA.value, valor), (SCHEMA.unitText, cadena(VARIABLES[variable][1]))])
            total += 1
    print(f"{tabla}: {total:,} observaciones generadas.", flush=True)
    return total


# El analizador de RDFLib vuelve a leer cada archivo sin cargar todo el grafo en RAM.
class Contador(Store):
    def __init__(self):
        super().__init__()
        self.total = 0
        self.clases = defaultdict(set)

    def add(self, triple, context, quoted=False):
        sujeto, predicado, objeto = triple
        if isinstance(objeto, Literal) and objeto.ill_typed:
            raise ValueError(f"Literal RDF inválido: {objeto}")
        self.total += 1
        if predicado == RDF.type:
            self.clases[str(objeto)].add(str(sujeto))

    def __len__(self, context=None):
        return self.total


def convertir(entrada, destino):
    tablas, captura, original = entradas(entrada)
    validar_entradas(tablas)
    identificador = fecha(captura["contexto"]["reference_now_utc"]).strftime("%Y%m%dT%H%M%S%fZ")
    historico = json.loads(captura["respuestas"]["archive.json"]["contenido"])
    offset = int(historico["utc_offset_seconds"])
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destino.parent) as temporal:
        carpeta = Path(temporal)
        shutil.copyfile(entrada / "modelo.ttl", carpeta / "00_modelo.ttl")
        salida = Turtle(carpeta)
        try:
            fuentes, procedimiento = metadatos(salida, tablas, captura, identificador)
            lugares_rdf(salida, tablas["osm_places"], fuentes["osm_places"])
            puntos_rdf(salida, tablas["weather_points"], fuentes["weather_current"])
            observaciones = {}
            for nombre, variables in [("weather_current", ACTUAL), ("weather_hourly", HORARIO),
                                       ("weather_history_daily", DIARIO)]:
                observaciones[nombre] = clima_rdf(salida, tablas[nombre], variables, nombre, fuentes[nombre],
                                                  procedimiento, identificador, offset)
        finally:
            salida.cerrar()
        contador = Contador()
        detalles = []
        for ruta in sorted(carpeta.glob("*.ttl")):
            if ruta.name == "00_modelo.ttl":
                cantidad = len(Graph().parse(ruta, format="turtle"))
            else:
                print("Validando", ruta.name, flush=True)
                antes = contador.total
                Graph(store=contador).parse(ruta, format="turtle")
                cantidad = contador.total - antes
                if cantidad != salida.triples[ruta.name]:
                    raise ValueError(f"Recuento de triples diferente en {ruta.name}")
            detalles.append({"archivo": ruta.name, "triples": cantidad,
                             "bytes": ruta.stat().st_size, "sha256": huella(ruta)})
        if dict(contador.clases) != dict(salida.clases):
            raise ValueError("Los tipos RDF leídos no coinciden con los emitidos.")
        clases = {c: len(nodos) for c, nodos in sorted(contador.clases.items())}
        total_obs = sum(observaciones.values())
        if clases[str(SOSA.Observation)] != total_obs or clases[str(SCHEMA.QuantitativeValue)] != total_obs:
            raise ValueError("No hay un resultado por cada observación.")
        resumen = {
            "captura_utc": captura["contexto"]["reference_now_utc"], "identificador": identificador,
            "conversion_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "origen": str(entrada.resolve()), "entradas": {n: len(t) for n, t in tablas.items()},
            "csv_sha256": {n + ".csv": original["sha256_csv"][n + ".csv"] for n in NOMBRES},
            "recursos_distintos": len(salida.sujetos), "observaciones_por_tabla": observaciones,
            "clases_explicitas": clases, "triples_datos": contador.total,
            "triples_modelo": next(r["triples"] for r in detalles if r["archivo"] == "00_modelo.ttl"),
            "archivos": detalles, "grafo_datos": str(uri("graph", identificador, "data")),
            "grafo_modelo": str(uri("graph", identificador, "model")),
            "validacion": "Todos los Turtle se analizaron con RDFLib; claves, referencias, tipos y conteos comprobados.",
            "historia_utc_offset_seconds": offset,
            "graphdb": "Pendiente de carga y verificación real; estos conteos son locales.",
        }
        escribir_csv(carpeta / "conteos_clases.csv", ["clase", "nodos_distintos"], clases.items())
        (carpeta / "resumen_rdf.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
        destino.mkdir(parents=True, exist_ok=True)
        anteriores = [p for p in destino.glob("*.ttl") if p.name not in {d["archivo"] for d in detalles}]
        if anteriores:
            raise ValueError("Hay archivos RDF ajenos a esta conversión. Usa otra carpeta de salida.")
        for ruta in carpeta.iterdir():
            ruta.replace(destino / ruta.name)
    print(f"RDF validado: {contador.total:,} triples de datos; {len(salida.sujetos):,} recursos distintos.", flush=True)
    return resumen


# 5. Cargar en un repositorio GraphDB vacío, si se solicita expresamente.
def cargar_graphdb(carpeta, servidor, repositorio, evidencias):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", repositorio):
        raise ValueError("Identificador de repositorio inválido.")
    resumen = json.loads((carpeta / "resumen_rdf.json").read_text(encoding="utf-8"))
    for dato in resumen["archivos"]:
        if huella(carpeta / dato["archivo"]) != dato["sha256"]:
            raise ValueError(f"RDF modificado: {dato['archivo']}")
    endpoint = servidor.rstrip("/") + "/repositories/" + repositorio
    estado = {"estado": "pendiente", "servidor": servidor, "repositorio": repositorio,
              "archivos_cargados": [], "verificacion": False}
    evidencias.mkdir(parents=True, exist_ok=True)
    sesion = requests.Session()
    # No se guardan credenciales en archivos. Para un servidor protegido, usar la sesión
    # autenticada del Workbench o configurar el acceso antes de esta carga.
    try:
        consulta_vacia = "ASK { { ?s ?p ?o } UNION { GRAPH ?g { ?s ?p ?o } } }"
        respuesta = sesion.post(endpoint, data={"query": consulta_vacia, "infer": "false"},
                               headers={"Accept": "application/sparql-results+json"}, timeout=(10, 60))
        if respuesta.status_code == 404:
            raise RuntimeError("Crea primero el repositorio en GraphDB: " + repositorio + " (ruleset: empty).")
        respuesta.raise_for_status()
        if respuesta.json().get("boolean"):
            raise ValueError("El repositorio contiene datos. Elige uno vacío; no se borrará información.")
        for dato in resumen["archivos"]:
            nombre = dato["archivo"]
            contexto = resumen["grafo_modelo"] if nombre == "00_modelo.ttl" else resumen["grafo_datos"]
            print("Cargando en GraphDB:", nombre, flush=True)
            with (carpeta / nombre).open("rb") as archivo:
                respuesta = sesion.post(endpoint + "/statements", params={"context": f"<{contexto}>"},
                                        data=archivo, headers={"Content-Type": "text/turtle; charset=utf-8"},
                                        timeout=(10, 600))
                respuesta.raise_for_status()
            estado["archivos_cargados"].append(nombre)
        consulta = ("SELECT ?clase (COUNT(DISTINCT ?nodo) AS ?total) WHERE { GRAPH <"
                    + resumen["grafo_datos"] + "> { ?nodo a ?clase } } GROUP BY ?clase ORDER BY ?clase")
        respuesta = sesion.post(endpoint, data={"query": consulta, "infer": "false"},
                               headers={"Accept": "application/sparql-results+json"}, timeout=(10, 180))
        respuesta.raise_for_status()
        bindings = respuesta.json()["results"]["bindings"]
        clases = {r["clase"]["value"]: int(r["total"]["value"]) for r in bindings}
        escribir_csv(evidencias / "conteos_graphdb.csv", ["clase", "nodos_distintos"], sorted(clases.items()))
        if clases != resumen["clases_explicitas"]:
            raise ValueError("Los conteos del repositorio no coinciden con los archivos RDF.")
        for grupo in ["datos", "modelo"]:
            consulta = "SELECT (COUNT(*) AS ?total) WHERE { GRAPH <" + resumen["grafo_" + grupo] + "> { ?s ?p ?o } }"
            respuesta = sesion.post(endpoint, data={"query": consulta, "infer": "false"},
                                   headers={"Accept": "application/sparql-results+json"}, timeout=(10, 180))
            respuesta.raise_for_status()
            total = int(respuesta.json()["results"]["bindings"][0]["total"]["value"])
            if total != resumen["triples_" + grupo]:
                raise ValueError("El total de triples de GraphDB no coincide: " + grupo)
            estado["triples_" + grupo] = total
        estado.update({"estado": "cargado_y_verificado", "verificacion": True,
                       "fecha_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        print("Carga GraphDB verificada. Faltan las capturas del Workbench para el informe.", flush=True)
    except Exception as error:
        estado.update({"estado": "no_completado", "error": str(error)})
        raise
    finally:
        sesion.close()
        (evidencias / "estado_graphdb.json").write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


def entrada_por_defecto():
    """Admite el entregable 3 dentro del proyecto o junto al entregable 2."""
    principal = CARPETA.parent
    if (principal / "datos" / "resumen.json").is_file() and (principal / "modelo.ttl").is_file():
        return principal
    return principal / "Entregable_2_Roma"


def main():
    argumentos = argparse.ArgumentParser(description=__doc__)
    argumentos.add_argument("--entrada", type=Path, default=entrada_por_defecto(),
                            help="Carpeta del entregable 2.")
    argumentos.add_argument("--salida", type=Path, default=CARPETA / "datos_rdf",
                            help="Carpeta para los Turtle y sus recuentos.")
    argumentos.add_argument("--cargar-graphdb", action="store_true", help="Cargar en un repositorio GraphDB vacío.")
    argumentos.add_argument("--solo-cargar", action="store_true", help="Cargar el RDF existente sin volver a convertir.")
    argumentos.add_argument("--servidor", default="http://127.0.0.1:7200")
    argumentos.add_argument("--repositorio", default="roma_turismo_20261117")
    opciones = argumentos.parse_args()
    try:
        if not opciones.solo_cargar:
            convertir(opciones.entrada, opciones.salida)
        if opciones.cargar_graphdb or opciones.solo_cargar:
            cargar_graphdb(opciones.salida, opciones.servidor, opciones.repositorio, CARPETA / "evidencias")
    except (ValueError, RuntimeError, OSError, KeyError, requests.RequestException) as error:
        argumentos.exit(1, f"\nNo se completó el proceso: {error}\n")


if __name__ == "__main__":
    main()

