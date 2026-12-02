"""Extrae y limpia lugares y clima de Roma. Uso: python extraer.py --help."""
import argparse
import hashlib
import json
import math
import re
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

CARPETA = Path(__file__).resolve().parent
ACTUAL = ["temperature_2m", "precipitation", "rain", "weather_code",
          "wind_speed_10m", "wind_gusts_10m"]
HORARIO = ACTUAL + ["precipitation_probability"]
DIARIO = ["temperature_2m_max", "temperature_2m_min", "precipitation_sum",
          "wind_speed_10m_max", "wind_gusts_10m_max"]
UNIDADES = {"temperature_2m": "°C", "precipitation": "mm", "rain": "mm",
            "weather_code": "wmo code", "wind_speed_10m": "km/h",
            "wind_gusts_10m": "km/h", "precipitation_probability": "%",
            "temperature_2m_max": "°C", "temperature_2m_min": "°C",
            "precipitation_sum": "mm", "wind_speed_10m_max": "km/h",
            "wind_gusts_10m_max": "km/h"}
SERVIDORES_OSM = ["https://overpass-api.de/api/interpreter",
                 "https://overpass.private.coffee/api/interpreter",
                 "https://ovp.dresel.systems/api/interpreter"]
URL_PRONOSTICO = "https://api.open-meteo.com/v1/forecast"
URL_HISTORICO = "https://archive-api.open-meteo.com/v1/archive"
MALLA, DIAS, LOTE = 0.05, 8, 10
REFERENCIAS = [
    {"point_id": "coliseo", "label": "Coliseo (referencia centro)",
     "requested_lat": 41.8902, "requested_lon": 12.4922, "kind": "reference"},
    {"point_id": "vaticano", "label": "Plaza de San Pedro (referencia Vaticano)",
     "requested_lat": 41.9022, "requested_lon": 12.4573, "kind": "reference"},
]


# 1. Consultar las dos fuentes.
def consulta_overpass():
    """Q220 y admin_level=8 seleccionan el municipio de Roma, Italia."""
    filtros = [
        '["tourism"~"^(museum|gallery|hotel|hostel|guest_house|attraction|artwork)$"]',
        '["amenity"~"^(restaurant|bar|cafe|pub|arts_centre|theatre|place_of_worship)$"]',
        '["historic"~"^(archaeological_site|ruins|monument|memorial|castle)$"]',
        '["leisure"="park"]', '["place"="square"]',
    ]
    seleccion = "\n".join(f"  nwr(area.roma){f};" for f in filtros)
    return ('[out:json][timeout:180];\n'
            'area["name"="Roma"]["wikidata"="Q220"]["boundary"="administrative"]'
            '["admin_level"="8"]->.roma;\n(\n' + seleccion + '\n);\nout center tags;\n')


def descargar(sesion, url, parametros, nombre):
    """Conserva la respuesta original, su fecha, URL, parámetros y SHA-256."""
    respuesta = sesion.get(url, params=parametros, timeout=(15, 210))
    respuesta.raise_for_status()
    contenido = respuesta.content
    datos = json.loads(contenido)
    ubicaciones = datos if isinstance(datos, list) else [datos]
    for ubicacion in ubicaciones:
        if not isinstance(ubicacion, dict):
            raise ValueError(f"Respuesta inesperada en {nombre}.")
        if ubicacion.get("error") or ubicacion.get("remark"):
            raise ValueError(f"Respuesta incompleta: {ubicacion.get('reason', ubicacion.get('remark'))}")
    meta = {"file": nombre, "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "url": respuesta.url, "params": parametros, "http_status": respuesta.status_code,
            "sha256": hashlib.sha256(contenido).hexdigest(), "bytes": len(contenido)}
    return {"meta": meta, "contenido": contenido.decode("utf-8")}


