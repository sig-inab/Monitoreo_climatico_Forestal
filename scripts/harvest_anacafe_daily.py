#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
RECOLECTOR DIARIO, HISTÓRICO Y MENSUAL RED ANACAFE — SIG-INAB
=============================================================================
Pipeline ETL idempotente (bajo estándares OMM-1203 y gobernanza ownCloud INAB):
  1. Consulta en paralelo el catálogo y observaciones de estaciones ANACAFE.
  2. Aplica control de calidad físico (rangos meteorológicos válidos para Guatemala)
     y transformación cartográfica oficial WGS84 -> GTM (IGN Guatemala).
  3. Actualiza y SOBRESCRIBE diariamente el archivo histórico maestro sin duplicados:
       - Local / GitHub: data/estaciones/01_HISTORICO/anacafe_historico_diario.csv
       - ownCloud:       04_ANACAFE/01_HISTORICO/anacafe_historico_diario.csv
     junto con sus capas de puntos OGC (GeoJSON actual, GeoJSON histórico y GPKG).
  4. Genera automáticamente un BACKUP MENSUAL (1 CSV por cada mes calendario
     completado en hora oficial de Guatemala UTC-6) directamente en la raíz de ANACAFE:
       - Local / GitHub: data/estaciones/anacafe_mensual_YYYY-MM.csv
       - ownCloud:       04_ANACAFE/anacafe_mensual_YYYY-MM.csv
=============================================================================
Uso:
    python scripts/harvest_anacafe_daily.py
    python scripts/harvest_anacafe_daily.py --days-back 40
