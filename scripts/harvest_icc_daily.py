#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
RECOLECTOR PRIVADO DIARIO, HISTÓRICO Y MENSUAL RED REDMET ICC — SIG-INAB
=============================================================================
PRIVACIDAD ESTRICTA:
  - Los datos de la red meteorológica del ICC son ESTRICTAMENTE PRIVADOS.
  - JAMÁS se escriben, guardan ni publican archivos del ICC en el repositorio
    público de GitHub ni en GitHub Pages.
  - Todo el procesamiento ocurre en un directorio temporal efímero (eliminado
    en bloque finally) y los entregables se suben EXCLUSIVAMENTE a la nube
    privada institucional (Spaces > SIG > CLIMA > GITHUB > 05_ICC):
      1. 05_ICC/01_HISTORICO/icc_historico_diario.csv       (maestro diario sin duplicados)
      2. 05_ICC/01_HISTORICO/icc_metadata.json              (auditoría de cobertura y temporalidad)
      3. 05_ICC/icc_mensual_YYYY-MM.csv                     (backup mensual por cada mes cerrado)
      4. 05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_diario.csv
         (CSV maestro homologado ANACAFE + ICC para calibración científica conjunta)

Autenticación API REDMET ICC:
  - HTTP Basic Auth usando variables de entorno ICC_API_USER e ICC_API_PASSWORD.
  - Endpoints oficiales:
      * GET https://redmet.icc.org.gt/ws/redmet/estaciones
      * GET https://redmet.icc.org.gt/ws/getlecturasdia