def obtener_fuentes():
    """Lugares -> puntos agrupados -> clima actual/horario -> histórico."""
    ahora = pd.Timestamp.now(tz="UTC")
    respuestas = {}
    consulta = consulta_overpass()
    with requests.Session() as sesion:
        sesion.headers.update({"User-Agent": "TurismoClimaRoma-UTPL/2.0", "Accept": "application/json"})
        reintento = Retry(total=2, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                          allowed_methods=["GET"], respect_retry_after_header=True)
        sesion.mount("https://", HTTPAdapter(max_retries=reintento))
        errores = []
        for servidor in SERVIDORES_OSM:
            try:
                print("Consultando lugares:", servidor, flush=True)
                fuente = descargar(sesion, servidor, {"data": consulta}, "overpass.json")
                if not json.loads(fuente["contenido"]).get("elements"):
                    raise ValueError("Overpass no devolvió lugares.")
                respuestas["overpass.json"] = fuente
                break
            except (requests.RequestException, ValueError) as error:
                errores.append(str(error))
        else:
            raise RuntimeError("No se pudo consultar Overpass. " + " | ".join(errores))
        lugares, _ = limpiar_lugares(json.loads(fuente["contenido"]), fuente["meta"]["retrieved_at_utc"])
        _, puntos = agrupar_puntos(lugares, MALLA)
        registros = puntos.to_dict("records")
        lotes = []
        for inicio in range(0, len(registros), LOTE):
            grupo = registros[inicio:inicio + LOTE]
            nombre = f"forecast_{inicio // LOTE:03d}.json"
            parametros = {"latitude": ",".join(str(p["requested_lat"]) for p in grupo),
                          "longitude": ",".join(str(p["requested_lon"]) for p in grupo),
                          "current": ",".join(ACTUAL), "hourly": ",".join(HORARIO),
                          "forecast_days": DIAS, "timezone": "GMT", "timeformat": "unixtime",
                          "wind_speed_unit": "kmh", "temperature_unit": "celsius",
                          "precipitation_unit": "mm"}
            print(f"Consultando clima: puntos {inicio + 1} a {inicio + len(grupo)}", flush=True)
            respuestas[nombre] = descargar(sesion, URL_PRONOSTICO, parametros, nombre)
            lotes.append({"file": nombre, "point_ids": [p["point_id"] for p in grupo]})
            time.sleep(1)
        ultimo = ahora.tz_convert("Europe/Rome").date().replace(day=1) - timedelta(days=1)
        primero = ultimo.replace(day=1)
        parametros = {"latitude": 41.8902, "longitude": 12.4922,
                      "start_date": primero.isoformat(), "end_date": ultimo.isoformat(),
                      "daily": ",".join(DIARIO), "timezone": "Europe/Rome",
                      "wind_speed_unit": "kmh", "temperature_unit": "celsius", "precipitation_unit": "mm"}
        print("Consultando histórico:", primero, "a", ultimo, flush=True)
        respuestas["archive.json"] = descargar(sesion, URL_HISTORICO, parametros, "archive.json")
    contexto = {"reference_now_utc": ahora.isoformat(), "forecasts": lotes,
                "history_start": primero.isoformat(), "history_end": ultimo.isoformat(),
                "config": {"grid_degrees": MALLA, "forecast_days": DIAS, "timezone": "Europe/Rome"},
                "consulta_overpass": consulta}
    return {"contexto": contexto, "respuestas": respuestas}


# 2. Limpiar lugares sin completar información que la fuente no registra.
def texto(valor):
    if valor is None:
        return None
    return re.sub(r"\s+", " ", str(valor)).strip() or None