=============================================================================
"""

import argparse
import concurrent.futures
import csv
import datetime
import hashlib
import io
import json
import math
import os
import sqlite3
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import requests as _requests
except ImportError:
    _requests = None

# Importar conector institucional ownCloud (oCIS)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
try:
    from owncloud_client import OC_FOLDERS, upload_files_to_owncloud
except ImportError:
    OC_FOLDERS = {
        "anacafe_historico": "04_ANACAFE/01_HISTORICO",
        "anacafe_mensuales": "04_ANACAFE",
    }
    upload_files_to_owncloud = None

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ANACAFE_CATALOG_URL = "https://meteorologia.anacafe.org/servicios/api.php?op=estaciones"
ANACAFE_OBS_URL = "https://meteorologia.anacafe.org/servicios/api.php?op=obs"

GT_TZ = datetime.timezone(datetime.timedelta(hours=-6))

CSV_COLUMNS = [
    "id_estacion",
    "nombre",
    "municipio",
    "departamento",
    "altitud_msnm",
    "latitud",
    "longitud",
    "gtm_x",
    "gtm_y",
    "fecha",
    "lecturas_dia",
    "temp_media_c",
    "temp_max_c",
    "temp_min_c",
    "humedad_rel_pct",
    "precipitacion_mm",
    "viento_max_kmh",
    "radiacion_media_wm2",
    "punto_rocio_c",
    "humedad_suelo_pct",
    "ultima_hora",
    "actualizado_utc",
]


# ── 1. TRANSFORMACIÓN CARTOGRÁFICA OFICIAL WGS84 -> GTM (IGN GUATEMALA) ──────
def wgs84_to_gtm(lat: float, lon: float):
    """Convierte coordenadas WGS84 (EPSG:4326) a Guatemala Transverse Mercator (GTM)."""
    a = 6378137.0
    f = 1.0 / 298.257223563
    b = a * (1.0 - f)
    e2 = (a * a - b * b) / (a * a)
    ep2 = (a * a - b * b) / (b * b)
    k0 = 0.9998
    x0 = 500000.0
    y0 = 0.0
    lon0 = -90.5 * math.pi / 180.0

    phi = lat * math.pi / 180.0
    lam = lon * math.pi / 180.0
    sin_p = math.sin(phi)
    cos_p = math.cos(phi)
    tan_p = math.tan(phi)

    n_val = a / math.sqrt(1.0 - e2 * sin_p * sin_p)
    t_val = tan_p * tan_p
    c_val = ep2 * cos_p * cos_p
    a_term = cos_p * (lam - lon0)

    e4 = e2 * e2
    e6 = e4 * e2
    m_val = a * (
        (1.0 - e2 / 4.0 - 3.0 * e4 / 64.0 - 5.0 * e6 / 256.0) * phi
        - (3.0 * e2 / 8.0 + 3.0 * e4 / 32.0 + 45.0 * e6 / 1024.0) * math.sin(2.0 * phi)
        + (15.0 * e4 / 256.0 + 45.0 * e6 / 1024.0) * math.sin(4.0 * phi)
        - (35.0 * e6 / 3072.0) * math.sin(6.0 * phi)
    )

    gtm_x = x0 + k0 * n_val * (
        a_term
        + (1.0 - t_val + c_val) * (a_term ** 3) / 6.0
        + (5.0 - 18.0 * t_val + t_val * t_val + 72.0 * c_val - 58.0 * ep2) * (a_term ** 5) / 120.0
    )
    gtm_y = y0 + k0 * (
        m_val
        + n_val * tan_p * (
            (a_term ** 2) / 2.0
            + (5.0 - t_val + 9.0 * c_val + 4.0 * c_val * c_val) * (a_term ** 4) / 24.0
            + (61.0 - 58.0 * t_val + t_val * t_val + 600.0 * c_val - 330.0 * ep2) * (a_term ** 6) / 720.0
        )
    )
    return round(gtm_x, 2), round(gtm_y, 2)


# ── 2. CLIENTE HTTP CON REINTENTOS EXPONENCIALES ─────────────────────────────
def http_get_json(url: str, timeout: int = 15, retries: int = 3):
    """Obtiene JSON con backoff exponencial usando requests o urllib estándar."""
    headers = {"User-Agent": "SIG-INAB-ClimateMonitor/2.0"}
    last_err = None
    for attempt in range(retries):
        try:
            if _requests is not None:
                resp = _requests.get(url, headers=headers, timeout=timeout)
                resp.raise_for_status()
                return resp.json()
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(0.8 * (2 ** attempt))
    raise RuntimeError(f"Error consultando {url}: {last_err}")


# ── 3. NORMALIZACIÓN DE FECHAS Y CONTROL DE CALIDAD FÍSICO (OMM) ─────────────
def normalize_date_str(raw) -> str:
    """Normaliza cadenas de fecha (YYYY-MM-DD, DD/MM/YYYY, etc.) a ISO YYYY-MM-DD."""
    if not raw:
        return ""
    s = str(raw).strip().split(" ")[0].split("T")[0]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def parse_qc_float(val, min_val: float, max_val: float):
    """Convierte a float y valida límites físicos razonables para Guatemala."""
    if val is None or val == "":
        return None
    try:
        num = float(str(val).replace(",", ".").strip())
        if math.isnan(num) or math.isinf(num):
            return None
        if num < min_val or num > max_val:
            return None
        return num
    except (ValueError, TypeError):
        return None


def safe_opt_float(val):
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return None if (math.isnan(num) or math.isinf(num)) else num
    except (ValueError, TypeError):
        return None


# ── 4. EXTRACCIÓN Y AGREGACIÓN DIARIA POR ESTACIÓN ───────────────────────────
def fetch_station_daily(station: dict, start_date: str, end_date: str, now_iso: str):
    """Descarga lecturas de una estación y agrega por día calendario."""
    sid = str(station.get("IdEstacion") or station.get("id") or "").strip()
    if not sid:
        return None

    sname = str(station.get("Nombre") or station.get("nombre") or f"Estación {sid}").strip()
    muni = str(station.get("Municipio") or station.get("municipio") or "").strip()
    depto = str(station.get("Departamento") or station.get("departamento") or "").strip()
    alt = parse_qc_float(station.get("Altitud") or station.get("altitud"), -5.0, 4500.0)

    lat = parse_qc_float(station.get("Latitud") or station.get("latitud"), 13.0, 18.5)
    lon = parse_qc_float(station.get("Longitud") or station.get("longitud"), -93.0, -87.5)
    if lat is None or lon is None:
        return None

    gtm_x, gtm_y = wgs84_to_gtm(lat, lon)
    url = f"{ANACAFE_OBS_URL}&id={urllib.parse.quote(sid)}&fecha1={start_date}&fecha2={end_date}"

    try:
        payload = http_get_json(url, timeout=12, retries=2)
    except Exception:
        return None

    obs = payload.get("obs") if isinstance(payload, dict) else None
    if not isinstance(obs, dict):
        return None

    dias = obs.get("dia") or obs.get("fecha") or []
    horas = obs.get("hora") or []
    if not dias:
        return None

    arr_t = obs.get("temperatura") or []
    arr_h = obs.get("humedad") or []
    arr_p = obs.get("lluvia") or []
    arr_w = obs.get("vientoV") or []
    arr_r = obs.get("radiacion") or []
    arr_d = obs.get("rocio") or []
    arr_s = obs.get("suelo") or []

    by_day = {}
    for idx in range(len(dias)):
        d_iso = normalize_date_str(dias[idx])
        if not d_iso:
            continue
        hora_str = str(horas[idx]).strip() if idx < len(horas) and horas[idx] is not None else ""

        bucket = by_day.setdefault(d_iso, {
            "count": 0, "t": [], "h": [], "p": [], "w": [], "r": [], "d": [], "s": [], "last_hora": ""
        })
        bucket["count"] += 1
        if hora_str >= bucket["last_hora"]:
            bucket["last_hora"] = hora_str

        t_v = parse_qc_float(arr_t[idx] if idx < len(arr_t) else None, -10.0, 45.0)
        h_v = parse_qc_float(arr_h[idx] if idx < len(arr_h) else None, 10.0, 100.0)
        p_v = parse_qc_float(arr_p[idx] if idx < len(arr_p) else None, 0.0, 500.0)
        w_v = parse_qc_float(arr_w[idx] if idx < len(arr_w) else None, 0.0, 250.0)
        r_v = parse_qc_float(arr_r[idx] if idx < len(arr_r) else None, 0.0, 1400.0)
        d_v = parse_qc_float(arr_d[idx] if idx < len(arr_d) else None, -15.0, 38.0)
        s_v = parse_qc_float(arr_s[idx] if idx < len(arr_s) else None, 0.0, 100.0)

        if t_v is not None: bucket["t"].append(t_v)
        if h_v is not None: bucket["h"].append(h_v)
        if p_v is not None: bucket["p"].append(p_v)
        if w_v is not None: bucket["w"].append(w_v)
        if r_v is not None: bucket["r"].append(r_v)
        if d_v is not None: bucket["d"].append(d_v)
        if s_v is not None: bucket["s"].append(s_v)

    if not by_day:
        return None

    daily_records = []
    for d_iso in sorted(by_day.keys()):
        b = by_day[d_iso]
        p_sum = round(sum(b["p"]), 1) if b["p"] else 0.0
        if p_sum > 600.0:
            p_sum = None
        daily_records.append({
            "id_estacion": sid,
            "nombre": sname,
            "municipio": muni,
            "departamento": depto,
            "altitud_msnm": round(alt, 1) if alt is not None else "",
            "latitud": round(lat, 5),
            "longitud": round(lon, 5),
            "gtm_x": gtm_x,
            "gtm_y": gtm_y,
            "fecha": d_iso,
            "lecturas_dia": b["count"],
            "temp_media_c": round(sum(b["t"]) / len(b["t"]), 1) if b["t"] else "",
            "temp_max_c": round(max(b["t"]), 1) if b["t"] else "",
            "temp_min_c": round(min(b["t"]), 1) if b["t"] else "",
            "humedad_rel_pct": round(sum(b["h"]) / len(b["h"]), 1) if b["h"] else "",
            "precipitacion_mm": p_sum if p_sum is not None else "",
            "viento_max_kmh": round(max(b["w"]), 1) if b["w"] else "",
            "radiacion_media_wm2": round(sum(b["r"]) / len(b["r"]), 0) if b["r"] else "",
            "punto_rocio_c": round(sum(b["d"]) / len(b["d"]), 1) if b["d"] else "",
            "humedad_suelo_pct": round(sum(b["s"]) / len(b["s"]), 1) if b["s"] else "",
            "ultima_hora": b["last_hora"],
            "actualizado_utc": now_iso,
        })

    return daily_records


# ── 5. CONSOLIDACIÓN HISTÓRICA Y BACKUPS MENSUALES DE MESES COMPLETADOS ──────
def load_existing_history(csv_paths: list) -> dict:
    """Carga el histórico previo desde la ruta oficial (o ruta heredada si existe)."""
    records = {}
    for csv_path in csv_paths:
        if not csv_path or not os.path.exists(csv_path):
            continue
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                sid = str(row.get("id_estacion", "")).strip()
                fecha = normalize_date_str(row.get("fecha", ""))
                if sid and fecha:
                    clean_row = {col: row.get(col, "") for col in CSV_COLUMNS}
                    clean_row["id_estacion"] = sid
                    clean_row["fecha"] = fecha
                    records[(sid, fecha)] = clean_row
        if records:
            break
    return records


def upsert_history(existing: dict, new_records: list) -> tuple:
    """Inserta o actualiza registros diarios evitando duplicados."""
    inserted = 0
    updated = 0
    for rec in new_records:
        key = (rec["id_estacion"], rec["fecha"])
        if key not in existing:
            existing[key] = rec
            inserted += 1
        else:
            prev_cnt = int(existing[key].get("lecturas_dia") or 0)
            new_cnt = int(rec.get("lecturas_dia") or 0)
            if new_cnt >= prev_cnt:
                existing[key] = rec
                updated += 1
    return inserted, updated


def write_csv_atomic(csv_path: str, rows: list):
    """Escribe un CSV con BOM UTF-8 (compatible con Excel y ArcGIS) de forma atómica."""
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    tmp_path = csv_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp_path, csv_path)


def rows_content_sha256(rows: list) -> str:
    """Calcula huella determinista de los datos meteorológicos (ignorando actualizado_utc)."""
    buf = io.StringIO()
    compare_cols = [c for c in CSV_COLUMNS if c != "actualizado_utc"]
    writer = csv.DictWriter(buf, fieldnames=compare_cols, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return hashlib.sha256(buf.getvalue().encode("utf-8")).hexdigest()


def generate_completed_monthly_backups(sorted_history: list, mensuales_dir: str, current_month_gt: str) -> tuple:
    """
    Genera 1 CSV por cada mes calendario COMPLETADO (YYYY-MM < current_month_gt).
    Retorna (all_completed_months, changed_monthly_files) para sincronizar solo los nuevos/actualizados.
    """
    os.makedirs(mensuales_dir, exist_ok=True)
    by_month = {}
    for row in sorted_history:
        ym = row["fecha"][:7]
        if len(ym) == 7 and ym < current_month_gt:
            by_month.setdefault(ym, []).append(row)

    completed_months = sorted(by_month.keys())
    changed_files = []

    for ym in completed_months:
        month_rows = by_month[ym]
        out_path = os.path.join(mensuales_dir, f"anacafe_mensual_{ym}.csv")
        needs_write = True

        if os.path.exists(out_path):
            existing_rows = list(load_existing_history([out_path]).values())
            existing_rows.sort(key=lambda r: (r["fecha"], r["id_estacion"]))
            if rows_content_sha256(existing_rows) == rows_content_sha256(month_rows):
                needs_write = False

        if needs_write:
            write_csv_atomic(out_path, month_rows)
            changed_files.append(out_path)
            print(f"✓ Backup mensual completado generado/actualizado: anacafe_mensual_{ym}.csv ({len(month_rows)} filas)", flush=True)

    return completed_months, changed_files


# ── 6. GENERACIÓN DE GEOPACKAGE OGC ──────────────────────────────────────────
def make_gpkg_point(lon: float, lat: float) -> bytes:
    header = struct.pack("<2sBBii", b"GP", 0, 1, 4326, 0)
    wkb = struct.pack("<BIdd", 1, 1, float(lon), float(lat))
    return header + wkb


def export_gpkg(gpkg_path: str, latest_features: list, sorted_history: list):
    tmp_path = gpkg_path + ".tmp"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    conn = sqlite3.connect(tmp_path)
    cur = conn.cursor()
    cur.executescript("""
        PRAGMA application_id = 1196444487;
        PRAGMA user_version = 10200;

        CREATE TABLE gpkg_spatial_ref_sys (
            srs_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL PRIMARY KEY,
            organization TEXT NOT NULL,
            organization_coordsys_id INTEGER NOT NULL,
            definition TEXT NOT NULL,
            description TEXT
        );
        INSERT INTO gpkg_spatial_ref_sys VALUES
            ('Undefined cartesian SRS', -1, 'NONE', -1, 'undefined', 'undefined'),
            ('Undefined geographic SRS', 0, 'NONE', 0, 'undefined', 'undefined'),
            ('WGS 84 geodetic', 4326, 'EPSG', 4326,
             'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
             'WGS 84');

        CREATE TABLE gpkg_contents (
            table_name TEXT NOT NULL PRIMARY KEY,
            data_type TEXT NOT NULL,
            identifier TEXT UNIQUE,
            description TEXT DEFAULT '',
            last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
            srs_id INTEGER,
            CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
        );

        CREATE TABLE gpkg_geometry_columns (
            table_name TEXT NOT NULL,
            column_name TEXT NOT NULL,
            geometry_type_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL,
            z TINYINT NOT NULL,
            m TINYINT NOT NULL,
            CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name)
        );

        CREATE TABLE estaciones_latest (
            fid INTEGER PRIMARY KEY AUTOINCREMENT,
            geom BLOB,
            id_estacion TEXT UNIQUE,
            nombre TEXT,
            municipio TEXT,
            departamento TEXT,
            altitud_msnm DOUBLE,
            latitud DOUBLE,
            longitud DOUBLE,
            gtm_x DOUBLE,
            gtm_y DOUBLE,
            ultima_fecha TEXT,
            ultima_hora TEXT,
            temp_media_c DOUBLE,
            temp_max_c DOUBLE,
            temp_min_c DOUBLE,
            humedad_rel_pct DOUBLE,
            precipitacion_ult_dia_mm DOUBLE,
            viento_max_kmh DOUBLE,
            radiacion_media_wm2 DOUBLE,
            punto_rocio_c DOUBLE,
            humedad_suelo_pct DOUBLE,
            dias_historicos INTEGER,
            primera_fecha TEXT,
            lluvia_acum_hist_mm DOUBLE,
            temp_media_hist_c DOUBLE
        );

        CREATE TABLE estaciones_historico_diario (
            fid INTEGER PRIMARY KEY AUTOINCREMENT,
            geom BLOB,
            id_estacion TEXT NOT NULL,
            nombre TEXT,
            municipio TEXT,
            departamento TEXT,
            altitud_msnm DOUBLE,
            latitud DOUBLE,
            longitud DOUBLE,
            gtm_x DOUBLE,
            gtm_y DOUBLE,
            fecha TEXT NOT NULL,
            lecturas_dia INTEGER,
            temp_media_c DOUBLE,
            temp_max_c DOUBLE,
            temp_min_c DOUBLE,
            humedad_rel_pct DOUBLE,
            precipitacion_mm DOUBLE,
            viento_max_kmh DOUBLE,
            radiacion_media_wm2 DOUBLE,
            punto_rocio_c DOUBLE,
            humedad_suelo_pct DOUBLE,
            ultima_hora TEXT,
            actualizado_utc TEXT,
            UNIQUE(id_estacion, fecha)
        );

        CREATE INDEX idx_hist_est_fecha ON estaciones_historico_diario(id_estacion, fecha);
        CREATE INDEX idx_hist_fecha ON estaciones_historico_diario(fecha);
    """)

    for feat in latest_features:
        p = feat["properties"]
        lon, lat = feat["geometry"]["coordinates"]
        cur.execute("""
            INSERT INTO estaciones_latest (
                geom, id_estacion, nombre, municipio, departamento, altitud_msnm,
                latitud, longitud, gtm_x, gtm_y, ultima_fecha, ultima_hora,
                temp_media_c, temp_max_c, temp_min_c, humedad_rel_pct,
                precipitacion_ult_dia_mm, viento_max_kmh, radiacion_media_wm2,
                punto_rocio_c, humedad_suelo_pct, dias_historicos, primera_fecha,
                lluvia_acum_hist_mm, temp_media_hist_c
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            make_gpkg_point(lon, lat), p["id_estacion"], p["nombre"], p["municipio"],
            p["departamento"], p["altitud_msnm"], p["latitud"], p["longitud"],
            p["gtm_x"], p["gtm_y"], p["ultima_fecha"], p["ultima_hora"],
            p["temp_media_c"], p["temp_max_c"], p["temp_min_c"], p["humedad_rel_pct"],
            p["precipitacion_ult_dia_mm"], p["viento_max_kmh"], p["radiacion_media_wm2"],
            p["punto_rocio_c"], p["humedad_suelo_pct"], p["dias_historicos"],
            p["primera_fecha"], p["lluvia_acum_hist_mm"], p["temp_media_hist_c"]
        ))

    for r in sorted_history:
        lon = float(r["longitud"])
        lat = float(r["latitud"])
        cur.execute("""
            INSERT INTO estaciones_historico_diario (
                geom, id_estacion, nombre, municipio, departamento, altitud_msnm,
                latitud, longitud, gtm_x, gtm_y, fecha, lecturas_dia,
                temp_media_c, temp_max_c, temp_min_c, humedad_rel_pct,
                precipitacion_mm, viento_max_kmh, radiacion_media_wm2,
                punto_rocio_c, humedad_suelo_pct, ultima_hora, actualizado_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            make_gpkg_point(lon, lat), r["id_estacion"], r["nombre"], r["municipio"],
            r["departamento"], safe_opt_float(r["altitud_msnm"]), lat, lon,
            safe_opt_float(r["gtm_x"]), safe_opt_float(r["gtm_y"]), r["fecha"],
            int(r["lecturas_dia"] or 0),
            safe_opt_float(r["temp_media_c"]), safe_opt_float(r["temp_max_c"]),
            safe_opt_float(r["temp_min_c"]), safe_opt_float(r["humedad_rel_pct"]),
            safe_opt_float(r["precipitacion_mm"]), safe_opt_float(r["viento_max_kmh"]),
            safe_opt_float(r["radiacion_media_wm2"]), safe_opt_float(r["punto_rocio_c"]),
            safe_opt_float(r["humedad_suelo_pct"]), r["ultima_hora"], r["actualizado_utc"]
        ))

    cur.executemany("""
        INSERT INTO gpkg_contents
        (table_name, data_type, identifier, description, min_x, min_y, max_x, max_y, srs_id)
        VALUES (?, 'features', ?, ?, -92.30, 13.70, -88.15, 17.85, 4326)
    """, [
        ("estaciones_latest", "estaciones_latest", "Red Meteorológica ANACAFE - Corte Actual y Resumen Histórico"),
        ("estaciones_historico_diario", "estaciones_historico_diario", "Red Meteorológica ANACAFE - Serie Histórica Diaria Acumulada"),
    ])

    cur.executemany("""
        INSERT INTO gpkg_geometry_columns
        (table_name, column_name, geometry_type_name, srs_id, z, m)
        VALUES (?, 'geom', 'POINT', 4326, 0, 0)
    """, [
        ("estaciones_latest",),
        ("estaciones_historico_diario",),
    ])

    conn.commit()
    conn.close()
    os.replace(tmp_path, gpkg_path)


# ── 7. ORQUESTADOR PRINCIPAL ─────────────────────────────────────────────────
def run_harvest(output_dir: str = None, days_back: int = None, ref_now_utc: datetime.datetime = None):
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not os.path.exists(os.path.join(repo_root, "index.html")):
        repo_root = os.path.dirname(os.path.abspath(__file__))

    if not output_dir:
        output_dir = os.environ.get("ANACAFE_OUTPUT_DIR") or os.path.join(repo_root, "data", "estaciones")

    historico_dir = os.path.join(output_dir, "01_HISTORICO")
    mensuales_dir = output_dir
    os.makedirs(historico_dir, exist_ok=True)
    os.makedirs(mensuales_dir, exist_ok=True)

    # Archivo histórico maestro que se actualiza y sobrescribe diariamente
    csv_hist_path = os.path.join(historico_dir, "anacafe_historico_diario.csv")
    legacy_csv_path = os.path.join(output_dir, "anacafe_historico_diario.csv")

    geojson_latest_path = os.path.join(historico_dir, "anacafe_estaciones_latest.geojson")
    geojson_hist_path = os.path.join(historico_dir, "anacafe_historico_diario.geojson")
    gpkg_path = os.path.join(historico_dir, "anacafe_historico_diario.gpkg")
    meta_path = os.path.join(output_dir, "anacafe_metadata.json")

    existing_history = load_existing_history([csv_hist_path, legacy_csv_path])

    # En la primera corrida (sin histórico previo), consultar 35 días hacia atrás para
    # capturar completo el mes calendario anterior y generar de inmediato su backup mensual;
    # en corridas diarias posteriores, consultar 3 días incrementales.
    if days_back is None:
        days_back = 3 if existing_history else 35

    now_utc = ref_now_utc or datetime.datetime.now(datetime.timezone.utc)
    now_gt = now_utc.astimezone(GT_TZ)
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    current_month_gt = now_gt.strftime("%Y-%m")

    end_date = now_gt.strftime("%Y-%m-%d")
    start_date = (now_gt - datetime.timedelta(days=max(1, days_back))).strftime("%Y-%m-%d")

    print(
        f"[{now_iso}] Consultando estaciones ANACAFE (ventana GT {start_date} -> {end_date} | mes actual GT: {current_month_gt})...",
        flush=True,
    )
    raw_catalog = http_get_json(ANACAFE_CATALOG_URL, timeout=20, retries=3)
    stations = raw_catalog if isinstance(raw_catalog, list) else raw_catalog.get("value", [])
    print(f"✓ {len(stations)} estaciones en catálogo ANACAFE.", flush=True)

    new_daily_records = []
    active_stations_window = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(fetch_station_daily, s, start_date, end_date, now_iso) for s in stations]
        for fut in concurrent.futures.as_completed(futures):
            res = fut.result()
            if res:
                active_stations_window += 1
                new_daily_records.extend(res)

    inserted, updated = upsert_history(existing_history, new_daily_records)
    sorted_keys = sorted(existing_history.keys(), key=lambda k: (k[1], k[0]))
    sorted_history = [existing_history[k] for k in sorted_keys]

    print(
        f"✓ Histórico maestro sobrescrito: +{inserted} nuevos, ~{updated} actualizados | Total: {len(sorted_history)} filas.",
        flush=True,
    )

    # 1. Sobrescribir diariamente el CSV histórico maestro de todas las estaciones
    write_csv_atomic(csv_hist_path, sorted_history)

    # 2. Generar backups CSV mensuales de cada mes completado (YYYY-MM < current_month_gt)
    completed_months, changed_monthly_files = generate_completed_monthly_backups(
        sorted_history, mensuales_dir, current_month_gt
    )

    # 3. Construir capas puntuales OGC (GeoJSON histórico, GeoJSON latest y GeoPackage)
    by_station = {}
    hist_features = []
    for r in sorted_history:
        sid = r["id_estacion"]
        by_station.setdefault(sid, []).append(r)

        lon = float(r["longitud"])
        lat = float(r["latitud"])
        hist_features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "id_estacion": sid,
                "nombre": r["nombre"],
                "municipio": r["municipio"],
                "departamento": r["departamento"],
                "altitud_msnm": safe_opt_float(r["altitud_msnm"]),
                "gtm_x": safe_opt_float(r["gtm_x"]),
                "gtm_y": safe_opt_float(r["gtm_y"]),
                "fecha": r["fecha"],
                "fecha_iso": f"{r['fecha']}T12:00:00Z",
                "lecturas_dia": int(r["lecturas_dia"] or 0),
                "temp_media_c": safe_opt_float(r["temp_media_c"]),
                "temp_max_c": safe_opt_float(r["temp_max_c"]),
                "temp_min_c": safe_opt_float(r["temp_min_c"]),
                "humedad_rel_pct": safe_opt_float(r["humedad_rel_pct"]),
                "precipitacion_mm": safe_opt_float(r["precipitacion_mm"]),
                "viento_max_kmh": safe_opt_float(r["viento_max_kmh"]),
                "radiacion_media_wm2": safe_opt_float(r["radiacion_media_wm2"]),
                "punto_rocio_c": safe_opt_float(r["punto_rocio_c"]),
                "humedad_suelo_pct": safe_opt_float(r["humedad_suelo_pct"]),
            },
        })

    tmp_hist_gj = geojson_hist_path + ".tmp"
    with open(tmp_hist_gj, "w", encoding="utf-8") as f:
        json.dump(
            {
                "type": "FeatureCollection",
                "name": "ANACAFE_Historico_Diario",
                "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
                "features": hist_features,
            },
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    os.replace(tmp_hist_gj, geojson_hist_path)

    latest_features = []
    for sid in sorted(by_station.keys()):
        st_rows = by_station[sid]
        last = st_rows[-1]
        p_vals = [safe_opt_float(x["precipitacion_mm"]) for x in st_rows]
        p_vals = [v for v in p_vals if v is not None]
        t_vals = [safe_opt_float(x["temp_media_c"]) for x in st_rows]
        t_vals = [v for v in t_vals if v is not None]

        lon = float(last["longitud"])
        lat = float(last["latitud"])
        latest_features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "id_estacion": sid,
                "nombre": last["nombre"],
                "municipio": last["municipio"],
                "departamento": last["departamento"],
                "altitud_msnm": safe_opt_float(last["altitud_msnm"]),
                "latitud": lat,
                "longitud": lon,
                "gtm_x": safe_opt_float(last["gtm_x"]),
                "gtm_y": safe_opt_float(last["gtm_y"]),
                "ultima_fecha": last["fecha"],
                "ultima_hora": last["ultima_hora"],
                "lecturas_ultimo_dia": int(last["lecturas_dia"] or 0),
                "temp_media_c": safe_opt_float(last["temp_media_c"]),
                "temp_max_c": safe_opt_float(last["temp_max_c"]),
                "temp_min_c": safe_opt_float(last["temp_min_c"]),
                "humedad_rel_pct": safe_opt_float(last["humedad_rel_pct"]),
                "precipitacion_ult_dia_mm": safe_opt_float(last["precipitacion_mm"]),
                "viento_max_kmh": safe_opt_float(last["viento_max_kmh"]),
                "radiacion_media_wm2": safe_opt_float(last["radiacion_media_wm2"]),
                "punto_rocio_c": safe_opt_float(last["punto_rocio_c"]),
                "humedad_suelo_pct": safe_opt_float(last["humedad_suelo_pct"]),
                "dias_historicos": len(st_rows),
                "primera_fecha": st_rows[0]["fecha"],
                "lluvia_acum_hist_mm": round(sum(p_vals), 1) if p_vals else 0.0,
                "temp_media_hist_c": round(sum(t_vals) / len(t_vals), 1) if t_vals else None,
                "actualizado_utc": now_iso,
            },
        })

    tmp_latest_gj = geojson_latest_path + ".tmp"
    with open(tmp_latest_gj, "w", encoding="utf-8") as f:
        json.dump(
            {
                "type": "FeatureCollection",
                "name": "ANACAFE_Estaciones_Latest",
                "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
                "features": latest_features,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )
    os.replace(tmp_latest_gj, geojson_latest_path)

    export_gpkg(gpkg_path, latest_features, sorted_history)

    # 4. Guardar metadatos de auditoría
    all_dates = [r["fecha"] for r in sorted_history]
    metadata = {
        "pipeline": "harvest_anacafe_daily",
        "institution": "Instituto Nacional de Bosques (INAB) - SIG-INAB",
        "extracted_at_utc": now_iso,
        "guatemala_month_active": current_month_gt,
        "query_window": {"start_date": start_date, "end_date": end_date, "days_back": days_back},
        "catalog_stations_total": len(stations),
        "active_stations_window": active_stations_window,
        "stations_in_history": len(by_station),
        "records_inserted": inserted,
        "records_updated": updated,
        "total_historical_station_days": len(sorted_history),
        "completed_months_backed_up": completed_months,
        "history_date_range": {
            "min_date": min(all_dates) if all_dates else None,
            "max_date": max(all_dates) if all_dates else None,
        },
        "owncloud_structure": {
            "historico_dir": OC_FOLDERS["anacafe_historico"],
            "mensuales_dir": OC_FOLDERS["anacafe_mensuales"],
        },
        "outputs": {
            "historical_master_csv": "data/estaciones/01_HISTORICO/anacafe_historico_diario.csv",
            "monthly_backups_dir": "data/estaciones/",
            "latest_geojson": "data/estaciones/01_HISTORICO/anacafe_estaciones_latest.geojson",
            "historical_geojson": "data/estaciones/01_HISTORICO/anacafe_historico_diario.geojson",
            "geopackage": "data/estaciones/01_HISTORICO/anacafe_historico_diario.gpkg",
        },
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)

    # 5. Sincronización organizada hacia ownCloud (04_ANACAFE/HISTORICO y 04_ANACAFE/MENSUALES)
    if upload_files_to_owncloud is not None:
        oc_uploads = [
            # Sobrescritura diaria en carpeta específica 04_ANACAFE/HISTORICO
            {"local_path": csv_hist_path, "remote_dir": OC_FOLDERS["anacafe_historico"]},
            {"local_path": geojson_latest_path, "remote_dir": OC_FOLDERS["anacafe_historico"]},
            {"local_path": geojson_hist_path, "remote_dir": OC_FOLDERS["anacafe_historico"]},
            {"local_path": gpkg_path, "remote_dir": OC_FOLDERS["anacafe_historico"]},
            {"local_path": meta_path, "remote_dir": OC_FOLDERS["anacafe_historico"]},
        ]
        # Subir backups CSV mensuales nuevos o actualizados a 04_ANACAFE/MENSUALES
        for m_file in changed_monthly_files:
            oc_uploads.append({"local_path": m_file, "remote_dir": OC_FOLDERS["anacafe_mensuales"]})
        upload_files_to_owncloud(oc_uploads)

    print(f"✓ Pipeline ANACAFE finalizado. Histórico en {historico_dir} | Mensuales ({len(completed_months)}) en {mensuales_dir}", flush=True)
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Recolector diario, histórico y mensual ANACAFE (SIG-INAB)")
    parser.add_argument("--output-dir", type=str, default=None, help="Directorio raíz de salida")
    parser.add_argument("--days-back", type=int, default=None, help="Días hacia atrás a consultar (default: 35 inicial / 3 incremental)")
    args = parser.parse_args()
    run_harvest(output_dir=args.output_dir, days_back=args.days_back)