=============================================================================
"""

import argparse
import concurrent.futures
import csv
import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import time
import numpy as np
import requests

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from owncloud_client import (
    OC_FOLDERS,
    resolve_owncloud_connection,
    resolve_clima_connection,
    download_remote_file,
    upload_files_to_owncloud,
    upload_files_to_clima,
)
from qc_estaciones_omm import run_wmo_qc_on_integrated

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ICC_BASE_URL = "https://redmet.icc.org.gt/ws"
GT_TZ = datetime.timezone(datetime.timedelta(hours=-6))

ICC_CSV_COLUMNS = [
    "id_estacion",
    "codigo",
    "municipio",
    "departamento",
    "altitud_msnm",
    "latitud",
    "longitud",
    "gtm_x",
    "gtm_y",
    "fecha",
    "temp_media_c",
    "temp_max_c",
    "temp_min_c",
    "humedad_rel_pct",
    "humedad_min_pct",
    "humedad_max_pct",
    "precipitacion_mm",
    "viento_media_kmh",
    "radiacion_total",
    "radiacion_media_wm2",
    "actualizado_utc",
]

INTEGRATED_CSV_COLUMNS = [
    "fuente",
    "id_estacion",
    "codigo",
    "municipio",
    "departamento",
    "altitud_msnm",
    "latitud",
    "longitud",
    "gtm_x",
    "gtm_y",
    "fecha",
    "temp_media_c",
    "temp_max_c",
    "temp_min_c",
    "humedad_rel_pct",
    "precipitacion_mm",
    "viento_kmh",
    "radiacion_media_wm2",
    "punto_rocio_c",
    "humedad_suelo_pct",
    "qc_temp",
    "qc_precip",
    "qc_rh",
]


# ── 1. TRANSFORMACIÓN CARTOGRÁFICA OFICIAL WGS84 -> GTM (IGN GUATEMALA) ──────
def wgs84_to_gtm(lat: float, lon: float):
    """Convierte WGS84 (EPSG:4326) a Guatemala Transverse Mercator (GTM)."""
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = 2 * f - f * f
    ep2 = e2 / (1.0 - e2)
    k0 = 0.9998
    lon0 = math.radians(-90.5)
    x0 = 500000.0
    y0 = 0.0

    phi = math.radians(lat)
    lam = math.radians(lon)
    sin_p = math.sin(phi)
    cos_p = math.cos(phi)
    tan_p = math.tan(phi)

    n = a / math.sqrt(1.0 - e2 * sin_p * sin_p)
    t = tan_p * tan_p
    c = ep2 * cos_p * cos_p
    aa = cos_p * (lam - lon0)

    m = a * (
        (1.0 - e2 / 4.0 - 3.0 * e2 * e2 / 64.0 - 5.0 * e2**3 / 256.0) * phi
        - (3.0 * e2 / 8.0 + 3.0 * e2 * e2 / 32.0 + 45.0 * e2**3 / 1024.0) * math.sin(2.0 * phi)
        + (15.0 * e2 * e2 / 256.0 + 45.0 * e2**3 / 1024.0) * math.sin(4.0 * phi)
        - (35.0 * e2**3 / 3072.0) * math.sin(6.0 * phi)
    )

    x = x0 + k0 * n * (
        aa
        + (1.0 - t + c) * aa**3 / 6.0
        + (5.0 - 18.0 * t + t * t + 72.0 * c - 58.0 * ep2) * aa**5 / 120.0
    )
    y = y0 + k0 * (
        m
        + n * tan_p * (
            aa**2 / 2.0
            + (5.0 - t + 9.0 * c + 4.0 * c * c) * aa**4 / 24.0
            + (61.0 - 58.0 * t + t * t + 600.0 * c - 330.0 * ep2) * aa**6 / 720.0
        )
    )
    return round(x, 2), round(y, 2)


# ── 2. ENRIQUECIMIENTO TOPOGRÁFICO Y TERRITORIAL DESDE MALLAS INAB 250 M ─────
class InabGeoLookup:
    def __init__(self):
        self.dem = None
        self.muni_u16 = None
        self.muni_cat = {}
        self.bbox = [-92.30, 13.70, -88.15, 17.85]
        dem_p = os.path.join(REPO_ROOT, "data", "dem", "dem_guatemala_20m_grid.npz")
        msk_p = os.path.join(REPO_ROOT, "data", "metadata", "gt_muni_eco_masks_250m.npz")
        if os.path.exists(dem_p):
            d = np.load(dem_p)
            self.dem = d["dem_m_i16"]
            self.bbox = [float(v) for v in d["bbox"]]
        if os.path.exists(msk_p):
            m = np.load(msk_p)
            self.muni_u16 = m["muni_code_u16"]
            self.muni_cat = json.loads(str(m["muni_meta_json"]))

    def lookup(self, lat: float, lon: float):
        lon_min, lat_min, lon_max, lat_max = self.bbox
        alt = ""
        muni = ""
        depto = ""
        if self.dem is not None and lon_min <= lon <= lon_max and lat_min <= lat <= lat_max:
            H, W = self.dem.shape
            r = int(np.clip(round((lat_max - lat) / (lat_max - lat_min) * (H - 1)), 0, H - 1))
            c = int(np.clip(round((lon - lon_min) / (lon_max - lon_min) * (W - 1)), 0, W - 1))
            val = int(self.dem[r, c])
            if -50 <= val <= 4300:
                alt = str(val)
            if self.muni_u16 is not None:
                mcod = int(self.muni_u16[r, c])
                meta = self.muni_cat.get(str(mcod))
                if meta:
                    muni = meta.get("municipio", "")
                    depto = meta.get("depto", "")
        return alt, muni, depto


# ── 3. CLIENTE API REDMET ICC (HTTP BASIC AUTH) ──────────────────────────────
def resolve_icc_credentials():
    user = os.environ.get("ICC_API_USER", "").strip()
    pwd = os.environ.get("ICC_API_PASSWORD", "").strip()
    raw_cfg = os.environ.get("ICC_API_CONFIG", "").strip()
    if raw_cfg and (not user or not pwd):
        try:
            cfg = json.loads(raw_cfg)
            user = str(cfg.get("user") or cfg.get("email") or user).strip()
            pwd = str(cfg.get("password") or pwd).strip()
        except Exception:
            pass
    if not user or not pwd:
        env_p = os.path.join(REPO_ROOT, ".env")
        if os.path.exists(env_p):
            with open(env_p, "r", encoding="utf-8-sig") as fh:
                for ln in fh:
                    s = ln.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"').strip("'")
                    if k == "ICC_API_USER" and not user:
                        user = v
                    elif k == "ICC_API_PASSWORD" and not pwd:
                        pwd = v
    if not user or not pwd:
        raise RuntimeError("Faltan secretos ICC_API_USER y/o ICC_API_PASSWORD en el entorno.")
    return (user, pwd)


def fetch_icc_stations(auth: tuple) -> list:
    url = f"{ICC_BASE_URL}/redmet/estaciones"
    hdrs = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "SIG-INAB-REDMET/1.0"}
    resp = requests.get(url, auth=auth, headers=hdrs, timeout=30)
    resp.raise_for_status()
    doc = resp.json()
    raw_list = doc.get("estaciones") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
    stations = []
    for st in raw_list:
        if not isinstance(st, dict):
            continue
        activa = int(st.get("activa", 1) or 0)
        if activa != 1:
            continue
        try:
            st_id = int(st.get("estacionid"))
            lat = float(st.get("latitud"))
            lon = float(st.get("longitud"))
        except (TypeError, ValueError):
            continue
        if not (13.4 <= lat <= 18.2 and -92.6 <= lon <= -88.0):
            continue
        # Por privacidad estricta NO conservamos campo "finca" en los CSVs
        codigo = str(st.get("codigo") or f"ICC-{st_id}").strip()
        stations.append({"id": st_id, "codigo": codigo, "lat": lat, "lon": lon})
    return stations


class IccDailyFetcher:
    """Detecta automáticamente si getlecturasdia acepta GET+json, GET+params o POST+json."""
    def __init__(self, auth: tuple):
        self.auth = auth
        self.hdrs = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "SIG-INAB-REDMET/1.0"}
        self.mode = None  # "get_json" | "get_params" | "post_json"

    def _call(self, mode: str, payload: dict):
        url = f"{ICC_BASE_URL}/getlecturasdia"
        if mode == "get_json":
            return requests.request("GET", url, auth=self.auth, headers=self.hdrs, json=payload, timeout=35)
        if mode == "get_params":
            return requests.get(url, auth=self.auth, headers=self.hdrs, params=payload, timeout=35)
        return requests.post(url, auth=self.auth, headers=self.hdrs, json=payload, timeout=35)

    def fetch(self, st_id: int, d_ini: datetime.date, d_fin: datetime.date) -> list:
        payload = {
            "fechaini": f"{d_ini.isoformat()} 00:00",
            "fechafin": f"{d_fin.isoformat()} 23:59",
            "estacionid": int(st_id),
        }
        modes = [self.mode] if self.mode else ["get_json", "get_params", "post_json"]
        for m in modes:
            for att in range(2):
                try:
                    resp = self._call(m, payload)
                    if resp.status_code == 200:
                        doc = resp.json()
                        if isinstance(doc, dict) and int(doc.get("codigoerror", 0) or 0) == 0 and "data" in doc:
                            self.mode = m
                            return doc.get("data") or []
                        if isinstance(doc, list):
                            self.mode = m
                            return doc
                except Exception:
                    if att == 0:
                        time.sleep(0.8)
        return []


def probe_earliest_history_year(fetcher: IccDailyFetcher, sample_stations: list, current_year: int) -> dict:
    """Sondea años hacia atrás en hasta 3 estaciones para descubrir desde qué fecha hay datos en REDMET."""
    earliest_date = None
    years_with_data = []
    for yr in range(current_year, 2009, -1):
        found_yr = None
        for st in sample_stations[:3]:
            rows = fetcher.fetch(st["id"], datetime.date(yr, 1, 1), datetime.date(yr, 1, 15))
            if not rows:
                rows = fetcher.fetch(st["id"], datetime.date(yr, 6, 1), datetime.date(yr, 6, 15))
            if rows:
                days = sorted(str(r.get("dia") or "")[:10] for r in rows if r.get("dia"))
                if days:
                    found_yr = days[0]
                    break
        if found_yr:
            years_with_data.append(yr)
            earliest_date = found_yr
        elif years_with_data:
            # Si encontramos un año sin datos tras encontrar años válidos, detener sondeo
            break
    return {
        "anio_mas_antiguo_detectado": min(years_with_data) if years_with_data else None,
        "fecha_muestra_mas_antigua": earliest_date,
        "anios_con_datos_sondeados": sorted(years_with_data),
    }


def parse_float_qc(val, lo: float, hi: float):
    if val in (None, "", "None", "null"):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < lo or f > hi:
        return None
    return f


def fmt_opt(val, dec: int = 2) -> str:
    return "" if val is None else f"{val:.{dec}f}"


# ── 4. GESTIÓN OWNCLOUD PRIVADA (LECTURA / ESCRITURA) ────────────────────────
def get_owncloud_github_root():
    """Resuelve base_url y auth apuntando a CLIMA/GITHUB (usa OWNCLOUD_CONFIG o fallback OWNCLOUD_CLIMA_CONFIG)."""
    b, a = resolve_owncloud_connection()
    if b and a:
        return b, a, False  # False => raíz es GITHUB directamente
    bc, ac = resolve_clima_connection()
    if bc and ac:
        return bc, ac, True  # True => raíz es CLIMA (prefijo GITHUB/)
    return None, None, False


def download_from_github_oc(rel_path: str, local_path: str) -> bool:
    b, a, is_clima = get_owncloud_github_root()
    if not b or not a:
        return False
    remote = f"GITHUB/{rel_path.lstrip('/')}" if is_clima else rel_path.lstrip("/")
    return download_remote_file(b, remote, local_path, a, timeout=60)


def upload_to_github_oc(uploads: list) -> int:
    b, a, is_clima = get_owncloud_github_root()
    if not b or not a:
        return 0
    if is_clima:
        prefixed = [{"local_path": u["local_path"], "remote_dir": f"GITHUB/{u['remote_dir'].strip('/')}", "remote_name": u.get("remote_name")} for u in uploads]
        return upload_files_to_clima(prefixed, max_total_seconds=240)
    return upload_files_to_owncloud(uploads, max_total_seconds=240)


# ── 5. FUSIÓN HOMOLOGADA ANACAFE + ICC (ESTRICTAMENTE PRIVADA EN OWNCLOUD) ──
def build_integrated_anacafe_icc_csv(icc_rows_by_key: dict, tmp_dir: str, geo: InabGeoLookup = None) -> tuple:
    """
    Combina el histórico maestro de ANACAFE + el histórico maestro del ICC en un
    único CSV estandarizado (estaciones_integradas_diario.csv) guardado solo en ownCloud.
    """
    anacafe_local = os.path.join(REPO_ROOT, "data", "estaciones", "01_HISTORICO", "anacafe_historico_diario.csv")
    if not os.path.exists(anacafe_local) or os.path.getsize(anacafe_local) < 512:
        anacafe_local = os.path.join(tmp_dir, "anacafe_historico_diario.csv")
        download_from_github_oc(f"{OC_FOLDERS['anacafe_historico']}/anacafe_historico_diario.csv", anacafe_local)

    integrated = {}
    ana_dates, icc_dates = set(), set()

    # A. Cargar ANACAFE
    if os.path.exists(anacafe_local):
        with open(anacafe_local, "r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                dt = str(r.get("fecha") or "").strip()[:10]
                sid = str(r.get("id_estacion") or "").strip()
                if not dt or not sid:
                    continue
                ana_dates.add(dt)
                alt_s = str(r.get("altitud_msnm") or "").strip()
                if (not alt_s or alt_s in ("0", "0.0", "None")) and geo is not None:
                    try:
                        alt_dem, _, _ = geo.lookup(float(r.get("latitud")), float(r.get("longitud")))
                        if alt_dem:
                            alt_s = alt_dem
                    except Exception:
                        pass
                integrated[("ANACAFE", sid, dt)] = {
                    "fuente": "ANACAFE",
                    "id_estacion": sid,
                    "codigo": f"ANA-{sid}",
                    "municipio": r.get("municipio", ""),
                    "departamento": r.get("departamento", ""),
                    "altitud_msnm": alt_s,
                    "latitud": r.get("latitud", ""),
                    "longitud": r.get("longitud", ""),
                    "gtm_x": r.get("gtm_x", ""),
                    "gtm_y": r.get("gtm_y", ""),
                    "fecha": dt,
                    "temp_media_c": r.get("temp_media_c", ""),
                    "temp_max_c": r.get("temp_max_c", ""),
                    "temp_min_c": r.get("temp_min_c", ""),
                    "humedad_rel_pct": r.get("humedad_rel_pct", ""),
                    "precipitacion_mm": r.get("precipitacion_mm", ""),
                    "viento_kmh": r.get("viento_max_kmh", ""),
                    "radiacion_media_wm2": r.get("radiacion_media_wm2", ""),
                    "punto_rocio_c": r.get("punto_rocio_c", ""),
                    "humedad_suelo_pct": r.get("humedad_suelo_pct", ""),
                }

    # B. Cargar ICC
    for (sid, dt), r in icc_rows_by_key.items():
        icc_dates.add(dt)
        integrated[("ICC", sid, dt)] = {
            "fuente": "ICC",
            "id_estacion": sid,
            "codigo": r.get("codigo", f"ICC-{sid}"),
            "municipio": r.get("municipio", ""),
            "departamento": r.get("departamento", ""),
            "altitud_msnm": r.get("altitud_msnm", ""),
            "latitud": r.get("latitud", ""),
            "longitud": r.get("longitud", ""),
            "gtm_x": r.get("gtm_x", ""),
            "gtm_y": r.get("gtm_y", ""),
            "fecha": dt,
            "temp_media_c": r.get("temp_media_c", ""),
            "temp_max_c": r.get("temp_max_c", ""),
            "temp_min_c": r.get("temp_min_c", ""),
            "humedad_rel_pct": r.get("humedad_rel_pct", ""),
            "precipitacion_mm": r.get("precipitacion_mm", ""),
            "viento_kmh": r.get("viento_media_kmh", ""),
            "radiacion_media_wm2": r.get("radiacion_media_wm2", ""),
            "punto_rocio_c": "",
            "humedad_suelo_pct": "",
        }

    sorted_keys = sorted(integrated.keys(), key=lambda k: (k[2], k[0], k[1]))
    raw_integrated_rows = [integrated[k] for k in sorted_keys]

    # Control de calidad automático OMM-488 / OMM-1203 con Buddy Check espacial
    labeled_rows, clean_rows, qc_report = run_wmo_qc_on_integrated(raw_integrated_rows)

    out_csv = os.path.join(tmp_dir, "estaciones_integradas_diario.csv")
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=INTEGRATED_CSV_COLUMNS)
        w.writeheader()
        w.writerows(labeled_rows)

    clean_csv = os.path.join(tmp_dir, "estaciones_integradas_limpias.csv")
    with open(clean_csv, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=INTEGRATED_CSV_COLUMNS)
        w.writeheader()
        w.writerows(clean_rows)

    qc_json = os.path.join(tmp_dir, "reporte_qc_estaciones.json")
    with open(qc_json, "w", encoding="utf-8") as fh:
        json.dump(qc_report, fh, ensure_ascii=False, indent=2)

    overlap = sorted(ana_dates & icc_dates)
    compat = {
        "anacafe_fechas": len(ana_dates),
        "anacafe_rango": [min(ana_dates), max(ana_dates)] if ana_dates else [],
        "icc_fechas": len(icc_dates),
        "icc_rango": [min(icc_dates), max(icc_dates)] if icc_dates else [],
        "fechas_traslape_comunes": len(overlap),
        "rango_traslape": [overlap[0], overlap[-1]] if overlap else [],
        "total_filas_integradas": len(labeled_rows),
        "total_filas_limpias_qc": len(clean_rows),
        "qc_resumen_por_fuente": qc_report.get("resumen_por_fuente"),
    }
    return out_csv, clean_csv, qc_json, compat


# ── 6. FLUJO PRINCIPAL ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Recolector privado REDMET ICC -> ownCloud 05_ICC (CERO GitHub)")
    parser.add_argument("--days-back", type=int, default=45, help="Ventana móvil de días a cosechar (default 45)")
    parser.add_argument("--start-date", type=str, default="", help="Fecha inicial explícita YYYY-MM-DD para backfill histórico")
    parser.add_argument("--probe-history", action="store_true", help="Sondear el año más antiguo disponible en REDMET")
    args = parser.parse_args()

    t0 = time.monotonic()
    now_gt = datetime.datetime.now(GT_TZ)
    today_gt = now_gt.date()
    now_utc_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    print("=== RECOLECTOR PRIVADO REDMET ICC -> OWNCLOUD 05_ICC (CERO GITHUB) ===", flush=True)
    auth = resolve_icc_credentials()
    geo = InabGeoLookup()

    # Directorio efímero fuera del repositorio (siempre eliminado al cerrar)
    tmp_dir = tempfile.mkdtemp(prefix="inab_icc_priv_")
    try:
        # 1. Descargar histórico maestro previo desde ownCloud 05_ICC (si existe)
        hist_local = os.path.join(tmp_dir, "icc_historico_diario.csv")
        has_prev = download_from_github_oc(f"{OC_FOLDERS['icc_historico']}/icc_historico_diario.csv", hist_local)
        rows_by_key = {}
        if has_prev and os.path.exists(hist_local):
            with open(hist_local, "r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    sid = str(r.get("id_estacion") or "").strip()
                    dt = str(r.get("fecha") or "").strip()[:10]
                    if sid and dt:
                        rows_by_key[(sid, dt)] = r
            print(f"✓ Histórico previo ICC cargado desde ownCloud: {len(rows_by_key)} filas.", flush=True)
        else:
            print("  Sin histórico ICC previo en ownCloud; iniciando archivo maestro.", flush=True)

        # 2. Catálogo oficial de estaciones activas autorizadas
        stations = fetch_icc_stations(auth)
        print(f"✓ Estaciones activas REDMET ICC autorizadas: {len(stations)}", flush=True)
        if not stations:
            raise RuntimeError("No se encontraron estaciones activas autorizadas en REDMET ICC.")

        # Enriquecer catálogo con DEM 20m, municipio, depto y GTM
        for st in stations:
            alt, muni, depto = geo.lookup(st["lat"], st["lon"])
            gx, gy = wgs84_to_gtm(st["lat"], st["lon"])
            st.update({"alt": alt, "muni": muni, "depto": depto, "gx": gx, "gy": gy})

        fetcher = IccDailyFetcher(auth)

        # 3. Sondeo de temporalidad histórica (automático si es la primera vez o --probe-history)
        history_probe = {}
        if args.probe_history or not has_prev:
            print("Sondeando fecha inicial histórica disponible en tu cuenta REDMET ICC...", flush=True)
            history_probe = probe_earliest_history_year(fetcher, stations, today_gt.year)
            print(f"✓ Sondeo histórico REDMET ICC: {json.dumps(history_probe, ensure_ascii=False)}", flush=True)

        # 4. Definir rango de cosecha y dividir en bloques de máximo 31 días
        if args.start_date.strip():
            start_d = datetime.date.fromisoformat(args.start_date.strip()[:10])
        else:
            eff_days = max(args.days_back, 90) if not has_prev else args.days_back
            start_d = today_gt - datetime.timedelta(days=eff_days)

        chunks = []
        cur = start_d
        while cur <= today_gt:
            end_c = min(cur + datetime.timedelta(days=30), today_gt)
            chunks.append((cur, end_c))
            cur = end_c + datetime.timedelta(days=1)

        print(f"Cosechando lecturas diarias ({start_d} .. {today_gt}, {len(chunks)} bloque(s) x {len(stations)} estaciones)...", flush=True)

        # Asegurar detección del modo HTTP antes de paralelizar
        _ = fetcher.fetch(stations[0]["id"], chunks[-1][0], chunks[-1][1])
        print(f"  ✓ Modo API getlecturasdia verificado: {fetcher.mode}", flush=True)

        def _harvest_station(st):
            out = []
            for d1, d2 in chunks:
                items = fetcher.fetch(st["id"], d1, d2)
                for it in items:
                    dia = str(it.get("dia") or "").strip()[:10]
                    if not dia:
                        continue
                    tavg = parse_float_qc(it.get("tempavg"), -8.0, 44.0)
                    tmin = parse_float_qc(it.get("tempmin"), -10.0, 40.0)
                    tmax = parse_float_qc(it.get("tempmax"), -5.0, 45.0)
                    rh = parse_float_qc(it.get("humedadavg"), 10.0, 100.0)
                    rh_min = parse_float_qc(it.get("humedadmin"), 10.0, 100.0)
                    rh_max = parse_float_qc(it.get("humedadmax"), 10.0, 100.0)
                    pp = parse_float_qc(it.get("lluviasum"), 0.0, 450.0)
                    viento = parse_float_qc(it.get("vientoavg"), 0.0, 180.0)
                    rad_tot = parse_float_qc(it.get("radiaciontotal"), 0.0, 150000.0)
                    # radiaciontotal en REDMET suele ser suma diaria de 96 lecturas cada 15 min (~22,000 => ~229 W/m2)
                    rad_wm2 = (rad_tot / 96.0) if (rad_tot is not None and rad_tot > 1400.0) else rad_tot

                    if tavg is None and pp is None and tmax is None:
                        continue
                    out.append({
                        "id_estacion": str(st["id"]),
                        "codigo": st["codigo"],
                        "municipio": st["muni"],
                        "departamento": st["depto"],
                        "altitud_msnm": st["alt"],
                        "latitud": f"{st['lat']:.6f}",
                        "longitud": f"{st['lon']:.6f}",
                        "gtm_x": f"{st['gx']:.2f}",
                        "gtm_y": f"{st['gy']:.2f}",
                        "fecha": dia,
                        "temp_media_c": fmt_opt(tavg, 2),
                        "temp_max_c": fmt_opt(tmax, 2),
                        "temp_min_c": fmt_opt(tmin, 2),
                        "humedad_rel_pct": fmt_opt(rh, 1),
                        "humedad_min_pct": fmt_opt(rh_min, 1),
                        "humedad_max_pct": fmt_opt(rh_max, 1),
                        "precipitacion_mm": fmt_opt(pp, 2),
                        "viento_media_kmh": fmt_opt(viento, 2),
                        "radiacion_total": fmt_opt(rad_tot, 1),
                        "radiacion_media_wm2": fmt_opt(rad_wm2, 1),
                        "actualizado_utc": now_utc_iso,
                    })
            return out

        new_count = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for st_rows in ex.map(_harvest_station, stations):
                for row in st_rows:
                    rows_by_key[(row["id_estacion"], row["fecha"])] = row
                    new_count += 1
        print(f"✓ Lecturas diarias ICC procesadas: {new_count} registros | Total maestro sin duplicados: {len(rows_by_key)}", flush=True)

        # 5. Guardar CSV histórico maestro ICC (en tmp_dir)
        sorted_keys = sorted(rows_by_key.keys(), key=lambda k: (k[1], int(k[0]) if k[0].isdigit() else k[0]))
        with open(hist_local, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=ICC_CSV_COLUMNS)
            w.writeheader()
            for k in sorted_keys:
                w.writerow(rows_by_key[k])

        # 6. Generar backups mensuales (1 CSV por cada mes calendario COMPLETADO en hora Guatemala)
        cur_ym = today_gt.strftime("%Y-%m")
        by_ym = {}
        for k in sorted_keys:
            ym = k[1][:7]
            if ym < cur_ym:
                by_ym.setdefault(ym, []).append(rows_by_key[k])

        monthly_uploads = []
        for ym, mrows in sorted(by_ym.items()):
            mp = os.path.join(tmp_dir, f"icc_mensual_{ym}.csv")
            with open(mp, "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=ICC_CSV_COLUMNS)
                w.writeheader()
                w.writerows(mrows)
            monthly_uploads.append({"local_path": mp, "remote_dir": OC_FOLDERS["icc_root"]})
        print(f"✓ Backups mensuales ICC cerrados generados: {len(monthly_uploads)} ({sorted(by_ym.keys())})", flush=True)

        # 7. Construir CSV integrado ANACAFE + ICC con limpieza QA/QC OMM-488 (privado en ownCloud)
        int_csv, clean_csv, qc_json, compat = build_integrated_anacafe_icc_csv(rows_by_key, tmp_dir, geo=geo)
        print(f"✓ CSV integrado + limpio OMM-488 generado: {json.dumps(compat, ensure_ascii=False)}", flush=True)

        # 8. Guardar metadata privada en ownCloud (diagnóstico de unidades, fechas y compatibilidad)
        meta_path = os.path.join(tmp_dir, "icc_metadata.json")
        all_dates = sorted({k[1] for k in rows_by_key})
        meta_doc = {
            "actualizado_utc": now_utc_iso,
            "actualizado_gt": now_gt.strftime("%d/%m/%Y %H:%M (Hora Guatemala)"),
            "privacidad": "ESTRICTAMENTE PRIVADO — SOLO OWNCLOUD INAB (CERO PUBLICACIÓN EN GITHUB)",
            "estaciones_activas_autorizadas": len(stations),
            "total_registros_maestro_icc": len(rows_by_key),
            "rango_fechas_en_maestro": [all_dates[0], all_dates[-1]] if all_dates else [],
            "sondeo_historico_redmet": history_probe,
            "compatibilidad_anacafe_icc": compat,
            "meses_cerrados_respaldados": sorted(by_ym.keys()),
        }
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta_doc, fh, ensure_ascii=False, indent=2)

        # 9. Subir TODO exclusivamente a ownCloud privado (05_ICC)
        uploads = [
            {"local_path": hist_local, "remote_dir": OC_FOLDERS["icc_historico"]},
            {"local_path": meta_path, "remote_dir": OC_FOLDERS["icc_historico"]},
            {"local_path": qc_json, "remote_dir": OC_FOLDERS["icc_historico"]},
            {"local_path": int_csv, "remote_dir": OC_FOLDERS["icc_integrado"]},
            {"local_path": clean_csv, "remote_dir": OC_FOLDERS["icc_integrado"]},
        ] + monthly_uploads

        ok_n = upload_to_github_oc(uploads)
        print(f"✓ Sincronización privada ownCloud 05_ICC: {ok_n}/{len(uploads)} archivos subidos.", flush=True)
        print(f"=== HARVEST ICC PRIVADO FINALIZADO EN {time.monotonic() - t0:.1f}s ===", flush=True)
    finally:
        # Garantía absoluta: eliminar toda traza temporal local de datos ICC
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