def distancia_m(lat1, lon1, lat2, lon2):
    """Haversine: distancia aproximada en metros entre coordenadas WGS84."""
    a1, a2 = np.radians(lat1), np.radians(lat2)
    dlat, dlon = a2 - a1, np.radians(lon2) - np.radians(lon1)
    a = np.sin(dlat / 2) ** 2 + np.cos(a1) * np.cos(a2) * np.sin(dlon / 2) ** 2
    return 6371008.8 * 2 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def categoria(etiquetas):
    categorias = {"museum": "museo", "gallery": "galeria", "hotel": "hotel", "hostel": "hostal",
                  "guest_house": "casa_huespedes", "attraction": "atractivo", "artwork": "obra_arte",
                  "restaurant": "restaurante", "bar": "bar", "cafe": "cafeteria", "pub": "pub",
                  "arts_centre": "centro_cultural", "theatre": "teatro"}
    turismo, servicio = etiquetas.get("tourism"), etiquetas.get("amenity")
    if turismo in categorias:
        return categorias[turismo]
    if servicio == "place_of_worship":
        return "iglesia" if etiquetas.get("building") in {"church", "cathedral", "chapel"} else "lugar_culto"
    if servicio in categorias:
        return categorias[servicio]
    if etiquetas.get("leisure") == "park":
        return "parque"
    if etiquetas.get("place") == "square":
        return "plaza"
    return {"archaeological_site": "sitio_arqueologico", "ruins": "ruinas", "monument": "monumento",
            "memorial": "memorial", "castle": "castillo"}.get(etiquetas.get("historic"), "otro")


def limpiar_lugares(datos, fecha):
    filas, rechazados = [], []
    for elemento in datos["elements"]:
        etiquetas = elemento.get("tags", {})
        centro = elemento if elemento["type"] == "node" else elemento.get("center", {})
        try:
            lat, lon = float(centro["lat"]), float(centro["lon"])
            if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Coordenada inválida")
        except (KeyError, TypeError, ValueError):
            rechazados.append({"osm_type": elemento.get("type"), "osm_id": elemento.get("id"),
                               "motivo": "Coordenadas ausentes o inválidas"})
            continue
        fila = {"place_id": f"osm_{elemento['type']}_{elemento['id']}",
                "osm_type": elemento["type"], "osm_id": int(elemento["id"]),
                "name": texto(etiquetas.get("name") or etiquetas.get("name:it") or etiquetas.get("name:en")),
                "category": categoria(etiquetas), "lat": lat, "lon": lon,
                "coordinate_method": "node" if elemento["type"] == "node" else "bounding_box_center",
                "source_url": f"https://www.openstreetmap.org/{elemento['type']}/{elemento['id']}",
                "retrieved_at_utc": fecha, "tags_json": json.dumps(etiquetas, ensure_ascii=False, sort_keys=True)}
        for campo in ["tourism", "amenity", "historic", "leisure", "place", "building", "religion",
                      "opening_hours", "wheelchair", "outdoor_seating", "cuisine", "website", "restaurant"]:
            fila[campo] = texto(etiquetas.get(campo) or (etiquetas.get("contact:website") if campo == "website" else None))
        fila["wheelchair_access"] = {"yes": "yes", "no": "no", "limited": "limited",
                                     "designated": "designated"}.get(fila["wheelchair"])
        fila["outdoor_seating_explicit"] = {"yes": True, "no": False}.get(fila["outdoor_seating"])
        fila["hotel_restaurant_explicit"] = (
            {"yes": True, "no": False}.get(fila["restaurant"]) if fila["tourism"] == "hotel" else None)
        fila["address"] = texto(" ".join(str(etiquetas.get(k, "")) for k in
                                        ["addr:street", "addr:housenumber", "addr:postcode", "addr:city"]))
        filas.append(fila)
    if not filas:
        raise ValueError("No quedaron lugares con coordenadas válidas.")
    lugares = pd.DataFrame(filas).drop_duplicates(["osm_type", "osm_id"]).sort_values("place_id").reset_index(drop=True)
    for campo in ["outdoor_seating_explicit", "hotel_restaurant_explicit"]:
        lugares[campo] = lugares[campo].astype("boolean")
    if not (lugares.lat.between(41, 43) & lugares.lon.between(11, 14)).all():
        raise ValueError("Se encontraron coordenadas fuera del entorno de Roma.")
    lugares["distance_colosseum_m"] = distancia_m(41.8902, 12.4922, lugares.lat, lugares.lon).round(2)
    limpieza = {"elementos_recibidos": len(datos["elements"]), "lugares_validos": len(lugares),
                "duplicados_eliminados": len(filas) - len(lugares), "rechazados": rechazados}
    return lugares, limpieza


def agrupar_puntos(lugares, malla):
    """Varios lugares comparten consulta; sus coordenadas originales se conservan."""
    lugares = lugares.copy()
    lat = (lugares.lat / malla).round().mul(malla).round(6)
    lon = (lugares.lon / malla).round().mul(malla).round(6)
    lugares["point_id"] = [f"grid_{a:.5f}_{b:.5f}" for a, b in zip(lat, lon)]
    puntos = pd.DataFrame({"point_id": lugares.point_id, "requested_lat": lat,
                           "requested_lon": lon}).drop_duplicates("point_id")
    puntos["label"], puntos["kind"] = "Punto de consulta agrupado", "query_grid"
    puntos = pd.concat([puntos, pd.DataFrame(REFERENCIAS)], ignore_index=True).sort_values("point_id").reset_index(drop=True)
    lugares = lugares.merge(puntos[["point_id", "requested_lat", "requested_lon"]], on="point_id", validate="many_to_one")
    lugares["distance_to_query_point_m"] = distancia_m(
        lugares.lat, lugares.lon, lugares.requested_lat, lugares.requested_lon).round(2)
    return lugares, puntos


# 3. Pasar las respuestas meteorológicas a tablas.
def comprobar_seccion(respuesta, seccion, variables):
    valores = respuesta[seccion]
    for variable in variables:
        if variable not in valores or respuesta[f"{seccion}_units"].get(variable) != UNIDADES[variable]:
            raise ValueError(f"Variable o unidad incorrecta: {seccion}.{variable}")
    if seccion != "current":
        n = len(valores["time"])
        if any(len(valores[v]) != n for v in variables):
            raise ValueError(f"Series incompletas en {seccion}.")
    return valores


def tiempos(epoch):
    fecha = pd.to_datetime(epoch, unit="s", utc=True)
    return fecha.isoformat(), fecha.tz_convert("Europe/Rome").isoformat()


def normalizar_clima(captura, puntos):
    actuales, horarios, coordenadas = [], [], []
    contexto = captura["contexto"]
    asignados = []
    for lote in contexto["forecasts"]:
        nombre = lote["file"]
        fuente = captura["respuestas"][nombre]
        respuesta = json.loads(fuente["contenido"])
        ubicaciones = respuesta if isinstance(respuesta, list) else [respuesta]
        ids = lote["point_ids"]
        if len(ubicaciones) != len(ids):
            raise ValueError(f"Cantidad de ubicaciones incorrecta en {nombre}.")
        asignados.extend(ids)
        for punto, ubicacion in zip(ids, ubicaciones):
            actual = comprobar_seccion(ubicacion, "current", ACTUAL)
            horario = comprobar_seccion(ubicacion, "hourly", HORARIO)
            fecha = fuente["meta"]["retrieved_at_utc"]
            coordenadas.append({"point_id": punto, "model_lat": ubicacion["latitude"],
                                "model_lon": ubicacion["longitude"], "elevation_m": ubicacion.get("elevation"),
                                "retrieved_at_utc": fecha, "raw_file": nombre})
            utc, local = tiempos(actual["time"])
            actuales.append({"point_id": punto, "time_utc": utc, "time_local": local,
                             **{v: actual[v] for v in ACTUAL}, "interval_seconds": actual.get("interval"),
                             "record_kind": "current_model", "retrieved_at_utc": fecha})
            for i, epoch in enumerate(horario["time"]):
                utc, local = tiempos(epoch)
                horarios.append({"point_id": punto, "time_utc": utc, "time_local": local,
                                 **{v: horario[v][i] for v in HORARIO},
                                 "record_kind": "forecast", "retrieved_at_utc": fecha})
    if len(set(asignados)) != len(asignados) or set(asignados) != set(puntos.point_id):
        raise ValueError("Hay puntos repetidos, desconocidos o sin respuesta meteorológica.")
    puntos = puntos.merge(pd.DataFrame(coordenadas), on="point_id", validate="one_to_one")
    fuente = captura["respuestas"]["archive.json"]
    archivo = json.loads(fuente["contenido"])
    diario = comprobar_seccion(archivo, "daily", DIARIO)
    fechas = pd.date_range(contexto["history_start"], contexto["history_end"]).strftime("%Y-%m-%d").tolist()
    if diario["time"] != fechas:
        raise ValueError("Las fechas históricas no coinciden con el mes solicitado.")
    historia = pd.DataFrame([
        {"point_id": "coliseo", "date_local": dia, **{v: diario[v][i] for v in DIARIO},
         "timezone": "Europe/Rome", "model_lat": archivo["latitude"], "model_lon": archivo["longitude"],
         "record_kind": "historical_model", "retrieved_at_utc": fuente["meta"]["retrieved_at_utc"]}
        for i, dia in enumerate(diario["time"])])
    return puntos, pd.DataFrame(actuales), pd.DataFrame(horarios), historia


def validar_clima(tabla, clave):
    if tabla.duplicated(clave).any():
        raise ValueError(f"Registros meteorológicos repetidos: {clave}")
    for campo in [c for c in tabla if c in UNIDADES]:
        tabla[campo] = pd.to_numeric(tabla[campo], errors="raise")
        conocidos = tabla[campo].dropna()
        if not np.isfinite(conocidos).all():
            raise ValueError(f"Valor no finito en {campo}")
        if campo == "precipitation_probability" and not conocidos.between(0, 100).all():
            raise ValueError("La probabilidad debe estar entre 0 y 100.")
        if campo.startswith(("precipitation", "rain", "wind_")) and (conocidos < 0).any():
            raise ValueError(f"Valor negativo en {campo}")
    return tabla


def procesar(captura):
    contexto = captura["contexto"]
    # Se verifica cada respuesta antes de usarla, incluso en modo sin conexión.
    for nombre, fuente in captura["respuestas"].items():
        contenido = fuente["contenido"].encode("utf-8")
        if hashlib.sha256(contenido).hexdigest() != fuente["meta"]["sha256"]:
            raise ValueError(f"La respuesta guardada cambió: {nombre}")
    fuente = captura["respuestas"]["overpass.json"]
    lugares, limpieza = limpiar_lugares(json.loads(fuente["contenido"]), fuente["meta"]["retrieved_at_utc"])
    lugares, puntos = agrupar_puntos(lugares, contexto["config"]["grid_degrees"])
    puntos, actual, horario, historia = normalizar_clima(captura, puntos)
    validar_clima(actual, ["point_id", "time_utc"])
    validar_clima(horario, ["point_id", "time_utc"])
    validar_clima(historia, ["point_id", "date_local"])
    for campo, minimo, maximo in [("model_lat", -90, 90), ("model_lon", -180, 180)]:
        if not puntos[campo].between(minimo, maximo).all() or not historia[campo].between(minimo, maximo).all():
            raise ValueError(f"Coordenadas meteorológicas inválidas: {campo}")
    horas = contexto["config"]["forecast_days"] * 24
    for _, grupo in horario.groupby("point_id"):
        fechas = pd.to_datetime(grupo.time_utc, utc=True)
        if len(grupo) != horas or not fechas.diff().dropna().eq(pd.Timedelta(hours=1)).all():
            raise ValueError("Pronóstico horario incompleto o desordenado.")
    if not set(lugares.point_id).issubset(set(actual.point_id)):
        raise ValueError("Hay lugares sin clima asociado.")
    integrados = lugares.merge(actual, on="point_id", suffixes=("", "_weather"), validate="many_to_one")
    tablas = {"osm_places": lugares, "weather_points": puntos, "weather_current": actual,
              "weather_hourly": horario, "weather_history_daily": historia,
              "places_weather_current": integrados}
    return tablas, limpieza


# 4. Guardar seis CSV y un resumen. El script no genera notebooks ni HTML.
def leer_captura(ruta):
    with zipfile.ZipFile(ruta) as archivo:
        return json.loads(archivo.read("captura.json"))


def guardar(tablas, limpieza, captura, destino, modo):
    campos = ["name", "opening_hours", "wheelchair_access",
              "outdoor_seating_explicit", "hotel_restaurant_explicit"]
    lugares = tablas["osm_places"]
    resumen = {
        "modo": modo, "captura_utc": captura["contexto"]["reference_now_utc"],
        "procesado_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "limpieza": limpieza,
        "tablas": {n: {"filas": len(t), "columnas": len(t.columns)} for n, t in tablas.items()},
        "categorias": {k: int(v) for k, v in lugares.category.value_counts().items()},
        "cobertura": {c: {"presentes": int(lugares[c].notna().sum()),
                         "porcentaje": round(float(lugares[c].notna().mean() * 100), 2)} for c in campos},
        "validacion": "Claves únicas, referencias completas, unidades y series comprobadas",
    }
    destino.parent.mkdir(parents=True, exist_ok=True)
    # Se preparan todas las salidas antes de sustituir los datos anteriores.
    with tempfile.TemporaryDirectory(dir=destino.parent) as temporal:
        carpeta = Path(temporal)
        for nombre, tabla in tablas.items():
            tabla.to_csv(carpeta / f"{nombre}.csv", index=False, encoding="utf-8-sig", lineterminator="\n")
        resumen["sha256_csv"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in carpeta.glob("*.csv")}
        with zipfile.ZipFile(carpeta / "captura_fuentes.zip", "w", compression=zipfile.ZIP_DEFLATED) as archivo:
            archivo.writestr("captura.json", json.dumps(captura, ensure_ascii=False, allow_nan=False))
        (carpeta / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
        destino.mkdir(parents=True, exist_ok=True)
        for ruta in carpeta.iterdir():
            ruta.replace(destino / ruta.name)
    print("\nCaptura:", resumen["captura_utc"], "| Modo:", modo)
    print(pd.DataFrame([{"tabla": n, **v} for n, v in resumen["tablas"].items()]).to_string(index=False))
    print("\nCategorías:\n" + lugares.category.value_counts().to_string())
    print("\nCobertura:\n" + pd.DataFrame(resumen["cobertura"]).T.to_string())
    print("\nArchivos guardados en", destino.resolve())


# 5. Elegir una nueva consulta o reproducir la captura incluida.
def main():
    argumentos = argparse.ArgumentParser(description=__doc__)
    argumentos.add_argument("--reprocesar", action="store_true",
                            help="Usar la captura guardada, sin consultar Internet.")
    argumentos.add_argument("--captura", type=Path, default=CARPETA / "datos" / "captura_fuentes.zip",
                            help="Captura ZIP que se leerá con --reprocesar.")
    argumentos.add_argument("--salida", type=Path, default=CARPETA / "datos",
                            help="Carpeta donde se guardarán los seis CSV, la captura y el resumen.")
    opciones = argumentos.parse_args()
    try:
        captura = leer_captura(opciones.captura) if opciones.reprocesar else obtener_fuentes()
        tablas, limpieza = procesar(captura)
        guardar(tablas, limpieza, captura, opciones.salida,
                "reprocesamiento" if opciones.reprocesar else "consulta_api")
    except (requests.RequestException, ValueError, RuntimeError, OSError, KeyError, zipfile.BadZipFile) as error:
        argumentos.exit(1, f"\nNo se completó la extracción: {error}\n")


if __name__ == "__main__":
    main()

