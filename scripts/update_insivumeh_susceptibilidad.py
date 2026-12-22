#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
PIPELINE QUINCENAL DE SUSCEPTIBILIDAD Y BOLETÍN CLIMÁTICO FORESTAL — SIG-INAB
=============================================================================
Fuente climática oficial primaria:
  - INSIVUMEH WRF (ownCloud CLIMA/INSIVUMEH/WRF/, modo estrictamente lectura):
      * Diagnóstico 15 días: ecmwf_bmj_4km/YYYYMMDD_00Z/geotiffs/ (4 km -> 250 m)
      * Perspectiva 15 días: regional/translated/ + gfsd1/translated/ (4 km -> 250 m)
      * Detección automática de Porcentaje_Saturacion_del_Suelo/ASMU|ASML
Fuentes complementarias validadas:
  - DEM Guatemala 20 m (INAB/IGN) @ 250 m/pix (data/dem/dem_guatemala_20m_grid.npz)
  - Red de Estaciones ANACAFE (calibración diaria residual + validación LOOCV)
  - Copernicus Sentinel-3 OLCI NDVI (300 m -> reesampleado bilineal a 250 m)
  - Memoria hídrica climatológica SPEI-3 / CDD (CHIRPS v3.0 / ERA5-Land)
  - Capas oficiales INAB (sin PII — whitelist estricta):
      * Municipios_SubregionesINAB (340 municipios, 22 deptos, regiones/subregiones, 5 REDD+)
      * Incentivos_Forestales_INAB_Vista (PINPEP, PROBOSQUE, PINFOR activos)
      * Obligaciones_de_Repoblación_Forestal (VIGENTE, COBRO)
      * TipoEcosistemasGuatemala_Geo (ecosistemas estratégicos)

Genera 5 Amenazas Oficiales + Perfil de Humedad de Suelo (Plantaciones):
  1. Incendios Forestales (CONAFOR México SPPIF: ISC + p_incendios_exp INSIVUMEH + viento + combustible)
  2. Sequía Forestal (CDI-WRF: lluvia 15d + soilw40_100/100_200 + Tmax/ET0 + NDVI 250m + SPEI-3)
  3. Deslizamientos en Zonas Forestales (pendiente DEM 20m + pp72h + pp15d + soilw3d + NDVI 250m)
  4. Heladas Forestales (Tmin absoluto calibrado 250m + s_frio WRF)
  5. Índice Integrado Multi-Amenaza Forestal (IAF) + Amenaza Dominante
  + Perfil de Humedad del Suelo (Déficit profundo / Solo superficie húmeda / Reserva radicular / Saturado)

Entregables:
  - GitHub Pages: layers/susceptibilidad/{diagnostico,perspectiva}/*.png
                  data/susceptibilidad/susceptibilidad_quincenal.json
  - ownCloud CLIMA/PRODUCTOS_BOLETIN/YYYY-MM_Q1|Q2/:
      01_RASTERS_250M/   (GeoTIFF LZW EPSG:4326 + GTM + README_BOLETIN.txt)
      02_TABLAS_ESTADISTICAS/ (CSV UTF-8 BOM + JSON + municipios_susceptibilidad.geojson)
      03_GRAFICOS_PNG/   (5 gráficas 300 DPI listas para boletín)
      04_MAPAS_BOLETIN/  (7 mapas cartográficos automáticos 300 DPI PNG + PDF)
      05_RESUMEN_CLIMATICO/ (ficha cuantitativa MD + HTML — solo diagnóstico climático)
=============================================================================
"""

import argparse
import concurrent.futures
import csv
import datetime
import gzip
import io
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import xml.sax.saxutils as _sax
import numpy as np
import requests
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.lines import Line2D

# Backend GeoTIFF dual: rasterio (GitHub Actions Ubuntu) o osgeo.gdal (ArcGIS Pro local)
try:
    import rasterio
    from rasterio.transform import from_bounds as rio_from_bounds
    from rasterio.warp import reproject as rio_reproject, Resampling as RioResampling, calculate_default_transform
    from rasterio.windows import from_bounds as rio_win_from_bounds
    HAS_RASTERIO = True
except ImportError:
    HAS_RASTERIO = False

try:
    from osgeo import gdal, osr
    gdal.UseExceptions()
    HAS_GDAL = True
except ImportError:
    HAS_GDAL = False

try:
    import climate_indices as _ci
    from climate_indices import (
        HumidityInputs as _CIHumidityInputs,
        RadiationInputs as _CIRadiationInputs,
        pet_penman_monteith as _ci_pm_eto,
    )
    HAS_CLIMATE_INDICES = True
    CLIMATE_INDICES_VERSION = getattr(_ci, "__version__", "unknown")
except ImportError:
    _ci = None
    _CIHumidityInputs = None
    _CIRadiationInputs = None
    _ci_pm_eto = None
    HAS_CLIMATE_INDICES = False
    CLIMATE_INDICES_VERSION = None

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from owncloud_client import (
    resolve_clima_connection,
    list_remote_dir,
    download_remote_file,
    upload_files_to_clima,
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ── CONSTANTES CARTOGRÁFICAS E INSTITUCIONALES ───────────────────────────────
GT_TZ = datetime.timezone(datetime.timedelta(hours=-6))
MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
    7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}
BBOX_GT = [-92.30, 13.70, -88.15, 17.85]  # lon_min, lat_min, lon_max, lat_max
GTM_PROJ4 = "+proj=tmerc +lat_0=0 +lon_0=-90.5 +k=0.9998 +x_0=500000 +y_0=0 +datum=WGS84 +units=m +no_defs"
BASE_INAB = "https://sig.inab.gob.gt/server/rest/services/Hosted"

CLASS_LABELS = {
    1: "Muy Baja",
    2: "Baja",
    3: "Moderada",
    4: "Alta",
    5: "Muy Alta",
}

# Paleta científica semáforo 5 clases (transparente en clase 0)
RISK_RGBA = np.array([
    [0,   0,   0,   0],     # 0 NoData
    [22,  163, 74,  215],   # 1 Muy Baja (#16a34a)
    [132, 204, 22,  220],   # 2 Baja (#84cc16)
    [250, 204, 21,  230],   # 3 Moderada (#facc15)
    [249, 115, 22,  240],   # 4 Alta (#f97316)
    [220, 38,  38,  248],   # 5 Muy Alta / Extrema (#dc2626)
], dtype=np.uint8)

RISK_HEX = ["#16a34a", "#84cc16", "#facc15", "#f97316", "#dc2626"]

# Paleta específica para Heladas (frío azul-violeta en clases altas)
FROST_RGBA = np.array([
    [0,   0,   0,   0],
    [22,  163, 74,  180],   # 1 Sin riesgo (>10 °C)
    [56,  189, 248, 210],   # 2 Baja (6-10 °C)
    [59,  130, 246, 228],   # 3 Moderada (3-6 °C)
    [124, 58,  237, 242],   # 4 Alta (0.5-3 °C)
    [219, 39,  119, 250],   # 5 Muy Alta / Helada severa (<=0.5 °C)
], dtype=np.uint8)
FROST_HEX = ["#16a34a", "#38bdf8", "#3b82f6", "#7c3aed", "#db2777"]

# Paleta Perfil de Humedad de Suelo (Plantaciones Pieza 1)
SOIL_PROFILE_LABELS = {
    1: "Déficit profundo",
    2: "Solo superficie húmeda",
    3: "Reserva radicular adecuada",
    4: "Suelo saturado",
}
SOIL_PROFILE_RGBA = np.array([
    [0,   0,   0,   0],
    [220, 38,  38,  238],   # 1 Déficit profundo (#dc2626)
    [245, 158, 11,  238],   # 2 Solo superficie húmeda (#f59e0b)
    [34,  197, 94,  230],   # 3 Reserva radicular adecuada (#22c55e)
    [37,  99,  235, 238],   # 4 Suelo saturado (#2563eb)
], dtype=np.uint8)
SOIL_PROFILE_HEX = ["#dc2626", "#f59e0b", "#22c55e", "#2563eb"]

REDD_NAMES = {
    "tierras_bajas": "Tierras Bajas del Norte",
    "sarstun_motagua": "Sarstún-Motagua",
    "centro_oriente": "Centro-oriente",
    "occidente": "Occidente",
    "costa_sur": "Costa Sur",
}

INAB_REGION_NAMES = {
    "I": "I Metropolitana",
    "II": "II Las Verapaces",
    "III": "III Nororiente",
    "IV": "IV Suroriente",
    "V": "V Central",
    "VI": "VI Suroccidente",
    "VII": "VII Noroccidente",
    "VIII": "VIII Petén",
    "IX": "IX Costa Sur",
    "X": "X Baja Verapaz",
}


# ── LECTURA / ESCRITURA DE GEOTIFFS (DUAL RASTERIO / GDAL) ───────────────────
def read_geotiff_to_master(tif_path: str, lats_1d: np.ndarray, lons_1d: np.ndarray, fill_nan: float = np.nan):
    """Lee un GeoTIFF EPSG:4326 y lo remuestrea bilinealmente a la malla maestra 1840x1840 (250m)."""
    if not os.path.exists(tif_path):
        return None
    arr = None
    lon0 = lat0 = dlon = dlat = None
    nodata = None

    if HAS_RASTERIO:
        with rasterio.open(tif_path) as src:
            arr = src.read(1).astype(np.float32)
            nodata = src.nodata
            tr = src.transform
            lon0, dlon = float(tr.c), float(tr.a)
            lat0, dlat = float(tr.f), float(tr.e)
    elif HAS_GDAL:
        ds = gdal.Open(tif_path)
        if ds is None:
            return None
        band = ds.GetRasterBand(1)
        arr = band.ReadAsArray().astype(np.float32)
        nodata = band.GetNoDataValue()
        gt = ds.GetGeoTransform()
        lon0, dlon = float(gt[0]), float(gt[1])
        lat0, dlat = float(gt[3]), float(gt[5])
        ds = None
    else:
        raise RuntimeError("Se requiere rasterio o osgeo.gdal para leer GeoTIFF WRF.")

    if arr is None or arr.size == 0:
        return None

    # Limpieza física de NoData
    invalid = ~np.isfinite(arr) | (arr < -9000.0) | (arr > 9000.0)
    if nodata is not None and np.isfinite(nodata):
        invalid |= np.isclose(arr, float(nodata), atol=1e-3)

    if np.all(invalid):
        return None

    # Rellenar NoData internos con mediana válida antes de interpolación bilineal (evita bordes sucios)
    if np.any(invalid):
        med = float(np.median(arr[~invalid]))
        arr = arr.copy()
        arr[invalid] = med

    # Coordenadas de píxel (centro de celda = +0.5)
    rows_src = (lats_1d - (lat0 + 0.5 * dlat)) / dlat
    cols_src = (lons_1d - (lon0 + 0.5 * dlon)) / dlon

    H, W = len(lats_1d), len(lons_1d)
    rr = np.broadcast_to(rows_src[:, None], (H, W))
    cc = np.broadcast_to(cols_src[None, :], (H, W))
    out = map_coordinates(arr, [rr, cc], order=1, mode="nearest").astype(np.float32)
    return out


def write_geotiff(path: str, arr: np.ndarray, bbox: list, nodata_val=-9999.0, dtype_str="float32", write_gtm_copy: str = None):
    """Escribe GeoTIFF LZW en EPSG:4326 y opcionalmente su réplica reproyectada a GTM."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    H, W = arr.shape
    lon_min, lat_min, lon_max, lat_max = bbox
    data = np.asarray(arr, dtype=np.float32 if dtype_str == "float32" else np.uint8)

    if HAS_RASTERIO:
        tr = rio_from_bounds(lon_min, lat_min, lon_max, lat_max, W, H)
        profile = {
            "driver": "GTiff",
            "height": H,
            "width": W,
            "count": 1,
            "dtype": data.dtype,
            "crs": "EPSG:4326",
            "transform": tr,
            "nodata": nodata_val,
            "compress": "lzw",
            "tiled": True,
        }
        with rasterio.open(path, "w", **profile) as dst:
            dst.write(data, 1)

        if write_gtm_copy:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(write_gtm_copy)), exist_ok=True)
                with rasterio.open(path) as src:
                    dst_tr, dst_w, dst_h = calculate_default_transform(
                        src.crs, GTM_PROJ4, src.width, src.height, *src.bounds
                    )
                    gtm_prof = src.profile.copy()
                    gtm_prof.update({
                        "crs": GTM_PROJ4,
                        "transform": dst_tr,
                        "width": dst_w,
                        "height": dst_h,
                    })
                    resamp = RioResampling.nearest if dtype_str == "uint8" else RioResampling.bilinear
                    with rasterio.open(write_gtm_copy, "w", **gtm_prof) as gdst:
                        rio_reproject(
                            source=rasterio.band(src, 1),
                            destination=rasterio.band(gdst, 1),
                            src_transform=src.transform,
                            src_crs=src.crs,
                            dst_transform=dst_tr,
                            dst_crs=GTM_PROJ4,
                            resampling=resamp,
                            dst_nodata=nodata_val,
                        )
            except Exception as exc:
                print(f"  Aviso GTM ({os.path.basename(write_gtm_copy)}): {exc}", flush=True)
    elif HAS_GDAL:
        drv = gdal.GetDriverByName("GTiff")
        gdt = gdal.GDT_Float32 if dtype_str == "float32" else gdal.GDT_Byte
        ds = drv.Create(path, W, H, 1, gdt, options=["COMPRESS=LZW", "TILED=YES"])
        ds.SetGeoTransform((lon_min, (lon_max - lon_min) / W, 0.0, lat_max, 0.0, -(lat_max - lat_min) / H))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        ds.SetProjection(srs.ExportToWkt())
        band = ds.GetRasterBand(1)
        band.SetNoDataValue(float(nodata_val))
        band.WriteArray(data)
        ds = None

        if write_gtm_copy:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(write_gtm_copy)), exist_ok=True)
                resamp = "near" if dtype_str == "uint8" else "bilinear"
                gdal.Warp(
                    write_gtm_copy,
                    path,
                    dstSRS=GTM_PROJ4,
                    resampleAlg=resamp,
                    dstNodata=float(nodata_val),
                    creationOptions=["COMPRESS=LZW", "TILED=YES"],
                )
            except Exception as exc:
                print(f"  Aviso GTM ({os.path.basename(write_gtm_copy)}): {exc}", flush=True)


def decode_u16_png_to_master(png_path: str, vmin: float, vmax: float, lats_1d: np.ndarray, lons_1d: np.ndarray):
    """
    Decodifica un PNG lossless RGB-16bit de AstrOnium (en proyección Web Mercator EPSG:3857)
    y lo remuestrea bilinealmente a nuestra malla geográfica maestra 250 m (EPSG:4326, 1840x1840).
    """
    if not os.path.exists(png_path):
        return None
    arr = np.array(Image.open(png_path).convert("RGB"), dtype=np.uint16)
    q = (arr[:, :, 0] << 8) | arr[:, :, 1]
    src = np.full(q.shape, np.nan, dtype=np.float32)
    valid = q < 65535
    if not np.any(valid):
        return None
    src[valid] = vmin + (q[valid].astype(np.float32) / 65534.0) * (vmax - vmin)
    # Rellenar NaN con mediana para evitar artefactos en borde de remuestreo
    med = float(np.nanmedian(src))
    src_fill = np.where(np.isfinite(src), src, med).astype(np.float32)

    sh, sw = src_fill.shape
    lon_min, lat_min, lon_max, lat_max = BBOX_GT

    def _lat_to_merc_y(lat_arr):
        rad = np.deg2rad(np.clip(lat_arr, -85.0, 85.0))
        return np.log(np.tan(np.pi / 4.0 + rad / 2.0))

    y_top = _lat_to_merc_y(lat_max)
    y_bot = _lat_to_merc_y(lat_min)
    y_tgt = _lat_to_merc_y(lats_1d)

    rows = (y_top - y_tgt) / (y_top - y_bot) * (sh - 1)
    cols = (lons_1d - lon_min) / (lon_max - lon_min) * (sw - 1)

    H, W = len(lats_1d), len(lons_1d)
    rr = np.broadcast_to(rows[:, None], (H, W))
    cc = np.broadcast_to(cols[None, :], (H, W))
    return map_coordinates(src_fill, [rr, cc], order=1, mode="nearest").astype(np.float32)


def export_web_mercator_class_png(class_arr: np.ndarray, palette_rgba: np.ndarray, out_png: str, size: int = 720):
    """
    Reproyecta una matriz categórica (0..N) en EPSG:4326 (1840x1840) hacia Web Mercator (EPSG:3857)
    de size x size píxeles para alineación exacta en Leaflet L.imageOverlay.
    """
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    H, W = class_arr.shape
    lon_min, lat_min, lon_max, lat_max = BBOX_GT

    def _lat_to_merc_y(lat_v):
        rad = math.radians(lat_v)
        return math.log(math.tan(math.pi / 4.0 + rad / 2.0))

    y_top = _lat_to_merc_y(lat_max)
    y_bot = _lat_to_merc_y(lat_min)
    merc_ys = np.linspace(y_top, y_bot, size, dtype=np.float64)
    tgt_lats = np.rad2deg(2.0 * np.arctan(np.exp(merc_ys)) - math.pi / 2.0)
    tgt_lons = np.linspace(lon_min, lon_max, size, dtype=np.float64)

    rows = np.clip(np.round((lat_max - tgt_lats) / (lat_max - lat_min) * (H - 1)).astype(np.int32), 0, H - 1)
    cols = np.clip(np.round((tgt_lons - lon_min) / (lon_max - lon_min) * (W - 1)).astype(np.int32), 0, W - 1)

    merc_cls = class_arr[np.ix_(rows, cols)]
    merc_cls = np.clip(merc_cls, 0, len(palette_rgba) - 1)
    rgba = palette_rgba[merc_cls]
    Image.fromarray(rgba, mode="RGBA").save(out_png, optimize=True)


# ── NORMALIZACIÓN Y UTILIDADES BIOFÍSICAS ────────────────────────────────────
def clamp01(x: np.ndarray) -> np.ndarray:
    return np.clip(x, 0.0, 1.0).astype(np.float32)


def norm_linear(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return clamp01((x - lo) / max(hi - lo, 1e-6))


def score_to_class5(score_0_100: np.ndarray, gt_mask: np.ndarray) -> np.ndarray:
    """Clasifica índice continuo 0-100 en 5 clases oficiales: 1=Muy Baja..5=Muy Alta."""
    cls = np.zeros(score_0_100.shape, dtype=np.uint8)
    valid = gt_mask & np.isfinite(score_0_100)
    s = score_0_100
    cls[valid & (s < 20.0)] = 1
    cls[valid & (s >= 20.0) & (s < 40.0)] = 2
    cls[valid & (s >= 40.0) & (s < 60.0)] = 3
    cls[valid & (s >= 60.0) & (s < 80.0)] = 4
    cls[valid & (s >= 80.0)] = 5
    return cls


def _compute_et0_fao56_numpy(
    tmax_c: np.ndarray,
    tmin_c: np.ndarray,
    rh_mean_pct: np.ndarray,
    u10_ms: np.ndarray,
    elev_m: np.ndarray,
    doy: int,
    lats_2d: np.ndarray,
) -> np.ndarray:
    """
    Implementación NumPy exacta de FAO-56 Penman-Monteith (Allen et al., 1998:
    Ec. 6, 7–8, 11–13, 19, 21, 37–40, 47 y 50) como respaldo equivalente cuando
    `climate_indices` no está instalado localmente.
    """
    tmean = 0.5 * (tmax_c + tmin_c)
    e_tmax = 0.6108 * np.exp((17.27 * tmax_c) / (tmax_c + 237.3))
    e_tmin = 0.6108 * np.exp((17.27 * tmin_c) / (tmin_c + 237.3))
    es = 0.5 * (e_tmax + e_tmin)
    ea = np.clip(es * (rh_mean_pct / 100.0), 0.05, es * 0.995)
    vpd = np.maximum(es - ea, 0.01)

    e_tmean = 0.6108 * np.exp((17.27 * tmean) / (tmean + 237.3))
    delta = (4098.0 * e_tmean) / ((tmean + 237.3) ** 2)

    p_atm = 101.3 * ((293.0 - 0.0065 * elev_m) / 293.0) ** 5.26
    gamma = 0.000665 * p_atm

    phi = np.deg2rad(lats_2d)
    dr = 1.0 + 0.033 * math.cos(2.0 * math.pi * doy / 365.0)
    decl = 0.409 * math.sin(2.0 * math.pi * doy / 365.0 - 1.39)
    ws = np.arccos(np.clip(-np.tan(phi) * np.tan(decl), -0.999, 0.999))
    ra = (24.0 * 60.0 / math.pi) * 0.0820 * dr * (
        ws * np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.sin(ws)
    )
    ra = np.maximum(ra, 1.0)
    rso = (0.75 + 2e-5 * elev_m) * ra
    # Radiación solar por rango térmico FAO-56 Ec. 50 (k_Rs = 0.16 interior, acotada por Rso)
    rs = np.minimum(0.16 * np.sqrt(np.maximum(tmax_c - tmin_c, 0.5)) * ra, rso)
    rns = 0.77 * rs

    sigma = 4.903e-9
    rel_cloud = np.clip(rs / np.maximum(rso, 1.0), 0.3, 1.0)
    rnl = (
        sigma
        * 0.5
        * ((tmax_c + 273.16) ** 4 + (tmin_c + 273.16) ** 4)
        * (0.34 - 0.14 * np.sqrt(ea))
        * (1.35 * rel_cloud - 0.35)
    )
    rn = np.maximum(rns - rnl, 0.5)

    # FAO-56 Ec. 47: conversión de viento a 10 m -> 2 m (factor 4.87 / ln(67.8*10 - 5.42) ≈ 0.748)
    u2 = u10_ms * (4.87 / math.log(67.8 * 10.0 - 5.42))
    num = 0.408 * delta * rn + gamma * (900.0 / (tmean + 273.0)) * u2 * vpd
    den = delta + gamma * (1.0 + 0.34 * u2)
    return num / np.maximum(den, 1e-4)


def compute_et0_fao56_wrf(
    tmax: np.ndarray,
    tmin: np.ndarray,
    rh_mean: np.ndarray,
    veld_mean_kmh: np.ndarray,
    dem_m: np.ndarray,
    doy: int,
    lats_1d: np.ndarray,
) -> np.ndarray:
    """
    ET0 diaria FAO-56 Penman-Monteith (mm/día) usando variables WRF INSIVUMEH:
    Tmax, Tmin, humedad relativa media (%), viento a 10 m (km/h → m/s medio diario)
    y elevación DEM_Guatemala_20m, con radiación solar estimada según FAO-56 Ec. 50.
    Motor primario: `climate_indices.pet_penman_monteith`; respaldo: NumPy FAO-56 exacto.
    """
    tmin_c = np.asarray(tmin, dtype=np.float64)
    tmax_c = np.maximum(np.asarray(tmax, dtype=np.float64), tmin_c + 0.5)
    rh_c = np.clip(np.asarray(rh_mean, dtype=np.float64), 10.0, 100.0)
    elev = np.clip(np.asarray(dem_m, dtype=np.float64), 0.0, 4500.0) if dem_m is not None else np.full_like(tmax_c, 500.0)
    # veldmax WRF es velocidad máxima diaria a 10 m en km/h; factor 0.65 estima media diaria (respaldo 2.67 m/s ≈ 2.0 m/s a 2 m)
    v_kmh = np.asarray(veld_mean_kmh, dtype=np.float64)
    u10_ms = np.where(v_kmh > 0.1, np.clip((v_kmh / 3.6) * 0.65, 0.5, 8.0), 2.67)
    lats_2d = np.broadcast_to(np.asarray(lats_1d, dtype=np.float64)[:, None], tmax_c.shape)
    doy_safe = int(max(1, min(365, doy)))

    if HAS_CLIMATE_INDICES and _ci_pm_eto is not None:
        try:
            et0 = _ci_pm_eto(
                daily_tmin_celsius=tmin_c,
                daily_tmax_celsius=tmax_c,
                latitude_degrees=lats_2d,
                elevation_m=elev,
                wind_speed_m_s=u10_ms,
                day_of_year=doy_safe,
                wind_speed_height_m=10.0,
                humidity=_CIHumidityInputs(rh_mean=rh_c),
                radiation=_CIRadiationInputs(coastal=False),
                soil_heat_flux_mj_m2_day=0.0,
            )
            et0 = np.asarray(et0, dtype=np.float64)
            if np.any(~np.isfinite(et0)):
                fb = _compute_et0_fao56_numpy(tmax_c, tmin_c, rh_c, u10_ms, elev, doy_safe, lats_2d)
                et0 = np.where(np.isfinite(et0), et0, fb)
            return np.clip(et0, 0.5, 11.0).astype(np.float32)
        except Exception as exc:
            print(f"Aviso climate_indices.pet_penman_monteith ({type(exc).__name__}): usando respaldo FAO-56 NumPy.", flush=True)

    et0_fb = _compute_et0_fao56_numpy(tmax_c, tmin_c, rh_c, u10_ms, elev, doy_safe, lats_2d)
    return np.clip(et0_fb, 0.5, 11.0).astype(np.float32)


def compute_et0_hargreaves(tmed: np.ndarray, tmax: np.ndarray, tmin: np.ndarray, doy: int, lats_1d: np.ndarray) -> np.ndarray:
    """ET0 diaria Hargreaves-Samani (mm/día, legado comparativo; producción usa compute_et0_fao56_wrf)."""
    dr = 1.0 + 0.033 * math.cos(2.0 * math.pi * doy / 365.0)
    delta = 0.409 * math.sin(2.0 * math.pi * doy / 365.0 - 1.39)
    phi = np.deg2rad(lats_1d)[:, None]
    ws = np.arccos(np.clip(-np.tan(phi) * math.tan(delta), -1.0, 1.0))
    ra_mj = (24.0 * 60.0 / math.pi) * 0.0820 * dr * (
        ws * np.sin(phi) * math.sin(delta) + np.cos(phi) * np.cos(delta) * np.sin(ws)
    )
    ra_mm = ra_mj * 0.408
    tdiff = np.maximum(tmax - tmin, 0.5)
    et0 = 0.0023 * (tmed + 17.8) * np.sqrt(tdiff) * ra_mm
    return np.clip(et0, 0.5, 11.0).astype(np.float32)


# ── CALIBRACIÓN DIARIA CON ESTACIONES ANACAFE + ICC (PRIVADO) + LOOCV ────────
def load_anacafe_daily_records(clima_base: str, clima_auth: tuple, cache_dir: str) -> dict:
    """
    Carga el histórico diario integrado ANACAFE + ICC desde la nube privada
    (GITHUB/05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_diario.csv) en memoria
    temporal efímera (eliminada inmediatamente tras lectura — CERO almacenamiento local ICC).
    Si aún no existe, usa anacafe_historico_diario.csv como respaldo automático.
    """
    by_date = {}
    csv_path = None
    is_ephemeral = False
    network_label = "ANACAFE"

    # 1. Prioridad: CSV privado integrado LIMPIO OMM-488 (ANACAFE + ICC, solo en memoria temporal)
    if clima_base and clima_auth:
        fd, tmp_int = tempfile.mkstemp(prefix="inab_int_priv_", suffix=".csv")
        os.close(fd)
        ok_int = download_remote_file(
            clima_base,
            "GITHUB/05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_limpias.csv",
            tmp_int,
            clima_auth,
            timeout=60,
        )
        if not (ok_int and os.path.exists(tmp_int) and os.path.getsize(tmp_int) > 1024):
            ok_int = download_remote_file(
                clima_base,
                "GITHUB/05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_diario.csv",
                tmp_int,
                clima_auth,
                timeout=60,
            )
        if ok_int and os.path.exists(tmp_int) and os.path.getsize(tmp_int) > 1024:
            csv_path = tmp_int
            is_ephemeral = True
            network_label = "ANACAFE + ICC limpio OMM-488 (privado)"
        else:
            try:
                os.remove(tmp_int)
            except OSError:
                pass

    # 2. Respaldo: ANACAFE local o en ownCloud
    if csv_path is None:
        local_candidates = [
            os.path.join(REPO_ROOT, "data", "estaciones", "01_HISTORICO", "anacafe_historico_diario.csv"),
            os.path.join(cache_dir, "anacafe_historico_diario.csv"),
        ]
        for cand in local_candidates:
            if os.path.exists(cand) and os.path.getsize(cand) > 1024:
                csv_path = cand
                break
        if csv_path is None and clima_base and clima_auth:
            dl_path = os.path.join(cache_dir, "anacafe_historico_diario.csv")
            ok = download_remote_file(
                clima_base, "GITHUB/04_ANACAFE/01_HISTORICO/anacafe_historico_diario.csv", dl_path, clima_auth, timeout=45
            )
            if ok:
                csv_path = dl_path

    if not csv_path or not os.path.exists(csv_path):
        print("  Aviso: histórico de estaciones no disponible; se usará WRF+DEM sin corrección residual.", flush=True)
        return by_date

    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                dt = str(row.get("fecha") or "").strip()[:10]
                if not dt:
                    continue
                try:
                    lat = float(row.get("latitud") or "")
                    lon = float(row.get("longitud") or "")
                except ValueError:
                    continue
                if not (13.6 <= lat <= 18.0 and -92.5 <= lon <= -88.0):
                    continue

                def _f(k):
                    v = row.get(k)
                    try:
                        return float(v) if v not in (None, "", "None") else None
                    except ValueError:
                        return None

                src_tag = str(row.get("fuente") or "ANACAFE").strip().upper()
                st_uid = f"{src_tag}:{row.get('id_estacion')}"
                by_date.setdefault(dt, []).append({
                    "id": st_uid,
                    "fuente": src_tag,
                    "lat": lat,
                    "lon": lon,
                    "tmed": _f("temp_media_c"),
                    "tmax": _f("temp_max_c"),
                    "tmin": _f("temp_min_c"),
                    "precip": _f("precipitacion_mm"),
                    "rh": _f("humedad_rel_pct"),
                })
    finally:
        if is_ephemeral and csv_path and os.path.exists(csv_path):
            try:
                os.remove(csv_path)
            except OSError:
                pass

    print(f"  ✓ Red de calibración ({network_label}) cargada en memoria: {len(by_date)} fechas históricas.", flush=True)
    return by_date


def calibrate_daily_grid_with_stations(
    grid_250m: np.ndarray,
    stations: list,
    var_key: str,
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
    max_abs_resid: float = 9.0,
    sigma_deg: float = 0.35,
    is_precip: bool = False,
):
    """
    Calibración diaria con estaciones limpias OMM-488 (ANACAFE + ICC privado):
      - Temperatura: corrección de residuales con decaimiento gaussiano (sigma=0.35°, ~38 km).
      - Precipitación: Regresión-Kriging (Hengl et al., 2007; Goudenhoofdt & Delobbe, 2009)
        con radio específico corto (sigma=0.18°, ~20 km; Goovaerts, 2000), ganancia adaptativa
        beta en [0, 1] para la deriva WRF y control suave de intermitencia seco/húmedo
        (Chappell et al., 2013), retornando suavemente al WRF oficial fuera de la red.
    Calcula métricas LOOCV (sin fuga de información) para trazabilidad científica.
    """
    if not stations or grid_250m is None:
        return grid_250m, []

    H, W = grid_250m.shape
    lon_min, lat_min, lon_max, lat_max = BBOX_GT
    pts_lat, pts_lon, obs_vals, mod_vals, st_ids = [], [], [], [], []

    for st in stations:
        ov = st.get(var_key)
        if ov is None or not np.isfinite(ov):
            continue
        if is_precip and (ov < 0.0 or ov > 350.0):
            continue
        if (not is_precip) and (ov < -10.0 or ov > 48.0):
            continue
        r = int(round((lat_max - st["lat"]) / (lat_max - lat_min) * (H - 1)))
        c = int(round((st["lon"] - lon_min) / (lon_max - lon_min) * (W - 1)))
        if not (0 <= r < H and 0 <= c < W):
            continue
        mv = float(grid_250m[r, c])
        if not np.isfinite(mv):
            continue
        resid = ov - mv
        if abs(resid) > max_abs_resid:
            continue
        pts_lat.append(st["lat"])
        pts_lon.append(st["lon"])
        obs_vals.append(ov)
        mod_vals.append(mv)
        st_ids.append(str(st.get("id") or f"{st['lat']:.4f},{st['lon']:.4f}"))

    n = len(obs_vals)
    if n < 5:
        return grid_250m, []

    pts_lat = np.array(pts_lat, dtype=np.float32)
    pts_lon = np.array(pts_lon, dtype=np.float32)
    obs_arr = np.array(obs_vals, dtype=np.float32)
    mod_arr = np.array(mod_vals, dtype=np.float32)
    res_arr = obs_arr - mod_arr

    sigma_eff = 0.18 if (is_precip and sigma_deg >= 0.30) else float(sigma_deg)
    inv_2s2 = 1.0 / (2.0 * sigma_eff * sigma_eff)
    d2_mat = (pts_lat[:, None] - pts_lat[None, :]) ** 2 + (pts_lon[:, None] - pts_lon[None, :]) ** 2
    w_mat = np.exp(-d2_mat * inv_2s2)
    np.fill_diagonal(w_mat, 0.0)
    w_sum = w_mat.sum(axis=1)

    ch, cw = 184, 184
    clats = np.linspace(lat_max, lat_min, ch, dtype=np.float32)
    clons = np.linspace(lon_min, lon_max, cw, dtype=np.float32)
    d2_lat = (clats[:, None] - pts_lat[None, :]) ** 2  # (ch, n)
    d2_lon = (clons[:, None] - pts_lon[None, :]) ** 2  # (cw, n)
    rr = np.linspace(0, ch - 1, H, dtype=np.float32)
    cc = np.linspace(0, cw - 1, W, dtype=np.float32)
    coords_250 = [np.broadcast_to(rr[:, None], (H, W)), np.broadcast_to(cc[None, :], (H, W))]

    if not is_precip:
        # Temperatura: corrección residual gaussiana estándar (mantiene R² ~0.90)
        loocv_corr = (w_mat @ res_arr) / (w_sum + 0.25)
        loocv_pred = mod_arr + loocv_corr
        loocv_pairs = list(zip(obs_arr.tolist(), mod_arr.tolist(), loocv_pred.tolist(), st_ids))

        corr_coarse = np.zeros((ch, cw), dtype=np.float32)
        wsum_coarse = np.full((ch, cw), 0.35, dtype=np.float32)
        for i in range(n):
            wi = np.exp(-(d2_lat[:, i:i+1] + d2_lon[None, :, i]) * inv_2s2)
            corr_coarse += wi * res_arr[i]
            wsum_coarse += wi
        corr_coarse = corr_coarse / wsum_coarse
        corr_250m = map_coordinates(corr_coarse, coords_250, order=1, mode="nearest").astype(np.float32)
        out = grid_250m + corr_250m
        return out.astype(np.float32), loocv_pairs

    # ── PRECIPITACIÓN: REGRESIÓN-KRIGING ADAPTATIVA + CONTROL DE INTERMITENCIA ──
    wet_ind = (obs_arr >= 0.2).astype(np.float32)
    ridge_pp = 0.15

    # 1) Validación cruzada estricta LOOCV (parámetros beta y ratio estimados sin la estación i)
    loocv_pred = np.zeros(n, dtype=np.float32)
    obs64 = obs_arr.astype(np.float64)
    mod64 = mod_arr.astype(np.float64)
    sum_o_all = float(np.sum(obs64))
    sum_m_all = float(np.sum(mod64))
    sum_mm_all = float(np.sum(mod64 * mod64))
    sum_mo_all = float(np.sum(mod64 * obs64))
    nm1 = max(n - 1, 1)

    for i in range(n):
        so = sum_o_all - obs64[i]
        sm = sum_m_all - mod64[i]
        mo = so / nm1
        mm = sm / nm1
        vm = (sum_mm_all - mod64[i] * mod64[i]) / nm1 - mm * mm
        cmo = (sum_mo_all - mod64[i] * obs64[i]) / nm1 - mm * mo
        beta_i = float(np.clip(cmo / vm, 0.0, 1.0)) if vm > 1e-4 else 0.0
        ratio_i = float(np.clip(so / max(sm, 0.5), 0.5, 2.0)) if so > 0.5 else 1.0

        ws = float(w_sum[i])
        alpha_i = ws / (ws + ridge_pp)
        if ws > 1e-6:
            y_loc_i = float(np.dot(w_mat[i], obs_arr)) / ws
            m_loc_i = float(np.dot(w_mat[i], mod_arr)) / ws
            p_wet_i = float(np.dot(w_mat[i], wet_ind)) / ws
        else:
            y_loc_i = float(mod_arr[i]) * ratio_i
            m_loc_i = float(mod_arr[i])
            p_wet_i = 1.0 if mod_arr[i] >= 0.2 else 0.0

        rk_i = max(0.0, y_loc_i + beta_i * (float(mod_arr[i]) - m_loc_i))
        pred_i = alpha_i * rk_i + (1.0 - alpha_i) * (float(mod_arr[i]) * ratio_i)
        if ws > 0.20 and p_wet_i < 0.08 and float(mod_arr[i]) < 0.2:
            pred_i = 0.0
        loocv_pred[i] = max(0.0, pred_i)

    loocv_pairs = list(zip(obs_arr.tolist(), mod_arr.tolist(), loocv_pred.tolist(), st_ids))

    # 2) Aplicación espacial en malla 250 m (retorna al WRF oficial donde no hay estaciones)
    mm_all = sum_m_all / n
    mo_all = sum_o_all / n
    vm_all = sum_mm_all / n - mm_all * mm_all
    cmo_all = sum_mo_all / n - mm_all * mo_all
    beta_all = float(np.clip(cmo_all / vm_all, 0.0, 1.0)) if vm_all > 1e-4 else 0.0

    wsum_c = np.zeros((ch, cw), dtype=np.float32)
    yw_c = np.zeros((ch, cw), dtype=np.float32)
    mw_c = np.zeros((ch, cw), dtype=np.float32)
    pw_c = np.zeros((ch, cw), dtype=np.float32)
    for i in range(n):
        wi = np.exp(-(d2_lat[:, i:i+1] + d2_lon[None, :, i]) * inv_2s2)
        wsum_c += wi
        yw_c += wi * obs_arr[i]
        mw_c += wi * mod_arr[i]
        if wet_ind[i] > 0.5:
            pw_c += wi

    safe_ws = np.maximum(wsum_c, 1e-6)
    yloc_c = np.where(wsum_c > 1e-6, yw_c / safe_ws, 0.0)
    mloc_c = np.where(wsum_c > 1e-6, mw_c / safe_ws, 0.0)
    pwet_c = np.where(wsum_c > 1e-6, pw_c / safe_ws, 1.0)

    wsum_250 = map_coordinates(wsum_c, coords_250, order=1, mode="nearest").astype(np.float32)
    yloc_250 = map_coordinates(yloc_c, coords_250, order=1, mode="nearest").astype(np.float32)
    mloc_250 = map_coordinates(mloc_c, coords_250, order=1, mode="nearest").astype(np.float32)
    pwet_250 = map_coordinates(pwet_c, coords_250, order=1, mode="nearest").astype(np.float32)

    alpha_250 = wsum_250 / (wsum_250 + ridge_pp)
    rk_250 = np.maximum(0.0, yloc_250 + beta_all * (grid_250m - mloc_250))
    # Fuera de la red de estaciones (alpha -> 0, ej. Petén/Izabal), conserva WRF oficial 250 m para fusión CHIRPS
    out = alpha_250 * rk_250 + (1.0 - alpha_250) * grid_250m
    out = np.where((wsum_250 > 0.20) & (pwet_250 < 0.08) & (grid_250m < 0.2), 0.0, out)
    out = np.maximum(out, 0.0)
    return out.astype(np.float32), loocv_pairs


def summarize_loocv(pairs: list) -> dict:
    if len(pairs) < 5:
        return {"n_muestras": len(pairs), "wrf_crudo": None, "wrf_calibrado": None}
    obs = np.array([p[0] for p in pairs], dtype=np.float64)
    raw = np.array([p[1] for p in pairs], dtype=np.float64)
    cal = np.array([p[2] for p in pairs], dtype=np.float64)

    def _m(pred):
        err = pred - obs
        rmse = float(np.sqrt(np.mean(err ** 2)))
        mae = float(np.mean(np.abs(err)))
        denom = float(np.sum((obs - np.mean(obs)) ** 2))
        r2 = float(1.0 - np.sum(err ** 2) / denom) if denom > 1e-6 else 0.0
        obs_sum = float(np.sum(obs))
        pbias = float(100.0 * np.sum(err) / obs_sum) if abs(obs_sum) > 1e-6 else 0.0
        return {
            "r2": round(max(-1.0, min(1.0, r2)), 3),
            "rmse": round(rmse, 2),
            "mae": round(mae, 2),
            "pbias_pct": round(pbias, 2),
        }

    return {
        "n_muestras": int(len(pairs)),
        "wrf_crudo": _m(raw),
        "wrf_calibrado": _m(cal),
    }


def summarize_loocv_15d(pairs: list, min_days: int = 10) -> dict:
    """
    Validación LOOCV sobre precipitación acumulada quincenal (15 días) por estación,
    escala operativa real que alimenta los mapas SPPIF, CDI-WRF y Deslizamientos
    (Ebert, 2008; Roberts & Lean, 2008).
    """
    by_st = {}
    for p in pairs:
        if len(p) < 4:
            continue
        obs_v, raw_v, cal_v, sid = p[0], p[1], p[2], p[3]
        acc = by_st.get(sid)
        if acc is None:
            by_st[sid] = [float(obs_v), float(raw_v), float(cal_v), 1]
        else:
            acc[0] += float(obs_v)
            acc[1] += float(raw_v)
            acc[2] += float(cal_v)
            acc[3] += 1
    agg_pairs = [(v[0], v[1], v[2]) for v in by_st.values() if v[3] >= min_days]
    if len(agg_pairs) < 5:
        agg_pairs = [(v[0], v[1], v[2]) for v in by_st.values() if v[3] >= 5]
    return summarize_loocv(agg_pairs)


# ── FUSIÓN MULTIPLICATIVA DE SESGO CHIRPS v3.0 (OMM-1090 / FUNK ET AL. 2015) ─
def _discover_chirps_daily_urls(years_list: list) -> tuple:
    """Descubre archivos diarios CHIRPS v3.0 (UCSB CHC, COGs y GeoTIFFs) con reintento y respaldo a v2.0."""
    available = {}
    used_v3 = False
    headers = {"User-Agent": "Mozilla/5.0 SIG-INAB/3.0"}

    def _get_retry(url: str, timeout: int = 18):
        for attempt in range(2):
            try:
                r = requests.get(url, headers=headers, timeout=timeout)
                if r.status_code == 429:
                    time.sleep(2.5 * (attempt + 1))
                    continue
                return r
            except Exception:
                if attempt == 0:
                    time.sleep(2.0)
                else:
                    raise
        return None

    def _scan(base_u: str, is_v3: bool):
        nonlocal used_v3
        try:
            r = _get_retry(base_u, timeout=18)
            if r is None or r.status_code != 200:
                return 0
            pat = (
                r'href="(chirps-v3\.0[^"]*?(\d{4})\.(\d{2})\.(\d{2})\.(?:tif|cog)(?:\.gz)?)"'
                if is_v3
                else r'href="(chirps-v2\.0\.(\d{4})\.(\d{2})\.(\d{2})\.tif(?:\.gz)?)"'
            )
            found = 0
            for m in re.finditer(pat, r.text, flags=re.IGNORECASE):
                fn, y_s, m_s, d_s = m.groups()
                d_iso = f"{y_s}-{m_s}-{d_s}"
                if d_iso not in available or (is_v3 and "CHIRPS-2.0" in available[d_iso]):
                    available[d_iso] = base_u + fn
                    found += 1
                    if is_v3:
                        used_v3 = True
            return found
        except Exception as exc:
            print(f"  Aviso escaneo CHIRPS ({base_u}): {type(exc).__name__}", flush=True)
            return 0

    v3_root = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily/"
    for y_q in years_list:
        for base_u in (
            f"{v3_root}prelim/sat/cogs/{y_q}/",
            f"{v3_root}prelim/sat/{y_q}/",
            f"{v3_root}prelim/sat/tifs/{y_q}/",
            f"{v3_root}final/sat/cogs/{y_q}/",
            f"{v3_root}final/sat/{y_q}/",
            f"{v3_root}final/sat/tifs/{y_q}/",
            f"{v3_root}final/rnl/cogs/{y_q}/",
            f"{v3_root}final/rnl/{y_q}/",
            f"{v3_root}final/rnl/tifs/{y_q}/",
        ):
            _scan(base_u, True)

    if not used_v3:
        try:
            r_idx = _get_retry(v3_root, timeout=12)
            if r_idx is not None and r_idx.status_code == 200:
                sub1 = [m.group(1) for m in re.finditer(r'href="([a-zA-Z0-9._-]+/)"', r_idx.text) if not m.group(1).startswith(".")]
                for s1 in sub1[:6]:
                    u1 = v3_root + s1
                    r2 = _get_retry(u1, timeout=10)
                    if r2 is None or r2.status_code != 200:
                        continue
                    for y_q in years_list:
                        _scan(f"{u1}{y_q}/", True)
                        _scan(f"{u1}cogs/{y_q}/", True)
                        _scan(f"{u1}tifs/{y_q}/", True)
        except Exception:
            pass

    # Respaldo automático CHIRPS v2.0 para cualquier fecha aún no disponible en v3.0
    for y_q in years_list:
        for base_u in (
            f"https://data.chc.ucsb.edu/products/CHIRPS-2.0/prelim/global_daily/tifs/p05/{y_q}/",
            f"https://data.chc.ucsb.edu/products/CHIRPS-2.0/global_daily/tifs/p05/{y_q}/",
        ):
            _scan(base_u, False)

    return available, ("CHIRPS v3.0" if used_v3 else "CHIRPS v2.0")


def _read_chirps_gt_day(url: str, date_iso: str, cache_dir: str, lats_1d: np.ndarray, lons_1d: np.ndarray):
    """Lee únicamente la ventana de Guatemala de un GeoTIFF/COG diario CHIRPS y lo remuestrea a 250 m."""
    if not HAS_RASTERIO:
        return None
    H, W = len(lats_1d), len(lons_1d)
    lon_min, lat_min, lon_max, lat_max = BBOX_GT
    pad_box = (lon_min - 0.25, lat_min - 0.25, lon_max + 0.25, lat_max + 0.25)

    def _extract_from_src(src):
        win = rio_win_from_bounds(*pad_box, transform=src.transform)
        arr = src.read(1, window=win, boundless=True, fill_value=-9999.0).astype(np.float32)
        wtr = src.window_transform(win)
        arr = np.where((arr < 0.0) | ~np.isfinite(arr), 0.0, arr)
        lon0, dlon = float(wtr.c), float(wtr.a)
        lat0, dlat = float(wtr.f), float(wtr.e)
        rows = (lats_1d - (lat0 + 0.5 * dlat)) / dlat
        cols = (lons_1d - (lon0 + 0.5 * dlon)) / dlon
        return map_coordinates(
            arr,
            [np.broadcast_to(rows[:, None], (H, W)), np.broadcast_to(cols[None, :], (H, W))],
            order=1,
            mode="nearest",
        ).astype(np.float32)

    try:
        if not url.endswith(".gz"):
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.cog"):
                with rasterio.open(url) as src:
                    return _extract_from_src(src)
        else:
            cdir = os.path.join(cache_dir, "chirps_daily")
            os.makedirs(cdir, exist_ok=True)
            tif_p = os.path.join(cdir, f"chirps_{date_iso}.tif")
            if not os.path.exists(tif_p):
                r = requests.get(url, timeout=35)
                if r.status_code != 200:
                    return None
                with open(tif_p, "wb") as fh:
                    fh.write(gzip.decompress(r.content))
            with rasterio.open(tif_p) as src:
                return _extract_from_src(src)
    except Exception:
        return None


def apply_chirps_v3_bias_merging(
    pp_15d: np.ndarray,
    pp_by_date: dict,
    anacafe_by_date: dict,
    dates_used: list,
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
    gt_mask: np.ndarray,
    cache_dir: str,
):
    """
    Fusión multiplicativa de sesgo WRF + ANACAFE + CHIRPS v3.0 (OMM-1090 / Funk et al., 2015):
      - Donde hay cobertura ANACAFE (w_anacafe -> 1), predominan los registros reales in situ.
      - Donde NO hay estaciones ANACAFE (Petén, Izabal, norte del país; w_anacafe -> 0), aplica
        el factor suave multiplicativo CHIRPS v3.0 / WRF acotado a [0.55, 1.85], corrigiendo
        la subestimación convectiva del modelo sin perder la estructura orográfica 250 m.
    """
    audit = {
        "habilitado": False,
        "version": "CHIRPS v3.0",
        "dias_emparejados": 0,
        "pbias_wrf_vs_chirps_antes_pct": None,
        "pbias_wrf_vs_chirps_despues_pct": None,
        "factor_medio_sin_estaciones": None,
    }
    if not dates_used or not HAS_RASTERIO:
        return pp_15d, audit

    years = sorted({int(d[:4]) for d in dates_used})
    avail_urls, ver_label = _discover_chirps_daily_urls(years)
    audit["version"] = ver_label
    matched_dates = [d for d in dates_used if d in avail_urls and d in pp_by_date]
    if len(matched_dates) < 3:
        print(f"  Aviso {ver_label}: solo {len(matched_dates)} días disponibles en ventana; se conserva WRF+ANACAFE.", flush=True)
        return pp_15d, audit

    def _fetch_one(d_iso):
        return d_iso, _read_chirps_gt_day(avail_urls[d_iso], d_iso, cache_dir, lats_1d, lons_1d)

    H, W = pp_15d.shape
    pp_ch_sum = np.zeros((H, W), dtype=np.float32)
    pp_wrf_ov = np.zeros((H, W), dtype=np.float32)
    ok_days = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for d_iso, ch_arr in ex.map(_fetch_one, matched_dates):
            if ch_arr is not None:
                pp_ch_sum += ch_arr
                pp_wrf_ov += pp_by_date[d_iso]
                ok_days += 1

    if ok_days < 3:
        return pp_15d, audit

    # Construir mapa espacial de cobertura ANACAFE (w_anacafe in [0, 1], sigma = 0.35 deg ~38 km)
    st_coords = {}
    for d_iso in dates_used:
        for st in anacafe_by_date.get(d_iso, []):
            if st.get("precip") is not None and st.get("id"):
                st_coords[st["id"]] = (st["lat"], st["lon"])
    ch, cw = 184, 184
    lon_min, lat_min, lon_max, lat_max = BBOX_GT
    clats = np.linspace(lat_max, lat_min, ch, dtype=np.float32)
    clons = np.linspace(lon_min, lon_max, cw, dtype=np.float32)
    inv_2s2 = 1.0 / (2.0 * 0.35 * 0.35)
    w_coarse = np.zeros((ch, cw), dtype=np.float32)
    for lat_s, lon_s in st_coords.values():
        w_i = np.exp(-((clats[:, None] - lat_s) ** 2 + (clons[None, :] - lon_s) ** 2) * inv_2s2)
        w_coarse = np.maximum(w_coarse, w_i)  # peso 1 cerca de estación, decae a 0 lejos

    rr = np.linspace(0, ch - 1, H, dtype=np.float32)
    cc = np.linspace(0, cw - 1, W, dtype=np.float32)
    w_anacafe = map_coordinates(
        w_coarse,
        [np.broadcast_to(rr[:, None], (H, W)), np.broadcast_to(cc[None, :], (H, W))],
        order=1,
        mode="nearest",
    ).astype(np.float32)
    w_anacafe = np.clip(w_anacafe, 0.0, 1.0)

    # Factor multiplicativo suave (escala ~15 km) preservando micro-relieve WRF 250 m
    ch_smooth = gaussian_filter(pp_ch_sum, sigma=24.0)
    wrf_smooth = gaussian_filter(pp_wrf_ov, sigma=24.0)
    f_chirps = np.clip((ch_smooth + 2.5) / (wrf_smooth + 2.5), 0.55, 1.85).astype(np.float32)

    blend_factor = w_anacafe + (1.0 - w_anacafe) * f_chirps
    pp_merged = np.maximum(pp_15d * blend_factor, 0.0).astype(np.float32)
    pp_ov_after = pp_wrf_ov * blend_factor

    ch_tot = float(np.sum(pp_ch_sum[gt_mask]))
    pb_before = round(100.0 * float(np.sum(pp_wrf_ov[gt_mask] - pp_ch_sum[gt_mask])) / max(ch_tot, 1.0), 2)
    pb_after = round(100.0 * float(np.sum(pp_ov_after[gt_mask] - pp_ch_sum[gt_mask])) / max(ch_tot, 1.0), 2)
    no_st_mask = gt_mask & (w_anacafe < 0.25)
    f_mean = round(float(np.mean(f_chirps[no_st_mask])) if np.any(no_st_mask) else float(np.mean(f_chirps[gt_mask])), 3)

    audit.update({
        "habilitado": True,
        "dias_emparejados": int(ok_days),
        "pbias_wrf_vs_chirps_antes_pct": pb_before,
        "pbias_wrf_vs_chirps_despues_pct": pb_after,
        "factor_medio_sin_estaciones": f_mean,
    })
    print(
        f"  ✓ Fusión multiplicativa {ver_label} ({ok_days} días): PBIAS nacional vs {ver_label} {pb_before:+.1f}% -> {pb_after:+.1f}% (factor zonas sin ANACAFE={f_mean}).",
        flush=True,
    )
    return pp_merged, audit


# ── DESCARGA PARALELA DE WRF INSIVUMEH DESDE OWNCLOUD (SOLO LECTURA) ─────────
def fetch_wrf_diagnostic_window(
    clima_base: str,
    clima_auth: tuple,
    cache_dir: str,
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
    dem_m: np.ndarray,
    dem_smooth_4km: np.ndarray,
    anacafe_by_date: dict,
    max_days: int = 15,
):
    """
    Descarga y procesa hasta 15 corridas diarias recientes de INSIVUMEH WRF
    (ecmwf_bmj_4km/YYYYMMDD_00Z/geotiffs/), reescala con DEM 20 m a 250 m
    y aplica calibración diaria con estaciones ANACAFE + LOOCV.
    """
    runs_raw = list_remote_dir(clima_base, "INSIVUMEH/WRF/ecmwf_bmj_4km", clima_auth)
    run_dirs = sorted(
        [it["name"] for it in runs_raw if it["is_dir"] and re.match(r"^\d{8}_00Z$", it["name"])]
    )
    if not run_dirs:
        raise RuntimeError("No se encontraron corridas YYYYMMDD_00Z en CLIMA/INSIVUMEH/WRF/ecmwf_bmj_4km/")

    selected_runs = run_dirs[-max_days:]
    print(f"  ✓ Corridas WRF diagnóstico seleccionadas ({len(selected_runs)}): {selected_runs[0]} .. {selected_runs[-1]}", flush=True)

    # Verificar si INSIVUMEH ya pobló ASMU / ASML
    asmu_items = list_remote_dir(clima_base, "INSIVUMEH/Porcentaje_Saturacion_del_Suelo/ASMU", clima_auth)
    asmu_tifs = [it["name"] for it in asmu_items if it["name"].lower().endswith(".tif")]
    asml_source = f"ASMU/ASML ({len(asmu_tifs)} tifs)" if asmu_tifs else "WRF soilw40_100cm & soilw100_200cm"

    daily_vars = [
        "ppd1.tif", "t_tmax1.tif", "t_tmed1.tif", "t_tmin1.tif",
        "rh1.tif", "s_frio1.tif", "soilw40_100cm_1.tif", "soilw100_200cm_1.tif",
        "p_incendios_exp1.tif", "veldmax1.tif",
    ]
    latest_run = selected_runs[-1]
    extra_latest = ["pp72h.tif", "soilw40_100cm_3d.tif", "soilw100_200cm_3d.tif"]

    # Construir lista de descargas paralelas (con caché local en cache_dir)
    tasks = []
    for rname in selected_runs:
        for fn in daily_vars:
            rem = f"INSIVUMEH/WRF/ecmwf_bmj_4km/{rname}/geotiffs/{fn}"
            loc = os.path.join(cache_dir, "wrf_diag", rname, fn)
            tasks.append((rem, loc))
    for fn in extra_latest:
        rem = f"INSIVUMEH/WRF/ecmwf_bmj_4km/{latest_run}/geotiffs/{fn}"
        loc = os.path.join(cache_dir, "wrf_diag", latest_run, fn)
        tasks.append((rem, loc))

    def _dl(pair):
        rem, loc = pair
        if os.path.exists(loc) and os.path.getsize(loc) > 512:
            return True
        return download_remote_file(clima_base, rem, loc, clima_auth, timeout=45)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_dl, tasks))
    print(f"  ✓ GeoTIFF WRF descargados/cacheados: {sum(1 for x in results if x)}/{len(tasks)}", flush=True)

    H, W = dem_m.shape
    lapse_delta = -0.0065 * (dem_m - dem_smooth_4km)  # °C por diferencia topográfica DEM 20m vs 4km
    oro_factor = np.clip(1.0 + 0.00022 * (dem_m - dem_smooth_4km), 0.78, 1.32).astype(np.float32)

    pp_sum = np.zeros((H, W), dtype=np.float32)
    pp_eff_days = np.zeros((H, W), dtype=np.float32)
    cdd_cur = np.zeros((H, W), dtype=np.float32)
    cdd_max = np.zeros((H, W), dtype=np.float32)
    tmax_sum = np.zeros((H, W), dtype=np.float32)
    tmax_abs = np.full((H, W), -99.0, dtype=np.float32)
    tmed_sum = np.zeros((H, W), dtype=np.float32)
    tmin_sum = np.zeros((H, W), dtype=np.float32)
    tmin_abs = np.full((H, W), 99.0, dtype=np.float32)
    sfrio_abs = np.full((H, W), 99.0, dtype=np.float32)
    rh_sum = np.zeros((H, W), dtype=np.float32)
    pinc_max = np.zeros((H, W), dtype=np.float32)
    pinc_sum = np.zeros((H, W), dtype=np.float32)
    veld_max = np.zeros((H, W), dtype=np.float32)
    veld_sum = np.zeros((H, W), dtype=np.float32)
    soil40_first = None
    soil40_last = None
    soil100_last = None

    cnt_pp = cnt_t = cnt_rh = cnt_pinc = cnt_veld = 0
    loocv_tmax, loocv_tmin, loocv_tmed, loocv_pp = [], [], [], []
    dates_used = []
    pp_by_date = {}

    for rname in selected_runs:
        ymd = rname[:8]
        dt_str = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        dates_used.append(dt_str)
        rdir = os.path.join(cache_dir, "wrf_diag", rname)
        st_day = anacafe_by_date.get(dt_str, [])

        pp = read_geotiff_to_master(os.path.join(rdir, "ppd1.tif"), lats_1d, lons_1d)
        if pp is not None:
            pp = np.maximum(pp * oro_factor, 0.0)
            pp, pairs_p = calibrate_daily_grid_with_stations(
                pp, st_day, "precip", lats_1d, lons_1d, max_abs_resid=85.0, sigma_deg=0.18, is_precip=True
            )
            loocv_pp.extend(pairs_p)
            pp_by_date[dt_str] = pp
            pp_sum += pp
            pp_eff_days += (pp >= 5.0).astype(np.float32)
            dry_day = pp < 1.0
            cdd_cur = np.where(dry_day, cdd_cur + 1.0, 0.0)
            cdd_max = np.maximum(cdd_max, cdd_cur)
            cnt_pp += 1

        tmax = read_geotiff_to_master(os.path.join(rdir, "t_tmax1.tif"), lats_1d, lons_1d)
        tmed = read_geotiff_to_master(os.path.join(rdir, "t_tmed1.tif"), lats_1d, lons_1d)
        tmin = read_geotiff_to_master(os.path.join(rdir, "t_tmin1.tif"), lats_1d, lons_1d)
        if tmax is not None and tmed is not None and tmin is not None:
            tmax = tmax + lapse_delta
            tmed = tmed + lapse_delta
            tmin = tmin + lapse_delta
            tmax, p_tx = calibrate_daily_grid_with_stations(tmax, st_day, "tmax", lats_1d, lons_1d)
            tmed, p_tm = calibrate_daily_grid_with_stations(tmed, st_day, "tmed", lats_1d, lons_1d)
            tmin, p_tn = calibrate_daily_grid_with_stations(tmin, st_day, "tmin", lats_1d, lons_1d)
            loocv_tmax.extend(p_tx)
            loocv_tmed.extend(p_tm)
            loocv_tmin.extend(p_tn)
            tmax_sum += tmax
            tmax_abs = np.maximum(tmax_abs, tmax)
            tmed_sum += tmed
            tmin_sum += tmin
            tmin_abs = np.minimum(tmin_abs, tmin)
            cnt_t += 1

        sfrio = read_geotiff_to_master(os.path.join(rdir, "s_frio1.tif"), lats_1d, lons_1d)
        if sfrio is not None:
            sfrio_abs = np.minimum(sfrio_abs, sfrio + lapse_delta)

        rh = read_geotiff_to_master(os.path.join(rdir, "rh1.tif"), lats_1d, lons_1d)
        if rh is not None:
            rh_sum += np.clip(rh, 5.0, 100.0)
            cnt_rh += 1

        pinc = read_geotiff_to_master(os.path.join(rdir, "p_incendios_exp1.tif"), lats_1d, lons_1d)
        if pinc is not None:
            pinc_max = np.maximum(pinc_max, pinc)
            pinc_sum += pinc
            cnt_pinc += 1

        veld = read_geotiff_to_master(os.path.join(rdir, "veldmax1.tif"), lats_1d, lons_1d)
        if veld is not None:
            veld_max = np.maximum(veld_max, veld)
            veld_sum += np.maximum(veld, 0.0)
            cnt_veld += 1

        s40 = read_geotiff_to_master(os.path.join(rdir, "soilw40_100cm_1.tif"), lats_1d, lons_1d)
        if s40 is not None:
            if soil40_first is None:
                soil40_first = s40
            soil40_last = s40
        s100 = read_geotiff_to_master(os.path.join(rdir, "soilw100_200cm_1.tif"), lats_1d, lons_1d)
        if s100 is not None:
            soil100_last = s100

    # Extra última corrida (72 h)
    ldir = os.path.join(cache_dir, "wrf_diag", latest_run)
    pp72h = read_geotiff_to_master(os.path.join(ldir, "pp72h.tif"), lats_1d, lons_1d)
    if pp72h is None:
        pp72h = pp_sum * (3.0 / max(cnt_pp, 1))
    else:
        pp72h = np.maximum(pp72h * oro_factor, 0.0)
    soil40_3d = read_geotiff_to_master(os.path.join(ldir, "soilw40_100cm_3d.tif"), lats_1d, lons_1d)
    if soil40_3d is None:
        soil40_3d = soil40_last if soil40_last is not None else np.full((H, W), 0.30, dtype=np.float32)
    soil100_3d = read_geotiff_to_master(os.path.join(ldir, "soilw100_200cm_3d.tif"), lats_1d, lons_1d)
    if soil100_3d is None:
        soil100_3d = soil100_last if soil100_last is not None else soil40_3d

    if soil40_last is None:
        soil40_last = soil40_3d
    if soil40_first is None:
        soil40_first = soil40_last
    if soil100_last is None:
        soil100_last = soil100_3d

    tmax_mean = tmax_sum / max(cnt_t, 1)
    tmed_mean = tmed_sum / max(cnt_t, 1)
    tmin_mean = tmin_sum / max(cnt_t, 1)
    rh_mean = rh_sum / max(cnt_rh, 1)
    pinc_mean = pinc_sum / max(cnt_pinc, 1)
    veld_mean = veld_sum / max(cnt_veld, 1) if cnt_veld > 0 else veld_max
    if np.all(sfrio_abs > 90.0):
        sfrio_abs = tmin_abs.copy()

    return {
        "dates_used": dates_used,
        "latest_run": latest_run,
        "n_days": max(cnt_pp, cnt_t),
        "soil_source": asml_source,
        "pp_15d": pp_sum,
        "pp_by_date": pp_by_date,
        "pp_eff_days": pp_eff_days,
        "cdd_15d": cdd_max,
        "pp72h": pp72h,
        "tmax_mean": tmax_mean,
        "tmax_abs": tmax_abs,
        "tmed_mean": tmed_mean,
        "tmin_mean": tmin_mean,
        "tmin_abs": tmin_abs,
        "sfrio_abs": sfrio_abs,
        "rh_mean": rh_mean,
        "pinc_max": pinc_max,
        "pinc_mean": pinc_mean,
        "veld_max": veld_max,
        "veld_mean": veld_mean,
        "soil40_last": soil40_last,
        "soil40_delta": soil40_last - soil40_first,
        "soil100_last": soil100_last,
        "soil40_3d": soil40_3d,
        "soil100_3d": soil100_3d,
        "loocv": {
            "tmax_c": summarize_loocv(loocv_tmax),
            "tmed_c": summarize_loocv(loocv_tmed),
            "tmin_c": summarize_loocv(loocv_tmin),
            "precip_mm": summarize_loocv(loocv_pp),
            "precip_15d_mm": summarize_loocv_15d(loocv_pp, min_days=10),
        },
    }


def fetch_wrf_forecast_15d(
    clima_base: str,
    clima_auth: tuple,
    cache_dir: str,
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
    dem_m: np.ndarray,
    dem_smooth_4km: np.ndarray,
    diag_soil40: np.ndarray,
    diag_soil100: np.ndarray,
):
    """
    Descarga el pronóstico oficial INSIVUMEH a 15 días desde:
      - WRF/regional/translated/ (ppd1..15, p_incendios_exp1..15, rh1..15, s_frio1..15, veldmax1..15)
      - WRF/gfsd1/translated/    (tmax1..15, tmed1..15, tmin1..15, ppd1..15)
    y reescala a 250 m con DEM 20 m.
    """
    tasks = []
    for d in range(1, 16):
        for fn in [f"ppd{d}.tif", f"p_incendios_exp{d}.tif", f"rh{d}.tif", f"s_frio{d}.tif", f"veldmax{d}.tif"]:
            tasks.append((f"INSIVUMEH/WRF/regional/translated/{fn}", os.path.join(cache_dir, "wrf_fcst_reg", fn)))
        for fn in [f"tmax{d}.tif", f"tmin{d}.tif"]:
            tasks.append((f"INSIVUMEH/WRF/gfsd1/translated/{fn}", os.path.join(cache_dir, "wrf_fcst_gfs", fn)))

    def _dl(pair):
        rem, loc = pair
        if os.path.exists(loc) and os.path.getsize(loc) > 512:
            return True
        return download_remote_file(clima_base, rem, loc, clima_auth, timeout=45)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_dl, tasks))
    print(f"  ✓ GeoTIFF WRF pronóstico 15d descargados/cacheados: {sum(1 for x in results if x)}/{len(tasks)}", flush=True)

    H, W = dem_m.shape
    lapse_delta = -0.0065 * (dem_m - dem_smooth_4km)
    oro_factor = np.clip(1.0 + 0.00022 * (dem_m - dem_smooth_4km), 0.78, 1.32).astype(np.float32)

    pp_sum = np.zeros((H, W), dtype=np.float32)
    pp72h = np.zeros((H, W), dtype=np.float32)
    pp_eff_days = np.zeros((H, W), dtype=np.float32)
    cdd_cur = np.zeros((H, W), dtype=np.float32)
    cdd_max = np.zeros((H, W), dtype=np.float32)
    tmax_sum = np.zeros((H, W), dtype=np.float32)
    tmax_abs = np.full((H, W), -99.0, dtype=np.float32)
    tmed_sum = np.zeros((H, W), dtype=np.float32)
    tmin_sum = np.zeros((H, W), dtype=np.float32)
    tmin_abs = np.full((H, W), 99.0, dtype=np.float32)
    sfrio_abs = np.full((H, W), 99.0, dtype=np.float32)
    rh_sum = np.zeros((H, W), dtype=np.float32)
    pinc_max = np.zeros((H, W), dtype=np.float32)
    pinc_sum = np.zeros((H, W), dtype=np.float32)
    veld_max = np.zeros((H, W), dtype=np.float32)
    veld_sum = np.zeros((H, W), dtype=np.float32)

    cnt_pp = cnt_t = cnt_rh = cnt_pinc = cnt_veld = 0
    for d in range(1, 16):
        pp = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_reg", f"ppd{d}.tif"), lats_1d, lons_1d)
        if pp is not None:
            pp = np.maximum(pp * oro_factor, 0.0)
            pp_sum += pp
            if d <= 3:
                pp72h += pp
            pp_eff_days += (pp >= 5.0).astype(np.float32)
            dry = pp < 1.0
            cdd_cur = np.where(dry, cdd_cur + 1.0, 0.0)
            cdd_max = np.maximum(cdd_max, cdd_cur)
            cnt_pp += 1

        tmax = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_gfs", f"tmax{d}.tif"), lats_1d, lons_1d)
        tmin = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_gfs", f"tmin{d}.tif"), lats_1d, lons_1d)
        if tmax is not None and tmin is not None:
            tmax = tmax + lapse_delta
            tmin = tmin + lapse_delta
            tmed = 0.5 * (tmax + tmin)
            tmax_sum += tmax
            tmax_abs = np.maximum(tmax_abs, tmax)
            tmed_sum += tmed
            tmin_sum += tmin
            tmin_abs = np.minimum(tmin_abs, tmin)
            cnt_t += 1

        sfrio = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_reg", f"s_frio{d}.tif"), lats_1d, lons_1d)
        if sfrio is not None:
            sfrio_abs = np.minimum(sfrio_abs, sfrio + lapse_delta)
        rh = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_reg", f"rh{d}.tif"), lats_1d, lons_1d)
        if rh is not None:
            rh_sum += np.clip(rh, 5.0, 100.0)
            cnt_rh += 1
        pinc = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_reg", f"p_incendios_exp{d}.tif"), lats_1d, lons_1d)
        if pinc is not None:
            pinc_max = np.maximum(pinc_max, pinc)
            pinc_sum += pinc
            cnt_pinc += 1
        veld = read_geotiff_to_master(os.path.join(cache_dir, "wrf_fcst_reg", f"veldmax{d}.tif"), lats_1d, lons_1d)
        if veld is not None:
            veld_max = np.maximum(veld_max, veld)
            veld_sum += np.maximum(veld, 0.0)
            cnt_veld += 1

    # Estimar evolución proyectada de humedad del suelo en 15 días (balance hídrico simple sobre estado inicial WRF)
    tmax_mean = tmax_sum / max(cnt_t, 1)
    tmed_mean = tmed_sum / max(cnt_t, 1)
    tmin_mean = tmin_sum / max(cnt_t, 1)
    rh_mean = rh_sum / max(cnt_rh, 1)
    pinc_mean = pinc_sum / max(cnt_pinc, 1)
    veld_mean = veld_sum / max(cnt_veld, 1) if cnt_veld > 0 else veld_max
    if np.all(sfrio_abs > 90.0):
        sfrio_abs = tmin_abs.copy()

    # Balance de reserva del perfil 40-100cm (~600 mm columna, capacidad ~270 mm)
    delta_soil = np.clip((pp_sum - 15.0 * 3.8) / 600.0, -0.12, 0.14).astype(np.float32)
    soil40_proj = np.clip(diag_soil40 + delta_soil, 0.06, 0.60).astype(np.float32)
    soil100_proj = np.clip(diag_soil100 + 0.5 * delta_soil, 0.08, 0.65).astype(np.float32)

    return {
        "n_days": max(cnt_pp, cnt_t),
        "pp_15d": pp_sum,
        "pp_eff_days": pp_eff_days,
        "cdd_15d": cdd_max,
        "pp72h": pp72h,
        "tmax_mean": tmax_mean,
        "tmax_abs": tmax_abs,
        "tmed_mean": tmed_mean,
        "tmin_mean": tmin_mean,
        "tmin_abs": tmin_abs,
        "sfrio_abs": sfrio_abs,
        "rh_mean": rh_mean,
        "pinc_max": pinc_max,
        "pinc_mean": pinc_mean,
        "veld_max": veld_max,
        "veld_mean": veld_mean,
        "soil40_last": soil40_proj,
        "soil40_delta": soil40_proj - diag_soil40,
        "soil100_last": soil100_proj,
        "soil40_3d": soil40_proj,
        "soil100_3d": soil100_proj,
    }


# ── CÁLCULO DE LAS 5 AMENAZAS OFICIALES + PERFIL DE HUMEDAD DE SUELO ─────────
def compute_five_threats(
    wx: dict,
    ndvi_250m: np.ndarray,
    spei3_250m: np.ndarray,
    slope_deg: np.ndarray,
    eco_id_u8: np.ndarray,
    gt_mask: np.ndarray,
    lats_1d: np.ndarray,
    doy: int,
    dem_m: np.ndarray = None,
):
    """
    Calcula las 5 capas de susceptibilidad (0-100 y clases 1..5), el ISC (CONAFOR),
    la amenaza dominante y el perfil de humedad de suelo para plantaciones.
    """
    H, W = gt_mask.shape
    pp15 = wx["pp_15d"]
    pp72 = wx["pp72h"]
    cdd = wx["cdd_15d"]
    tmax = wx["tmax_mean"]
    tmed = wx["tmed_mean"]
    tmin_mean = wx.get("tmin_mean", np.minimum(wx["tmin_abs"] + 4.0, tmed - 1.5))
    tmin_abs = wx["tmin_abs"]
    sfrio_abs = wx["sfrio_abs"]
    rh = wx["rh_mean"]
    pinc_exp = wx["pinc_max"]
    veld = wx["veld_max"]
    veld_mean = wx.get("veld_mean", veld)
    s40 = wx["soil40_last"]
    s100 = wx["soil100_last"]
    s40_3d = wx["soil40_3d"]
    s100_3d = wx["soil100_3d"]

    et0_d = compute_et0_fao56_wrf(tmax, tmin_mean, rh, veld_mean, dem_m, doy, lats_1d)
    et0_15d = et0_d * float(max(wx.get("n_days", 15), 1))

    # Factor de combustible por ecosistema (mayor en bosque seco / tierras bajas / pinar; menor en bosque nuboso)
    eco_fuel = np.full((H, W), 0.55, dtype=np.float32)
    eco_fuel[eco_id_u8 == 1] = 0.72  # Bosques Tierras Bajas del Norte
    eco_fuel[eco_id_u8 == 2] = 0.90  # Ecosistema Bosque Seco
    eco_fuel[eco_id_u8 == 3] = 0.62  # Ecosistema por definir (incluye coníferas/mixto)
    eco_fuel[eco_id_u8 == 4] = 0.35  # Ecosistema Bosque Nuboso

    # 1. INCENDIOS FORESTALES (CONAFOR MÉXICO SPPIF ADAPTADO + INSIVUMEH WRF)
    # 1a. Índice de Sequedad del Combustible (ISC, 0-100):
    #     Combustible muerto (meteorología: Tmax, sequedad 100-RH, días secos CDD, déficit lluvia 15d)
    #     + Combustible vivo (estrés de verdor satelital NDVI Sentinel-3 reesampleado a 250 m)
    dead_fuel = (
        0.30 * norm_linear(tmax, 22.0, 38.0)
        + 0.30 * norm_linear(100.0 - rh, 12.0, 62.0)
        + 0.25 * norm_linear(cdd, 2.0, 14.0)
        + 0.15 * (1.0 - norm_linear(pp15, 0.0, 60.0))
    )
    # Combustible vivo: NDVI bajo respecto a dosel vigoroso (0.78), atenuado en agua/urbano (<0.18)
    live_fuel = np.where(ndvi_250m >= 0.18, norm_linear(0.78 - ndvi_250m, 0.0, 0.50), 0.20).astype(np.float32)
    isc_score = 100.0 * clamp01(0.68 * dead_fuel + 0.32 * live_fuel)

    # 1b. Peligro de Incendio Forestal integrado (ISC + p_incendios_exp INSIVUMEH + viento + combustible)
    pinc_norm = norm_linear(pinc_exp, 15.0, 145.0)
    wind_norm = norm_linear(veld, 10.0, 48.0)
    fire_score = 100.0 * clamp01(
        0.42 * (isc_score / 100.0)
        + 0.33 * pinc_norm
        + 0.15 * wind_norm
        + 0.10 * eco_fuel
    )

    # 2. SEQUÍA FORESTAL (CDI-WRF: lluvia 15d + humedad profunda + calor/ET0 + NDVI 250m + memoria SPEI-3)
    rain_def = 1.0 - norm_linear(pp15, 0.0, 75.0)
    soil_def = 1.0 - norm_linear(0.65 * s40 + 0.35 * s100, 0.14, 0.42)
    heat_et = 0.55 * norm_linear(tmax, 24.0, 39.0) + 0.45 * norm_linear(et0_15d - pp15, -10.0, 75.0)
    veg_stress = np.where(ndvi_250m >= 0.18, norm_linear(0.76 - ndvi_250m, 0.0, 0.46), 0.25).astype(np.float32)
    spei_stress = norm_linear(-spei3_250m, -0.5, 2.2)  # SPEI negativo = sequía acumulada 3 meses
    drought_score = 100.0 * clamp01(
        0.24 * rain_def
        + 0.26 * soil_def
        + 0.20 * heat_et
        + 0.15 * veg_stress
        + 0.15 * spei_stress
    )

    # 3. DESLIZAMIENTOS EN ZONAS FORESTALES (Pendiente DEM 20m + pp72h + pp15d + saturación suelo + 1-NDVI)
    slope_f = norm_linear(slope_deg, 5.0, 32.0)
    sat_f = norm_linear(0.65 * s40_3d + 0.35 * s100_3d, 0.22, 0.48)
    rain_trig = 0.60 * norm_linear(pp72, 10.0, 120.0) + 0.40 * norm_linear(pp15, 25.0, 260.0)
    bare_f = norm_linear(0.75 - ndvi_250m, 0.0, 0.55)
    # Sin pendiente o sin lluvia/saturación el peligro de deslizamiento disminuye físicamente
    slide_raw = 0.36 * slope_f + 0.30 * rain_trig + 0.22 * sat_f + 0.12 * bare_f
    slide_score = 100.0 * clamp01(slide_raw * np.clip(0.35 + 0.85 * slope_f, 0.20, 1.0))

    # 4. HELADAS FORESTALES (Tmin absoluto calibrado 250 m + sensación fría s_frio)
    t_eff_cold = 0.75 * tmin_abs + 0.25 * np.minimum(sfrio_abs, tmin_abs)
    frost_score = np.zeros((H, W), dtype=np.float32)
    # Mapeo continuo exacto a umbrales forestales: >10°C (0-20), 6-10 (20-40), 3-6 (40-60), 0.5-3 (60-80), <=0.5 (80-100)
    frost_score = np.where(t_eff_cold > 10.0, np.clip(20.0 * (18.0 - t_eff_cold) / 8.0, 0.0, 19.9), frost_score)
    frost_score = np.where((t_eff_cold <= 10.0) & (t_eff_cold > 6.0), 20.0 + 20.0 * (10.0 - t_eff_cold) / 4.0, frost_score)
    frost_score = np.where((t_eff_cold <= 6.0) & (t_eff_cold > 3.0), 40.0 + 20.0 * (6.0 - t_eff_cold) / 3.0, frost_score)
    frost_score = np.where((t_eff_cold <= 3.0) & (t_eff_cold > 0.5), 60.0 + 20.0 * (3.0 - t_eff_cold) / 2.5, frost_score)
    frost_score = np.where(t_eff_cold <= 0.5, np.clip(80.0 + 20.0 * (0.5 - t_eff_cold) / 4.5, 80.0, 100.0), frost_score)
    frost_score = frost_score.astype(np.float32)

    # 5. ÍNDICE INTEGRADO MULTI-AMENAZA FORESTAL (IAF) + AMENAZA DOMINANTE
    stack4 = np.stack([drought_score, fire_score, slide_score, frost_score], axis=0)
    sorted4 = np.sort(stack4, axis=0)
    iaf_score = np.clip(0.55 * sorted4[3] + 0.45 * (0.5 * (sorted4[3] + sorted4[2])), 0.0, 100.0).astype(np.float32)
    dom_threat = (np.argmax(stack4, axis=0) + 1).astype(np.uint8)  # 1=Sequía, 2=Incendios, 3=Deslizamientos, 4=Heladas
    dom_threat[~gt_mask] = 0

    # 6. PERFIL DE HUMEDAD DEL SUELO (Boletín Plantaciones Pieza 1: profundidad vs superficie)
    soil_profile = np.zeros((H, W), dtype=np.uint8)
    valid = gt_mask & np.isfinite(s40)
    # 1=Déficit profundo, 2=Solo superficie húmeda, 3=Reserva radicular adecuada, 4=Suelo saturado
    soil_profile[valid & (s40 < 0.28) & (pp72 < 8.0)] = 1
    soil_profile[valid & (s40 < 0.28) & (pp72 >= 8.0)] = 2
    soil_profile[valid & (s40 >= 0.28) & (s40 < 0.42)] = 3
    soil_profile[valid & (s40 >= 0.42)] = 4

    # Enmascarar fuera de Guatemala
    for arr in (isc_score, fire_score, drought_score, slide_score, frost_score, iaf_score):
        arr[~gt_mask] = np.nan

    return {
        "scores": {
            "integrado": iaf_score,
            "incendios": fire_score,
            "sequia": drought_score,
            "deslizamientos": slide_score,
            "heladas": frost_score,
            "isc": isc_score,
        },
        "classes": {
            "integrado": score_to_class5(iaf_score, gt_mask),
            "incendios": score_to_class5(fire_score, gt_mask),
            "sequia": score_to_class5(drought_score, gt_mask),
            "deslizamientos": score_to_class5(slide_score, gt_mask),
            "heladas": score_to_class5(frost_score, gt_mask),
            "isc": score_to_class5(isc_score, gt_mask),
            "perfil_humedad": soil_profile,
        },
        "dominant": dom_threat,
        "et0_15d": et0_15d,
    }


# ── DESCARGA SEGURA (CERO PII) DE INCENTIVOS Y OBLIGACIONES DE REPOBLACIÓN ───
def fetch_patrimony_centroids():
    """
    Descarga únicamente campos no sensibles (whitelist estricta, CERO PII) y centroides WGS84
    de proyectos activos de PINPEP, PROBOSQUE, PINFOR y Obligaciones de Repoblación Forestal.
    """
    def _fetch_paginated(service_url: str, where: str, out_fields: str, page_size: int = 1000):
        # 1. Leer maxRecordCount real y conteo total para paginación exacta sin omisiones
        try:
            rm = requests.get(f"{service_url}?f=json", timeout=20).json()
            srv_max = int(rm.get("maxRecordCount") or 1000)
            page_size = max(200, min(page_size, srv_max))
        except Exception:
            page_size = 1000

        rc = requests.get(
            f"{service_url}/query",
            params={"where": where, "returnCountOnly": "true", "f": "json"},
            timeout=30,
        )
        rc.raise_for_status()
        total = int(rc.json().get("count") or 0)
        if total == 0:
            return []

        offsets = list(range(0, total, page_size))

        def _page(off):
            for att in range(3):
                try:
                    r = requests.get(
                        f"{service_url}/query",
                        params={
                            "where": where,
                            "outFields": out_fields,
                            "returnGeometry": "false",
                            "returnCentroid": "true",
                            "outSR": "4326",
                            "resultOffset": str(off),
                            "resultRecordCount": str(page_size),
                            "f": "json",
                        },
                        timeout=45,
                    )
                    if r.status_code == 200:
                        return r.json().get("features") or []
                except Exception:
                    time.sleep(0.8 * (att + 1))
            return []

        feats = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for batch in ex.map(_page, offsets):
                feats.extend(batch)
        return feats

    print("  Descargando centroides de Incentivos Forestales activos (sin PII)...", flush=True)
    inc_feats = _fetch_paginated(
        f"{BASE_INAB}/Incentivos_Forestales_INAB_Vista/FeatureServer/0",
        "estado_proyecto IN ('APROBADO','APROBADO PARCIAL')",
        "programa,modalidad,codigo_municipio,areaactual",
    )
    print(f"  ✓ Incentivos activos cargados: {len(inc_feats)} registros.", flush=True)

    print("  Descargando centroides de Obligaciones de Repoblación vigentes (sin PII)...", flush=True)
    rep_feats = _fetch_paginated(
        f"{BASE_INAB}/Obligaciones_de_Repoblaci%C3%B3n_Forestal/FeatureServer/1",
        "estado IN ('VIGENTE','COBRO')",
        "tipo_obligacion,codigo_muni,area_obligacion",
    )
    print(f"  ✓ Obligaciones de Repoblación cargadas: {len(rep_feats)} registros.", flush=True)

    records = []
    for f in inc_feats:
        c = f.get("centroid") or {}
        a = f.get("attributes") or {}
        lon, lat = c.get("x"), c.get("y")
        ha = float(a.get("areaactual") or 0.0)
        if lon is None or lat is None or ha <= 0:
            continue
        prog = str(a.get("programa") or "INCENTIVO").strip().upper()
        mod = str(a.get("modalidad") or "Sin especificar").strip()
        mcod = int(a.get("codigo_municipio") or 0)
        records.append((float(lat), float(lon), ha, prog, mod, mcod))

    for f in rep_feats:
        c = f.get("centroid") or {}
        a = f.get("attributes") or {}
        lon, lat = c.get("x"), c.get("y")
        ha = float(a.get("area_obligacion") or 0.0)
        if lon is None or lat is None or ha <= 0:
            continue
        mod = str(a.get("tipo_obligacion") or "Obligación de Repoblación").strip()
        try:
            mcod = int(str(a.get("codigo_muni") or "0").strip())
        except ValueError:
            mcod = 0
        records.append((float(lat), float(lon), ha, "REPOBLACION", mod, mcod))

    return records


# ── ESTADÍSTICAS ZONALES EXACTAS (GTM HA) POR TERRITORIO, PROGRAMAS Y ECOSISTEMAS ─
def compute_all_statistics(
    mode_res: dict,
    wx: dict,
    muni_code_u16: np.ndarray,
    eco_id_u8: np.ndarray,
    muni_catalog: dict,
    eco_catalog: dict,
    patrimony_records: list,
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
):
    H, W = muni_code_u16.shape
    lon_min, lat_min, lon_max, lat_max = BBOX_GT
    threats = ["integrado", "incendios", "sequia", "deslizamientos", "heladas"]

    # Área exacta por fila en hectáreas (WGS84 elipsoidal aproximada, normalizada a ha_oficial municipal)
    dlat_rad = math.radians(abs(float(lats_1d[1] - lats_1d[0])))
    dlon_rad = math.radians(abs(float(lons_1d[1] - lons_1d[0])))
    R_earth = 6371008.8
    row_ha = (R_earth * dlat_rad) * (R_earth * dlon_rad * np.cos(np.deg2rad(lats_1d))) / 10000.0
    pixel_ha = np.broadcast_to(row_ha[:, None], (H, W)).astype(np.float32)

    # 1. Estadísticas por los 340 Municipios
    municipios_out = []
    dept_acc = {}
    reg_acc = {}
    subreg_acc = {}
    redd_acc = {}

    def _init_bucket(meta: dict):
        b = dict(meta)
        b["ha_total"] = 0.0
        b["amenazas"] = {t: {"ha_c1": 0.0, "ha_c2": 0.0, "ha_c3": 0.0, "ha_c4": 0.0, "ha_c5": 0.0, "score_sum": 0.0, "ha_w": 0.0} for t in threats}
        b["perfil_suelo"] = {"c1": 0.0, "c2": 0.0, "c3": 0.0, "c4": 0.0}
        b["clima"] = {"pp_sum_w": 0.0, "tmax_sum_w": 0.0, "tmin_min": 99.0, "soil40_sum_w": 0.0, "soil100_sum_w": 0.0, "cdd_sum_w": 0.0, "pp_eff_sum_w": 0.0, "isc_sum_w": 0.0}
        b["patrimonio"] = {
            p: {"proyectos": 0, "ha_total": 0.0, **{t: {"ha_alto": 0.0, "proy_alto": 0, "ha_mod": 0.0, "proy_mod": 0} for t in threats}}
            for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION")
        }
        return b

    # Índice rápido de píxeles por código municipal usando bincount vectorizado (100x más rápido que bucles)
    flat_muni = muni_code_u16.ravel()
    valid_px = flat_muni > 0
    muni_ids = flat_muni[valid_px]
    px_ha_v = pixel_ha.ravel()[valid_px].astype(np.float64)
    max_mcod = int(muni_ids.max()) + 1

    raw_ha_by_muni = np.bincount(muni_ids, weights=px_ha_v, minlength=max_mcod)

    # Pre-calcular bincounts para todas las amenazas y variables climáticas
    muni_cls_ha = {}
    muni_score_mean = {}
    for t in threats:
        cls_v = mode_res["classes"][t].ravel()[valid_px]
        scr_v = np.nan_to_num(mode_res["scores"][t].ravel()[valid_px], nan=0.0).astype(np.float64)
        muni_cls_ha[t] = [
            np.bincount(muni_ids, weights=px_ha_v * (cls_v == c), minlength=max_mcod)
            for c in range(1, 6)
        ]
        muni_score_mean[t] = np.bincount(muni_ids, weights=px_ha_v * scr_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)

    soil_p_v = mode_res["classes"]["perfil_humedad"].ravel()[valid_px]
    muni_soilp_ha = [
        np.bincount(muni_ids, weights=px_ha_v * (soil_p_v == c), minlength=max_mcod)
        for c in range(1, 5)
    ]

    pp_v = np.nan_to_num(wx["pp_15d"].ravel()[valid_px], nan=0.0).astype(np.float64)
    tx_v = np.nan_to_num(wx["tmax_mean"].ravel()[valid_px], nan=0.0).astype(np.float64)
    tn_v = np.nan_to_num(wx["tmin_abs"].ravel()[valid_px], nan=20.0).astype(np.float64)
    s40_v = np.nan_to_num(wx["soil40_last"].ravel()[valid_px], nan=0.3).astype(np.float64)
    s100_v = np.nan_to_num(wx["soil100_last"].ravel()[valid_px], nan=0.3).astype(np.float64)
    cdd_v = np.nan_to_num(wx["cdd_15d"].ravel()[valid_px], nan=0.0).astype(np.float64)
    eff_v = np.nan_to_num(wx["pp_eff_days"].ravel()[valid_px], nan=0.0).astype(np.float64)
    isc_v = np.nan_to_num(mode_res["scores"]["isc"].ravel()[valid_px], nan=0.0).astype(np.float64)

    muni_pp = np.bincount(muni_ids, weights=px_ha_v * pp_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_tx = np.bincount(muni_ids, weights=px_ha_v * tx_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_s40 = np.bincount(muni_ids, weights=px_ha_v * s40_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_s100 = np.bincount(muni_ids, weights=px_ha_v * s100_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_cdd = np.bincount(muni_ids, weights=px_ha_v * cdd_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_eff = np.bincount(muni_ids, weights=px_ha_v * eff_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)
    muni_isc = np.bincount(muni_ids, weights=px_ha_v * isc_v, minlength=max_mcod) / np.maximum(raw_ha_by_muni, 1e-6)

    # Tmin mínimo absoluto por municipio
    muni_tn_min = np.full(max_mcod, 99.0, dtype=np.float64)
    np.minimum.at(muni_tn_min, muni_ids, tn_v)

    # 2. Cruzar proyectos de Incentivos (PINPEP, PROBOSQUE, PINFOR) y Repoblación sobre la malla 250m
    pat_by_muni = {}
    pat_global = {
        p: {
            "programa": p,
            "proyectos": 0,
            "ha_total": 0.0,
            "modalidades": {},
            **{t: {"ha_c1": 0.0, "ha_c2": 0.0, "ha_c3": 0.0, "ha_c4": 0.0, "ha_c5": 0.0, "proy_c45": 0, "ha_c45": 0.0, "proy_c3": 0, "ha_c3": 0.0} for t in threats},
        }
        for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION")
    }

    # Mapa auxiliar de respaldo codigo municipal -> primer zone_id (solo si un centroide cae 1 px fuera de la costa/frontera)
    cod_to_default_zid = {}
    for zid_s, zm in muni_catalog.items():
        c_int = int(zm.get("codigo") or zid_s)
        cod_to_default_zid.setdefault(c_int, int(zid_s))

    for lat, lon, ha, prog, mod, mcod_attr in patrimony_records:
        if prog not in pat_global:
            continue
        r = int(round((lat_max - lat) / (lat_max - lat_min) * (H - 1)))
        c = int(round((lon - lon_min) / (lon_max - lon_min) * (W - 1)))
        if not (0 <= r < H and 0 <= c < W):
            continue
        mcod = int(muni_code_u16[r, c])
        if mcod <= 0 and mcod_attr:
            mcod = cod_to_default_zid.get(int(mcod_attr), 0)
        if mcod <= 0 or str(mcod) not in muni_catalog:
            continue

        pg = pat_global[prog]
        pg["proyectos"] += 1
        pg["ha_total"] += ha
        pg["modalidades"][mod] = pg["modalidades"].get(mod, 0.0) + ha

        pm = pat_by_muni.setdefault(mcod, {
            p: {"proyectos": 0, "ha_total": 0.0, **{t: {"ha_alto": 0.0, "proy_alto": 0, "ha_mod": 0.0, "proy_mod": 0} for t in threats}}
            for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION")
        })[prog]
        pm["proyectos"] += 1
        pm["ha_total"] += ha

        for t in threats:
            cl = int(mode_res["classes"][t][r, c])
            if cl < 1:
                cl = 1
            pg[t][f"ha_c{cl}"] += ha
            if cl >= 4:
                pg[t]["proy_c45"] += 1
                pg[t]["ha_c45"] += ha
                pm[t]["ha_alto"] += ha
                pm[t]["proy_alto"] += 1
            elif cl == 3:
                pg[t]["proy_c3"] += 1
                pg[t]["ha_c3"] += ha
                pm[t]["ha_mod"] += ha
                pm[t]["proy_mod"] += 1

    # 3. Consolidar registros municipales y agregar jerárquicamente (Depto, Región INAB, Subregión INAB, REDD+)
    for mcod_str, meta in sorted(muni_catalog.items(), key=lambda kv: int(kv[0])):
        mcod = int(mcod_str)
        if mcod >= max_mcod or raw_ha_by_muni[mcod] <= 0:
            continue
        raw_ha = float(raw_ha_by_muni[mcod])
        ha_of = float(meta.get("ha_oficial") or raw_ha)
        scale = ha_of / raw_ha if raw_ha > 0 else 1.0

        m_amen = {}
        for t in threats:
            c_vals = [round(float(muni_cls_ha[t][i][mcod] * scale), 2) for i in range(5)]
            ha_alto = round(c_vals[3] + c_vals[4], 2)
            m_amen[t] = {
                "score": round(float(muni_score_mean[t][mcod]), 1),
                "ha_c1": c_vals[0],
                "ha_c2": c_vals[1],
                "ha_c3": c_vals[2],
                "ha_c4": c_vals[3],
                "ha_c5": c_vals[4],
                "ha_alto": ha_alto,
                "pct_alto": round(100.0 * ha_alto / max(ha_of, 1.0), 1),
            }

        # Amenaza dominante municipal
        dom_t = max(["sequia", "incendios", "deslizamientos", "heladas"], key=lambda k: m_amen[k]["score"])
        sp_vals = [round(float(muni_soilp_ha[i][mcod] * scale), 2) for i in range(4)]

        m_pat = pat_by_muni.get(mcod) or {
            p: {"proyectos": 0, "ha_total": 0.0, **{t: {"ha_alto": 0.0, "proy_alto": 0, "ha_mod": 0.0, "proy_mod": 0} for t in threats}}
            for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION")
        }
        # Redondear valores de patrimonio municipal
        m_pat_clean = {}
        for p, pv in m_pat.items():
            m_pat_clean[p] = {
                "proyectos": int(pv["proyectos"]),
                "ha_total": round(float(pv["ha_total"]), 2),
                **{t: {"ha_alto": round(float(pv[t]["ha_alto"]), 2), "proy_alto": int(pv[t]["proy_alto"]), "ha_mod": round(float(pv[t]["ha_mod"]), 2), "proy_mod": int(pv[t]["proy_mod"])} for t in threats},
            }

        m_rec = {
            "id_zona": meta.get("id_zona") or f"{int(meta.get('codigo', mcod))}_{meta['codsubreg']}",
            "codigo": int(meta.get("codigo", mcod)),
            "municipio": meta["municipio"],
            "cod_dep": meta["cod_dep"],
            "depto": meta["depto"],
            "codreg": meta["codreg"],
            "codsubreg": meta["codsubreg"],
            "redd_id": meta["redd_id"],
            "redd_nombre": meta["redd_nombre"],
            "ha_total": round(ha_of, 2),
            "amenaza_dominante": dom_t,
            "amenazas": m_amen,
            "perfil_suelo": {"c1": sp_vals[0], "c2": sp_vals[1], "c3": sp_vals[2], "c4": sp_vals[3]},
            "clima": {
                "pp_15d_mm": round(float(muni_pp[mcod]), 1),
                "pp_eff_days": round(float(muni_eff[mcod]), 1),
                "cdd_15d": round(float(muni_cdd[mcod]), 1),
                "tmax_c": round(float(muni_tx[mcod]), 1),
                "tmin_min_c": round(float(muni_tn_min[mcod]), 1),
                "soil40_pct": round(float(muni_s40[mcod] * 100.0), 1),
                "soil100_pct": round(float(muni_s100[mcod] * 100.0), 1),
                "isc": round(float(muni_isc[mcod]), 1),
            },
            "patrimonio": m_pat_clean,
        }
        municipios_out.append(m_rec)

        # Acumular en Depto, Región INAB, Subregión INAB y REDD+
        groups = [
            (dept_acc, meta["cod_dep"], {"cod_dep": meta["cod_dep"], "depto": meta["depto"], "redd_id": meta["redd_id"], "redd_nombre": meta["redd_nombre"]}),
            (reg_acc, meta["codreg"], {"codreg": meta["codreg"], "region_nombre": INAB_REGION_NAMES.get(meta["codreg"], meta["codreg"])}),
            (subreg_acc, meta["codsubreg"], {"codsubreg": meta["codsubreg"], "codreg": meta["codreg"]}),
            (redd_acc, meta["redd_id"], {"redd_id": meta["redd_id"], "redd_nombre": meta["redd_nombre"]}),
        ]
        for store, key, bmeta in groups:
            if not key:
                continue
            b = store.setdefault(key, _init_bucket(bmeta))
            b["ha_total"] += ha_of
            for t in threats:
                bt = b["amenazas"][t]
                mt = m_amen[t]
                for ci in range(1, 6):
                    bt[f"ha_c{ci}"] += mt[f"ha_c{ci}"]
                bt["score_sum"] += mt["score"] * ha_of
                bt["ha_w"] += ha_of
            for ci in range(1, 5):
                b["perfil_suelo"][f"c{ci}"] += m_rec["perfil_suelo"][f"c{ci}"]
            bc = b["clima"]
            bc["pp_sum_w"] += m_rec["clima"]["pp_15d_mm"] * ha_of
            bc["tmax_sum_w"] += m_rec["clima"]["tmax_c"] * ha_of
            bc["tmin_min"] = min(bc["tmin_min"], m_rec["clima"]["tmin_min_c"])
            bc["soil40_sum_w"] += m_rec["clima"]["soil40_pct"] * ha_of
            bc["soil100_sum_w"] += m_rec["clima"]["soil100_pct"] * ha_of
            bc["cdd_sum_w"] += m_rec["clima"]["cdd_15d"] * ha_of
            bc["pp_eff_sum_w"] += m_rec["clima"]["pp_eff_days"] * ha_of
            bc["isc_sum_w"] += m_rec["clima"]["isc"] * ha_of
            for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION"):
                bp = b["patrimonio"][p]
                mp = m_pat_clean[p]
                bp["proyectos"] += mp["proyectos"]
                bp["ha_total"] += mp["ha_total"]
                for t in threats:
                    bp[t]["ha_alto"] += mp[t]["ha_alto"]
                    bp[t]["proy_alto"] += mp[t]["proy_alto"]
                    bp[t]["ha_mod"] += mp[t]["ha_mod"]
                    bp[t]["proy_mod"] += mp[t]["proy_mod"]

    def _finalize_buckets(store: dict):
        out = []
        for _, b in store.items():
            ht = max(b["ha_total"], 1.0)
            am = {}
            for t in threats:
                bt = b["amenazas"][t]
                ha_alto = bt["ha_c4"] + bt["ha_c5"]
                am[t] = {
                    "score": round(bt["score_sum"] / max(bt["ha_w"], 1.0), 1),
                    "ha_c1": round(bt["ha_c1"], 2),
                    "ha_c2": round(bt["ha_c2"], 2),
                    "ha_c3": round(bt["ha_c3"], 2),
                    "ha_c4": round(bt["ha_c4"], 2),
                    "ha_c5": round(bt["ha_c5"], 2),
                    "ha_alto": round(ha_alto, 2),
                    "pct_alto": round(100.0 * ha_alto / ht, 1),
                }
            dom = max(["sequia", "incendios", "deslizamientos", "heladas"], key=lambda k: am[k]["score"])
            bc = b["clima"]
            pat_f = {}
            for p, bp in b["patrimonio"].items():
                pat_f[p] = {
                    "proyectos": int(bp["proyectos"]),
                    "ha_total": round(bp["ha_total"], 2),
                    **{t: {"ha_alto": round(bp[t]["ha_alto"], 2), "proy_alto": int(bp[t]["proy_alto"]), "ha_mod": round(bp[t]["ha_mod"], 2), "proy_mod": int(bp[t]["proy_mod"])} for t in threats},
                }
            rec = {k: v for k, v in b.items() if k not in ("amenazas", "clima", "patrimonio", "perfil_suelo")}
            rec["ha_total"] = round(b["ha_total"], 2)
            rec["amenaza_dominante"] = dom
            rec["amenazas"] = am
            rec["perfil_suelo"] = {k: round(v, 2) for k, v in b["perfil_suelo"].items()}
            rec["clima"] = {
                "pp_15d_mm": round(bc["pp_sum_w"] / ht, 1),
                "pp_eff_days": round(bc["pp_eff_sum_w"] / ht, 1),
                "cdd_15d": round(bc["cdd_sum_w"] / ht, 1),
                "tmax_c": round(bc["tmax_sum_w"] / ht, 1),
                "tmin_min_c": round(bc["tmin_min"], 1),
                "soil40_pct": round(bc["soil40_sum_w"] / ht, 1),
                "soil100_pct": round(bc["soil100_sum_w"] / ht, 1),
                "isc": round(bc["isc_sum_w"] / ht, 1),
            }
            rec["patrimonio"] = pat_f
            out.append(rec)
        return out

    deptos_out = sorted(_finalize_buckets(dept_acc), key=lambda x: x["cod_dep"])
    regiones_out = sorted(_finalize_buckets(reg_acc), key=lambda x: x["codreg"])
    subregiones_out = sorted(_finalize_buckets(subreg_acc), key=lambda x: x["codsubreg"])
    redd_out = _finalize_buckets(redd_acc)

    # 4. Ecosistemas Estratégicos (píxel a píxel 250 m en ha reales)
    ecosistemas_out = []
    for eid_str, emeta in sorted(eco_catalog.items(), key=lambda kv: int(kv[0])):
        eid = int(eid_str)
        emask = (eco_id_u8 == eid)
        if not np.any(emask):
            continue
        eha = float(np.sum(pixel_ha[emask]))
        am = {}
        for t in threats:
            c_arr = mode_res["classes"][t][emask]
            s_arr = mode_res["scores"][t][emask]
            p_arr = pixel_ha[emask]
            c_vals = [round(float(np.sum(p_arr[c_arr == ci])), 2) for ci in range(1, 6)]
            ha_alto = round(c_vals[3] + c_vals[4], 2)
            am[t] = {
                "score": round(float(np.nanmean(s_arr)), 1),
                "ha_c1": c_vals[0], "ha_c2": c_vals[1], "ha_c3": c_vals[2], "ha_c4": c_vals[3], "ha_c5": c_vals[4],
                "ha_alto": ha_alto,
                "pct_alto": round(100.0 * ha_alto / max(eha, 1.0), 1),
            }
        ecosistemas_out.append({
            "id": eid,
            "tipoecosistema": emeta["tipoecosistema"],
            "ha_total": round(eha, 2),
            "amenazas": am,
        })

    # 5. Resumen Nacional
    nac_ha = round(sum(d["ha_total"] for d in deptos_out), 2)
    nac_amen = {}
    for t in threats:
        c_sums = [round(sum(d["amenazas"][t][f"ha_c{ci}"] for d in deptos_out), 2) for ci in range(1, 6)]
        ha_alto = round(c_sums[3] + c_sums[4], 2)
        nac_amen[t] = {
            "score": round(sum(d["amenazas"][t]["score"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
            "ha_c1": c_sums[0], "ha_c2": c_sums[1], "ha_c3": c_sums[2], "ha_c4": c_sums[3], "ha_c5": c_sums[4],
            "ha_alto": ha_alto,
            "pct_alto": round(100.0 * ha_alto / max(nac_ha, 1.0), 1),
        }

    # Limpiar pat_global
    pat_global_out = []
    for p in ("PINPEP", "PROBOSQUE", "PINFOR", "REPOBLACION"):
        pg = pat_global[p]
        top_mods = sorted(pg["modalidades"].items(), key=lambda kv: -kv[1])[:6]
        rec = {
            "programa": p,
            "proyectos": int(pg["proyectos"]),
            "ha_total": round(pg["ha_total"], 2),
            "top_modalidades": [{"modalidad": m, "ha": round(h, 2)} for m, h in top_mods],
        }
        for t in threats:
            rec[t] = {k: (int(v) if "proy" in k else round(float(v), 2)) for k, v in pg[t].items()}
        pat_global_out.append(rec)

    nac_soilp = {f"c{i}": round(sum(d["perfil_suelo"][f"c{i}"] for d in deptos_out), 2) for i in range(1, 5)}
    nac_clima = {
        "pp_15d_mm": round(sum(d["clima"]["pp_15d_mm"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "pp_eff_days": round(sum(d["clima"]["pp_eff_days"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "cdd_15d": round(sum(d["clima"]["cdd_15d"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "tmax_c": round(sum(d["clima"]["tmax_c"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "tmin_min_c": round(min(d["clima"]["tmin_min_c"] for d in deptos_out), 1),
        "soil40_pct": round(sum(d["clima"]["soil40_pct"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "soil100_pct": round(sum(d["clima"]["soil100_pct"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
        "isc": round(sum(d["clima"]["isc"] * d["ha_total"] for d in deptos_out) / max(nac_ha, 1.0), 1),
    }

    return {
        "nacional": {
            "ha_total": nac_ha,
            "amenazas": nac_amen,
            "perfil_suelo": nac_soilp,
            "clima": nac_clima,
        },
        "patrimonio_programas": pat_global_out,
        "regiones_redd": redd_out,
        "regiones_inab": regiones_out,
        "subregiones_inab": subregiones_out,
        "departamentos": deptos_out,
        "municipios": municipios_out,
        "ecosistemas": ecosistemas_out,
    }


# ── MAPAS CARTOGRÁFICOS AUTOMÁTICOS 300 DPI (PNG + PDF) Y GRÁFICOS BOLETÍN ──
def render_cartographic_map(
    class_arr: np.ndarray,
    title: str,
    subtitle: str,
    period_label: str,
    stats_box_lines: list,
    out_png: str,
    out_pdf: str,
    outline_doc: dict,
    palette_hex: list,
    legend_labels: list,
    footnote: str,
):
    """Genera mapa cartográfico institucional a 300 DPI (PNG y PDF) listo para diagramación de boletín."""
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    lon_min, lat_min, lon_max, lat_max = BBOX_GT

    fig = plt.figure(figsize=(8.5, 10.2), dpi=300, facecolor="#ffffff")
    ax = fig.add_axes([0.08, 0.14, 0.84, 0.72])
    ax.set_facecolor("#f1f5f9")

    # Submuestreo 2x para velocidad de render manteniendo nitidez ~500m en hoja carta 300 DPI
    arr_vis = class_arr[::2, ::2].astype(np.float32)
    arr_vis[arr_vis == 0] = np.nan

    n_cls = len(palette_hex)
    cmap = ListedColormap(palette_hex)
    cmap.set_bad(alpha=0.0)
    bounds = np.arange(0.5, n_cls + 1.5, 1.0)
    norm = BoundaryNorm(bounds, n_cls)

    ax.imshow(
        arr_vis,
        extent=[lon_min, lon_max, lat_min, lat_max],
        origin="upper",
        cmap=cmap,
        norm=norm,
        interpolation="nearest",
        zorder=2,
    )

    # Límites municipales/departamentales oficiales INAB
    for ring_obj in outline_doc.get("dept_border_rings", []):
        ring = ring_obj.get("ring") or []
        if len(ring) >= 3:
            xs = [pt[0] for pt in ring]
            ys = [pt[1] for pt in ring]
            ax.plot(xs, ys, color="#1e293b", linewidth=0.35, alpha=0.55, zorder=3)

    # Etiquetas de departamentos
    for _, dc in outline_doc.get("dept_centroids", {}).items():
        ax.text(
            dc["lon"], dc["lat"], dc["depto"],
            fontsize=5.5, fontweight="bold", color="#0f172a", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.12", facecolor="#ffffff", edgecolor="none", alpha=0.55),
            zorder=4,
        )

    # Grilla de coordenadas geográficas
    ax.set_xlim(lon_min, lon_max)
    ax.set_ylim(lat_min, lat_max)
    ax.set_xticks(np.arange(-92.0, -88.0, 1.0))
    ax.set_yticks(np.arange(14.0, 18.0, 1.0))
    ax.set_xticklabels([f"{abs(x):.0f}°W" for x in np.arange(-92.0, -88.0, 1.0)], fontsize=7.5, color="#334155")
    ax.set_yticklabels([f"{y:.0f}°N" for y in np.arange(14.0, 18.0, 1.0)], fontsize=7.5, color="#334155")
    ax.grid(True, linestyle="--", linewidth=0.45, color="#64748b", alpha=0.45, zorder=1)
    for sp in ax.spines.values():
        sp.set_edgecolor("#0f172a")
        sp.set_linewidth(1.0)

    # Rosa de los vientos / Flecha de Norte (esquina superior derecha)
    ax.annotate(
        "N", xy=(0.94, 0.94), xytext=(0.94, 0.85),
        xycoords="axes fraction", textcoords="axes fraction",
        ha="center", va="center", fontsize=11, fontweight="bold", color="#0f172a",
        arrowprops=dict(arrowstyle="-|>,head_width=0.35,head_length=0.55", color="#0f172a", lw=1.6),
        zorder=6,
    )

    # Barra de escala gráfica (~100 km a 15.5°N: 1° lon ≈ 107.2 km -> 0.933° = 100 km)
    sx0, sy0 = -92.12, 13.86
    deg_50km = 50.0 / 107.2
    ax.add_patch(mpatches.Rectangle((sx0, sy0), deg_50km, 0.06, facecolor="#0f172a", edgecolor="#0f172a", lw=0.6, zorder=6))
    ax.add_patch(mpatches.Rectangle((sx0 + deg_50km, sy0), deg_50km, 0.06, facecolor="#ffffff", edgecolor="#0f172a", lw=0.6, zorder=6))
    ax.text(sx0, sy0 + 0.09, "0", fontsize=6.5, fontweight="bold", ha="center", color="#0f172a", zorder=6)
    ax.text(sx0 + deg_50km, sy0 + 0.09, "50", fontsize=6.5, fontweight="bold", ha="center", color="#0f172a", zorder=6)
    ax.text(sx0 + 2 * deg_50km, sy0 + 0.09, "100 km", fontsize=6.5, fontweight="bold", ha="center", color="#0f172a", zorder=6)

    # Cuadro de Leyenda (esquina superior izquierda)
    patches = [mpatches.Patch(facecolor=palette_hex[i], edgecolor="#334155", linewidth=0.5, label=legend_labels[i]) for i in range(n_cls)]
    leg = ax.legend(
        handles=patches, loc="upper left", frameon=True, facecolor="#ffffff",
        edgecolor="#cbd5e1", framealpha=0.94, fontsize=7.5, title="Nivel / Categoría",
        title_fontsize=8.0,
    )
    leg.get_title().set_fontweight("bold")
    leg.set_zorder(7)

    # Cuadro de estadísticas nacionales (esquina inferior derecha)
    if stats_box_lines:
        box_txt = "\n".join(stats_box_lines)
        ax.text(
            0.98, 0.025, box_txt, transform=ax.transAxes,
            fontsize=7.2, va="bottom", ha="right", color="#0f172a", family="monospace",
            bbox=dict(boxstyle="round,pad=0.45", facecolor="#ffffff", edgecolor="#0f172a", linewidth=0.8, alpha=0.94),
            zorder=7,
        )

    # Encabezado institucional INAB / INSIVUMEH
    fig.patches.append(mpatches.Rectangle((0.0, 0.895), 1.0, 0.105, transform=fig.transFigure, facecolor="#0b1f14", edgecolor="none"))
    fig.patches.append(mpatches.Rectangle((0.0, 0.890), 1.0, 0.006, transform=fig.transFigure, facecolor="#b5e65b", edgecolor="none"))
    fig.text(0.05, 0.962, "INSTITUTO NACIONAL DE BOSQUES — INAB  |  MONITOREO CLIMÁTICO FORESTAL", fontsize=8.0, fontweight="bold", color="#b5e65b")
    fig.text(0.05, 0.930, title, fontsize=13.5, fontweight="bold", color="#ffffff")
    fig.text(0.05, 0.905, f"{subtitle}  •  Periodo: {period_label}", fontsize=8.3, color="#cbd5e1")

    # Pie de página metodológico
    fig.text(0.05, 0.068, footnote, fontsize=7.0, color="#334155", linespacing=1.35)
    fig.text(0.05, 0.025, "Proyección cartográfica: WGS84 (EPSG:4326) / Superficies en hectáreas GTM  •  Resolución espacial: 250 m/píxel  •  SIG-INAB / INSIVUMEH", fontsize=6.8, color="#64748b", style="italic")

    fig.savefig(out_png, dpi=300)
    if out_pdf:
        fig.savefig(out_pdf, dpi=300)
    plt.close(fig)


def render_bulletin_charts(diag_stats: dict, period_label: str, out_dir: str) -> list:
    """Genera 5 gráficos de alta resolución (300 DPI) en fondo limpio listos para el boletín."""
    os.makedirs(out_dir, exist_ok=True)
    generated = []

    plt.rcParams.update({"font.sans-serif": ["DejaVu Sans"], "axes.edgecolor": "#cbd5e1"})

    # Gráfico 1: Distribución Nacional de Hectáreas por Amenaza (Barras apiladas horizontales)
    threats = [("integrado", "Índice Integrado (IAF)"), ("incendios", "Incendios (SPPIF)"), ("sequia", "Sequía (CDI-WRF)"), ("deslizamientos", "Deslizamientos"), ("heladas", "Heladas")]
    fig, ax = plt.subplots(figsize=(9.5, 4.8), dpi=300, facecolor="#ffffff")
    y_pos = np.arange(len(threats))
    lefts = np.zeros(len(threats))
    for ci in range(1, 6):
        vals = np.array([diag_stats["nacional"]["amenazas"][k][f"ha_c{ci}"] / 1e6 for k, _ in threats])
        ax.barh(y_pos, vals, left=lefts, color=RISK_HEX[ci - 1], edgecolor="#ffffff", height=0.58, label=CLASS_LABELS[ci])
        lefts += vals
    ax.set_yticks(y_pos)
    ax.set_yticklabels([lbl for _, lbl in threats], fontsize=9.5, fontweight="bold", color="#0f172a")
    ax.invert_yaxis()
    ax.set_xlabel("Superficie territorial nacional (millones de hectáreas)", fontsize=9.5, color="#334155")
    ax.set_title(f"Distribución Nacional de Susceptibilidad Forestal por Amenaza — {period_label}", fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)
    ax.legend(loc="lower right", ncol=5, frameon=True, fontsize=8.0)
    ax.grid(axis="x", linestyle="--", alpha=0.45)
    p1 = os.path.join(out_dir, "grafico_01_hectareas_amenaza_nacional.png")
    fig.tight_layout()
    fig.savefig(p1, dpi=300)
    plt.close(fig)
    generated.append(p1)

    # Gráfico 2: Hectáreas en Riesgo Alto / Muy Alto en PINPEP, PROBOSQUE, PINFOR y Repoblación
    progs = diag_stats["patrimonio_programas"]
    fig, ax = plt.subplots(figsize=(9.5, 5.0), dpi=300, facecolor="#ffffff")
    x = np.arange(len(progs))
    w = 0.18
    t_bars = [("incendios", "Incendios", "#dc2626"), ("sequia", "Sequía", "#f59e0b"), ("deslizamientos", "Deslizamientos", "#0284c7"), ("heladas", "Heladas", "#7c3aed")]
    for idx, (tk, tlbl, col) in enumerate(t_bars):
        vals = [p[tk]["ha_c45"] for p in progs]
        ax.bar(x + (idx - 1.5) * w, vals, width=w, color=col, label=tlbl)
    ax.set_xticks(x)
    ax.set_xticklabels([
        f"Oblig. Repoblación\n({p['proyectos']:,} oblig.)" if p["programa"] == "REPOBLACION"
        else f"{p['programa']}\n({p['proyectos']:,} proy.)"
        for p in progs
    ], fontsize=9, fontweight="bold")
    ax.set_ylabel("Hectáreas bajo riesgo Alto + Muy Alto (ha)", fontsize=9.5)
    ax.set_title(f"Incentivos Forestales y Obligaciones de Repoblación en Riesgo Alto / Muy Alto — {period_label}", fontsize=11.0, fontweight="bold", pad=12)
    ax.legend(frameon=True, fontsize=8.5)
    ax.grid(axis="y", linestyle="--", alpha=0.45)
    p2 = os.path.join(out_dir, "grafico_02_incentivos_pinpep_probosque_repoblacion.png")
    fig.tight_layout()
    fig.savefig(p2, dpi=300)
    plt.close(fig)
    generated.append(p2)

    # Gráfico 3: Top 15 Departamentos por % de Territorio en Riesgo Alto + Muy Alto (IAF)
    top_dep = sorted(diag_stats["departamentos"], key=lambda d: -d["amenazas"]["integrado"]["pct_alto"])[:15]
    fig, ax = plt.subplots(figsize=(9.5, 5.8), dpi=300, facecolor="#ffffff")
    names = [d["depto"] for d in top_dep]
    vals = [d["amenazas"]["integrado"]["pct_alto"] for d in top_dep]
    cols = ["#dc2626" if v >= 45 else ("#f97316" if v >= 20 else "#facc15") for v in vals]
    bars = ax.barh(names, vals, color=cols, height=0.65)
    ax.invert_yaxis()
    ax.set_xlabel("% de superficie departamental en riesgo Alto / Muy Alto (IAF)", fontsize=9.5)
    ax.set_title(f"Top 15 Departamentos con Mayor Susceptibilidad Integrada (IAF) — {period_label}", fontsize=11.5, fontweight="bold", pad=12)
    for b, d in zip(bars, top_dep):
        ax.text(b.get_width() + 0.8, b.get_y() + b.get_height() / 2, f"{d['amenazas']['integrado']['pct_alto']:.1f}% ({d['amenazas']['integrado']['ha_alto']:,.0f} ha)", va="center", fontsize=7.8, color="#0f172a")
    ax.set_xlim(0, max(vals + [10]) * 1.28)
    ax.grid(axis="x", linestyle="--", alpha=0.45)
    p3 = os.path.join(out_dir, "grafico_03_top15_departamentos_riesgo.png")
    fig.tight_layout()
    fig.savefig(p3, dpi=300)
    plt.close(fig)
    generated.append(p3)

    # Gráfico 4: Perfil Climático y de Humedad del Suelo por las 5 Regiones REDD+
    redds = diag_stats["regiones_redd"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.6), dpi=300, facecolor="#ffffff")
    rnames = [r["redd_nombre"] for r in redds]
    y = np.arange(len(rnames))
    ax1.barh(y - 0.18, [r["clima"]["soil40_pct"] for r in redds], height=0.35, color="#16a34a", label="40–100 cm")
    ax1.barh(y + 0.18, [r["clima"]["soil100_pct"] for r in redds], height=0.35, color="#0284c7", label="100–200 cm")
    ax1.axvline(28.0, color="#dc2626", linestyle="--", linewidth=1.1, label="Umbral déficit (28%)")
    ax1.set_yticks(y)
    ax1.set_yticklabels(rnames, fontsize=8.5, fontweight="bold")
    ax1.invert_yaxis()
    ax1.set_xlabel("Humedad volumétrica WRF (%)")
    ax1.set_title("Humedad Profunda del Suelo (WRF)", fontsize=10, fontweight="bold")
    ax1.legend(fontsize=7.5)
    ax1.grid(axis="x", linestyle="--", alpha=0.4)

    ax2.barh(y, [r["clima"]["pp_15d_mm"] for r in redds], height=0.52, color="#0ea5e9", label="Lluvia 15d (mm)")
    ax2.set_yticks(y)
    ax2.set_yticklabels([""] * len(rnames))
    ax2.invert_yaxis()
    ax2.set_xlabel("Precipitación acumulada quincenal (mm)")
    ax2.set_title("Lluvia Acumulada y Días Secos (CDD)", fontsize=10, fontweight="bold")
    for idx, r in enumerate(redds):
        ax2.text(r["clima"]["pp_15d_mm"] + 1.5, idx, f"{r['clima']['pp_15d_mm']:.0f} mm | CDD: {r['clima']['cdd_15d']:.0f}d | Tmax: {r['clima']['tmax_c']:.1f}°C", va="center", fontsize=7.6)
    ax2.set_xlim(0, max([r["clima"]["pp_15d_mm"] for r in redds] + [20]) * 1.55)
    ax2.grid(axis="x", linestyle="--", alpha=0.4)
    fig.suptitle(f"Diagnóstico Climático Forestal por Regiones REDD+ — {period_label}", fontsize=11.5, fontweight="bold")
    p4 = os.path.join(out_dir, "grafico_04_regiones_redd_perfil_climatico.png")
    fig.tight_layout()
    fig.savefig(p4, dpi=300)
    plt.close(fig)
    generated.append(p4)

    # Gráfico 5: Ecosistemas Estratégicos en Riesgo Alto + Muy Alto
    ecos = diag_stats["ecosistemas"]
    if ecos:
        fig, ax = plt.subplots(figsize=(9.5, 4.4), dpi=300, facecolor="#ffffff")
        enames = [e["tipoecosistema"] for e in ecos]
        y = np.arange(len(enames))
        w = 0.25
        ax.barh(y - w, [e["amenazas"]["incendios"]["pct_alto"] for e in ecos], height=w, color="#dc2626", label="Incendios")
        ax.barh(y,     [e["amenazas"]["sequia"]["pct_alto"] for e in ecos],    height=w, color="#f59e0b", label="Sequía")
        ax.barh(y + w, [e["amenazas"]["deslizamientos"]["pct_alto"] for e in ecos], height=w, color="#0284c7", label="Deslizamientos")
        ax.set_yticks(y)
        ax.set_yticklabels(enames, fontsize=8.5, fontweight="bold")
        ax.invert_yaxis()
        ax.set_xlabel("% del ecosistema en susceptibilidad Alta / Muy Alta")
        ax.set_title(f"Exposición de Ecosistemas Estratégicos por Amenaza — {period_label}", fontsize=11, fontweight="bold", pad=10)
        ax.legend(fontsize=8.5)
        ax.grid(axis="x", linestyle="--", alpha=0.45)
        p5 = os.path.join(out_dir, "grafico_05_ecosistemas_estrategicos_riesgo.png")
        fig.tight_layout()
        fig.savefig(p5, dpi=300)
        plt.close(fig)
        generated.append(p5)

    return generated


# ── EXPORTACIÓN DE TABLAS CSV (UTF-8 BOM), GEOJSON Y FICHA CLIMÁTICA ─────────
def export_csv_tables_and_summary(diag_stats: dict, fcst_stats: dict, meta_info: dict, tables_dir: str, summary_dir: str):
    os.makedirs(tables_dir, exist_ok=True)
    os.makedirs(summary_dir, exist_ok=True)
    exported_tables = []

    def _write_csv(path, headers, rows):
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(headers)
            w.writerows(rows)
        exported_tables.append(path)

    # 1. Municipios x Subregión INAB (343 unidades administrativas oficiales)
    m_headers = [
        "id_zona", "codigo", "municipio", "depto", "region_inab", "subregion_inab", "region_redd", "ha_total",
        "amenaza_dominante", "iaf_score", "iaf_ha_alto", "iaf_pct_alto",
        "incendios_score", "incendios_ha_alto", "sequia_score", "sequia_ha_alto",
        "deslizamientos_score", "deslizamientos_ha_alto", "heladas_score", "heladas_ha_alto",
        "pp_15d_mm", "pp_eff_days", "cdd_15d", "tmax_c", "tmin_min_c", "soil40_pct", "soil100_pct", "isc",
        "pinpep_ha_alto", "probosque_ha_alto", "repoblacion_ha_alto",
    ]
    m_rows = []
    for m in diag_stats["municipios"]:
        am = m["amenazas"]
        cl = m["clima"]
        pt = m["patrimonio"]
        m_rows.append([
            m.get("id_zona", f"{m['codigo']}_{m['codsubreg']}"),
            m["codigo"], m["municipio"], m["depto"], m["codreg"], m["codsubreg"], m["redd_nombre"], m["ha_total"],
            m["amenaza_dominante"], am["integrado"]["score"], am["integrado"]["ha_alto"], am["integrado"]["pct_alto"],
            am["incendios"]["score"], am["incendios"]["ha_alto"], am["sequia"]["score"], am["sequia"]["ha_alto"],
            am["deslizamientos"]["score"], am["deslizamientos"]["ha_alto"], am["heladas"]["score"], am["heladas"]["ha_alto"],
            cl["pp_15d_mm"], cl["pp_eff_days"], cl["cdd_15d"], cl["tmax_c"], cl["tmin_min_c"], cl["soil40_pct"], cl["soil100_pct"], cl["isc"],
            pt["PINPEP"]["integrado"]["ha_alto"], pt["PROBOSQUE"]["integrado"]["ha_alto"], pt["REPOBLACION"]["integrado"]["ha_alto"],
        ])
    _write_csv(os.path.join(tables_dir, "estadisticas_municipios.csv"), m_headers, m_rows)

    # 2. Departamentos
    d_headers = [
        "cod_dep", "departamento", "region_redd", "ha_total", "amenaza_dominante",
        "iaf_score", "iaf_ha_alto", "iaf_pct_alto",
        "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto",
        "pp_15d_mm", "tmax_c", "tmin_min_c", "soil40_pct", "soil100_pct", "isc",
    ]
    d_rows = [
        [
            d["cod_dep"], d["depto"], d["redd_nombre"], d["ha_total"], d["amenaza_dominante"],
            d["amenazas"]["integrado"]["score"], d["amenazas"]["integrado"]["ha_alto"], d["amenazas"]["integrado"]["pct_alto"],
            d["amenazas"]["incendios"]["ha_alto"], d["amenazas"]["sequia"]["ha_alto"],
            d["amenazas"]["deslizamientos"]["ha_alto"], d["amenazas"]["heladas"]["ha_alto"],
            d["clima"]["pp_15d_mm"], d["clima"]["tmax_c"], d["clima"]["tmin_min_c"],
            d["clima"]["soil40_pct"], d["clima"]["soil100_pct"], d["clima"]["isc"],
        ]
        for d in diag_stats["departamentos"]
    ]
    _write_csv(os.path.join(tables_dir, "estadisticas_departamentos.csv"), d_headers, d_rows)

    # 3. Regiones INAB & REDD+
    _write_csv(
        os.path.join(tables_dir, "estadisticas_regiones_inab.csv"),
        ["codreg", "region_inab", "ha_total", "amenaza_dominante", "iaf_score", "iaf_ha_alto", "iaf_pct_alto", "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto"],
        [[r["codreg"], r["region_nombre"], r["ha_total"], r["amenaza_dominante"], r["amenazas"]["integrado"]["score"], r["amenazas"]["integrado"]["ha_alto"], r["amenazas"]["integrado"]["pct_alto"], r["amenazas"]["incendios"]["ha_alto"], r["amenazas"]["sequia"]["ha_alto"], r["amenazas"]["deslizamientos"]["ha_alto"], r["amenazas"]["heladas"]["ha_alto"]] for r in diag_stats["regiones_inab"]],
    )
    _write_csv(
        os.path.join(tables_dir, "estadisticas_regiones_redd.csv"),
        ["redd_id", "region_redd", "ha_total", "amenaza_dominante", "iaf_score", "iaf_ha_alto", "iaf_pct_alto", "pp_15d_mm", "cdd_15d", "tmax_c", "tmin_min_c", "soil40_pct", "soil100_pct", "isc"],
        [[r["redd_id"], r["redd_nombre"], r["ha_total"], r["amenaza_dominante"], r["amenazas"]["integrado"]["score"], r["amenazas"]["integrado"]["ha_alto"], r["amenazas"]["integrado"]["pct_alto"], r["clima"]["pp_15d_mm"], r["clima"]["cdd_15d"], r["clima"]["tmax_c"], r["clima"]["tmin_min_c"], r["clima"]["soil40_pct"], r["clima"]["soil100_pct"], r["clima"]["isc"]] for r in diag_stats["regiones_redd"]],
    )

    # 4. Incentivos y Repoblación
    p_headers = ["programa", "proyectos_activos", "ha_total", "iaf_proy_alto", "iaf_ha_alto", "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto"]
    p_rows = [[p["programa"], p["proyectos"], p["ha_total"], p["integrado"]["proy_c45"], p["integrado"]["ha_c45"], p["incendios"]["ha_c45"], p["sequia"]["ha_c45"], p["deslizamientos"]["ha_c45"], p["heladas"]["ha_c45"]] for p in diag_stats["patrimonio_programas"]]
    _write_csv(os.path.join(tables_dir, "estadisticas_incentivos_programas.csv"), p_headers, p_rows)

    # 5. Ecosistemas
    _write_csv(
        os.path.join(tables_dir, "estadisticas_ecosistemas.csv"),
        ["id", "tipoecosistema", "ha_total", "iaf_ha_alto", "iaf_pct_alto", "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto"],
        [[e["id"], e["tipoecosistema"], e["ha_total"], e["amenazas"]["integrado"]["ha_alto"], e["amenazas"]["integrado"]["pct_alto"], e["amenazas"]["incendios"]["ha_alto"], e["amenazas"]["sequia"]["ha_alto"], e["amenazas"]["deslizamientos"]["ha_alto"], e["amenazas"]["heladas"]["ha_alto"]] for e in diag_stats["ecosistemas"]],
    )

    # 6. Ficha Climática Cuantitativa (MD + HTML — diagnóstico y perspectiva, cero recomendaciones silviculturales)
    import html as _html

    nac = diag_stats["nacional"]
    fnac = fcst_stats["nacional"]
    loocv = meta_info.get("loocv") or {}
    period = meta_info["period_label"]

    inc_progs = [p for p in diag_stats["patrimonio_programas"] if p["programa"] in ("PROBOSQUE", "PINPEP", "PINFOR")]
    fcst_prog_map = {p["programa"]: p for p in fcst_stats.get("patrimonio_programas", [])}
    rep_diag = next((p for p in diag_stats["patrimonio_programas"] if p["programa"] == "REPOBLACION"), None)
    rep_fcst = fcst_prog_map.get("REPOBLACION")

    inc_tot_proy = sum(p["proyectos"] for p in inc_progs)
    inc_tot_ha = sum(p["ha_total"] for p in inc_progs)
    inc_diag_proy = sum(p["integrado"]["proy_c45"] for p in inc_progs)
    inc_diag_ha = sum(p["integrado"]["ha_c45"] for p in inc_progs)
    inc_fcst_proy = sum(fcst_prog_map[p["programa"]]["integrado"]["proy_c45"] for p in inc_progs if p["programa"] in fcst_prog_map)
    inc_fcst_ha = sum(fcst_prog_map[p["programa"]]["integrado"]["ha_c45"] for p in inc_progs if p["programa"] in fcst_prog_map)

    amenazas_meta = [
        ("integrado", "Índice Integrado (IAF)"),
        ("incendios", "Incendios Forestales (SPPIF/WRF)"),
        ("sequia", "Sequía Forestal (CDI-WRF)"),
        ("deslizamientos", "Deslizamientos Forestales"),
        ("heladas", "Heladas Forestales"),
    ]

    md_lines = [
        f"# Ficha Climática Forestal Quincenal — {period}",
        "",
        f"**Institución:** Instituto Nacional de Bosques (INAB) — Departamento de SIG / Monitoreo Climático Forestal  ",
        f"**Fuente Climática Oficial:** Modelo WRF de INSIVUMEH (`ecmwf_bmj_4km`, `regional`, `gfsd1`) calibrado a 250 m con DEM 20 m, Red ANACAFE y Sentinel-3 OLCI NDVI (250 m)  ",
        f"**Ventana Diagnóstico:** {meta_info['diag_start']} al {meta_info['diag_end']} ({meta_info['diag_days']} días) | **Perspectiva:** Próximos {meta_info['fcst_days']} días  ",
        f"**Generado:** {meta_info['generated_gt']}",
        "",
        "## 1. Resumen Nacional de Susceptibilidad (Diagnóstico vs. Perspectiva 15 días)",
        "",
        "| Amenaza Forestal | Diagnóstico: Ha Alto/Muy Alto | % Nacional | Perspectiva 15d: Ha Alto/Muy Alto | % Nacional |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for k, lbl in amenazas_meta:
        md_lines.append(
            f"| {lbl} | {nac['amenazas'][k]['ha_alto']:,.0f} ha | {nac['amenazas'][k]['pct_alto']:.1f}% | {fnac['amenazas'][k]['ha_alto']:,.0f} ha | {fnac['amenazas'][k]['pct_alto']:.1f}% |"
        )

    md_lines += [
        "",
        "## 2. Perfil de Humedad del Suelo y Comportamiento de Lluvias (Diagnóstico y Perspectiva)",
        f"- **Lluvia acumulada media nacional (15 días):** {nac['clima']['pp_15d_mm']} mm (días con lluvia efectiva ≥ 5 mm: {nac['clima']['pp_eff_days']} días; racha seca media CDD: {nac['clima']['cdd_15d']} días) | **Perspectiva 15d:** {fnac['clima']['pp_15d_mm']} mm.",
        f"- **Temperatura máxima media:** {nac['clima']['tmax_c']} °C | **Mínima absoluta registrada:** {nac['clima']['tmin_min_c']} °C (Perspectiva Tmin abs.: {fnac['clima']['tmin_min_c']} °C).",
        f"- **Humedad profunda del suelo (WRF):** {nac['clima']['soil40_pct']}% (40–100 cm) y {nac['clima']['soil100_pct']}% (100–200 cm) | **Perspectiva 40–100 cm:** {fnac['clima']['soil40_pct']}%.",
        f"- **Distribución territorial del perfil de humedad:** Déficit profundo: **{nac['perfil_suelo']['c1']:,.0f} ha** | Solo superficie húmeda: **{nac['perfil_suelo']['c2']:,.0f} ha** | Reserva radicular adecuada: **{nac['perfil_suelo']['c3']:,.0f} ha** | Suelo saturado: **{nac['perfil_suelo']['c4']:,.0f} ha**.",
        "",
        "## 3. Incentivos Forestales y Obligaciones de Repoblación Expuestos (Riesgo Alto / Muy Alto — IAF)",
        "",
        "### 3.1 Incentivos Forestales Activos (PROBOSQUE, PINPEP y PINFOR)",
        "",
        "| Programa de Incentivos | Proyectos Activos | Área Total (ha) | Diag. Proyectos Alto/MA | Diag. Ha Alto/MA | Persp. 15d Ha Alto/MA |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for p in inc_progs:
        pf = fcst_prog_map.get(p["programa"], p)
        md_lines.append(
            f"| **{p['programa']}** | {p['proyectos']:,} | {p['ha_total']:,.1f} | {p['integrado']['proy_c45']:,} | {p['integrado']['ha_c45']:,.1f} ha | {pf['integrado']['ha_c45']:,.1f} ha |"
        )
    md_lines.append(
        f"| **Total Incentivos Forestales** | **{inc_tot_proy:,}** | **{inc_tot_ha:,.1f}** | **{inc_diag_proy:,}** | **{inc_diag_ha:,.1f} ha** | **{inc_fcst_ha:,.1f} ha** |"
    )

    md_lines += [
        "",
        "### 3.2 Obligaciones de Repoblación Forestal",
        "",
        "| Instrumento Legal | Obligaciones Vigentes | Área Total (ha) | Diag. Obligaciones Alto/MA | Diag. Ha Alto/MA | Persp. 15d Ha Alto/MA |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    if rep_diag:
        rep_f_ha = rep_fcst["integrado"]["ha_c45"] if rep_fcst else 0.0
        md_lines.append(
            f"| **Obligaciones de Repoblación** | {rep_diag['proyectos']:,} | {rep_diag['ha_total']:,.1f} | {rep_diag['integrado']['proy_c45']:,} | {rep_diag['integrado']['ha_c45']:,.1f} ha | {rep_f_ha:,.1f} ha |"
        )

    md_lines += [
        "",
        "## 4. Regiones REDD+ — Diagnóstico Quincenal",
        "",
        "| Región REDD+ | Ha en Riesgo Alto/Muy Alto (IAF) | % | Amenaza Dominante | Lluvia 15d (mm) | Tmax (°C) | Tmin Abs (°C) | Suelo 40–100cm (%) | ISC |",
        "| :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in diag_stats["regiones_redd"]:
        md_lines.append(
            f"| {r['redd_nombre']} | {r['amenazas']['integrado']['ha_alto']:,.0f} | {r['amenazas']['integrado']['pct_alto']:.1f}% | {r['amenaza_dominante'].capitalize()} | {r['clima']['pp_15d_mm']} | {r['clima']['tmax_c']} | {r['clima']['tmin_min_c']} | {r['clima']['soil40_pct']}% | {r['clima']['isc']} |"
        )

    ca = meta_info.get("chirps_audit") or {}
    md_lines += [
        "",
        "## 5. Validación Estadística Diaria LOOCV (WRF Crudo vs. WRF+DEM+ANACAFE) y Fusión CHIRPS v3.0",
        f"- **Tmax (°C):** {json.dumps(loocv.get('tmax_c'), ensure_ascii=False)}",
        f"- **Tmed (°C):** {json.dumps(loocv.get('tmed_c'), ensure_ascii=False)}",
        f"- **Tmin (°C):** {json.dumps(loocv.get('tmin_c'), ensure_ascii=False)}",
        f"- **Precipitación diaria (mm/d):** {json.dumps(loocv.get('precip_mm'), ensure_ascii=False)}",
        f"- **Precipitación acumulada 15 días (mm):** {json.dumps(loocv.get('precip_15d_mm'), ensure_ascii=False)}",
        f"- **Fusión Multiplicativa {ca.get('version', 'CHIRPS v3.0')} (zonas sin cobertura ANACAFE):** {json.dumps(ca, ensure_ascii=False)}",
        "- **Nota metodológica completa (PBIAS y umbrales Moriasi et al., 2007):** ver `ficha_tecnica_validacion_wrf.md`.",
    ]

    md_path = os.path.join(summary_dir, "ficha_climatica_quincenal.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md_lines) + "\n")

    # HTML formateado limpio (tablas reales y tarjetas resumen, sin <pre> ni botones de impresión)
    e = _html.escape
    amenazas_rows_html = "".join(
        f"<tr><td><strong>{e(lbl)}</strong></td>"
        f"<td class='num'>{nac['amenazas'][k]['ha_alto']:,.0f} ha</td>"
        f"<td class='num'>{nac['amenazas'][k]['pct_alto']:.1f}%</td>"
        f"<td class='num'>{fnac['amenazas'][k]['ha_alto']:,.0f} ha</td>"
        f"<td class='num'>{fnac['amenazas'][k]['pct_alto']:.1f}%</td></tr>"
        for k, lbl in amenazas_meta
    )
    inc_rows_html = "".join(
        f"<tr><td><strong>{e(p['programa'])}</strong></td>"
        f"<td class='num'>{p['proyectos']:,}</td>"
        f"<td class='num'>{p['ha_total']:,.1f} ha</td>"
        f"<td class='num'>{p['integrado']['proy_c45']:,}</td>"
        f"<td class='num'>{p['integrado']['ha_c45']:,.1f} ha</td>"
        f"<td class='num'>{fcst_prog_map.get(p['programa'], p)['integrado']['ha_c45']:,.1f} ha</td></tr>"
        for p in inc_progs
    ) + (
        f"<tr class='subtotal'><td><strong>Total Incentivos Forestales</strong></td>"
        f"<td class='num'><strong>{inc_tot_proy:,}</strong></td>"
        f"<td class='num'><strong>{inc_tot_ha:,.1f} ha</strong></td>"
        f"<td class='num'><strong>{inc_diag_proy:,}</strong></td>"
        f"<td class='num'><strong>{inc_diag_ha:,.1f} ha</strong></td>"
        f"<td class='num'><strong>{inc_fcst_ha:,.1f} ha</strong></td></tr>"
    )
    rep_row_html = ""
    if rep_diag:
        rep_f_proy = rep_fcst["integrado"]["proy_c45"] if rep_fcst else 0
        rep_f_ha = rep_fcst["integrado"]["ha_c45"] if rep_fcst else 0.0
        rep_row_html = (
            f"<tr><td><strong>Obligaciones de Repoblación</strong></td>"
            f"<td class='num'>{rep_diag['proyectos']:,}</td>"
            f"<td class='num'>{rep_diag['ha_total']:,.1f} ha</td>"
            f"<td class='num'>{rep_diag['integrado']['proy_c45']:,}</td>"
            f"<td class='num'>{rep_diag['integrado']['ha_c45']:,.1f} ha</td>"
            f"<td class='num'>{rep_f_proy:,} ({rep_f_ha:,.1f} ha)</td></tr>"
        )
    redd_rows_html = "".join(
        f"<tr><td><strong>{e(r['redd_nombre'])}</strong></td>"
        f"<td class='num'>{r['amenazas']['integrado']['ha_alto']:,.0f} ha</td>"
        f"<td class='num'>{r['amenazas']['integrado']['pct_alto']:.1f}%</td>"
        f"<td>{e(r['amenaza_dominante'].capitalize())}</td>"
        f"<td class='num'>{r['clima']['pp_15d_mm']} mm</td>"
        f"<td class='num'>{r['clima']['tmax_c']} °C</td>"
        f"<td class='num'>{r['clima']['tmin_min_c']} °C</td>"
        f"<td class='num'>{r['clima']['soil40_pct']}%</td>"
        f"<td class='num'>{r['clima']['isc']}</td></tr>"
        for r in diag_stats["regiones_redd"]
    )

    loocv_rows_html = ""
    for var_key, var_lbl, unit in [
        ("tmax_c", "Tmax", "°C"),
        ("tmed_c", "Tmed", "°C"),
        ("tmin_c", "Tmin", "°C"),
        ("precip_mm", "Precipitación diaria", "mm/d"),
        ("precip_15d_mm", "Precipitación acumulada 15d", "mm"),
    ]:
        obj = loocv.get(var_key) or {}
        cr = obj.get("wrf_crudo") or {}
        cal = obj.get("wrf_calibrado") or {}
        if cal:
            loocv_rows_html += (
                f"<tr><td><strong>{var_lbl}</strong></td>"
                f"<td class='num'>{obj.get('n_muestras', 0):,}</td>"
                f"<td class='num'>{cr.get('r2', '—')} / {cr.get('rmse', '—')} {unit}</td>"
                f"<td class='num'><strong>{cal.get('r2', '—')} / {cal.get('rmse', '—')} {unit}</strong></td>"
                f"<td class='num'>{cal.get('pbias_pct', '—')}%</td></tr>"
            )
        else:
            loocv_rows_html += f"<tr><td><strong>{var_lbl}</strong></td><td class='num'>0</td><td colspan='3'>Sin cruces suficientes en la ventana</td></tr>"

    rep_card_ha = rep_diag["integrado"]["ha_c45"] if rep_diag else 0.0
    rep_card_cnt = rep_diag["integrado"]["proy_c45"] if rep_diag else 0

    ficha_html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Ficha Climática Forestal — {e(period)}</title>
  <style>
    :root {{ --bg:#000000; --surface:#0b0b0b; --border:rgba(255,255,255,0.12); --accent:#b5e65b; --rep:#e879f9; --warn:#f97316; --text:#ffffff; --muted:#a3a3a3; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:'Segoe UI',system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--text); line-height:1.55; padding:24px 18px 40px; font-size:14px; }}
    .wrap {{ max-width:1040px; margin:0 auto; }}
    .hero {{ background:#0b0b0b; border:1px solid rgba(181,230,91,0.45); border-radius:12px; padding:20px 22px; margin-bottom:18px; }}
    .eyebrow {{ color:var(--accent); font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:0.08em; margin-bottom:6px; }}
    h1 {{ font-size:23px; margin-bottom:8px; }}
    .meta {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; font-size:12px; color:#d4d4d4; }}
    .chip {{ background:#000; border:1px solid var(--border); border-radius:999px; padding:4px 10px; }}
    .chip strong {{ color:var(--accent); }}
    .kpis {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; margin-bottom:20px; }}
    .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }}
    .kpi.inc {{ border-color:rgba(181,230,91,0.45); }}
    .kpi.rep {{ border-color:rgba(232,121,249,0.45); }}
    .kpi-lbl {{ font-size:11px; color:var(--muted); text-transform:uppercase; font-weight:700; }}
    .kpi-val {{ font-size:21px; font-weight:800; margin:4px 0; }}
    .kpi-val.warn {{ color:var(--warn); }}
    .kpi-val.accent {{ color:var(--accent); }}
    .kpi-val.rep {{ color:var(--rep); }}
    .kpi-sub {{ font-size:11.5px; color:var(--muted); }}
    section {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:18px 20px; margin-bottom:18px; }}
    h2 {{ font-size:16px; color:var(--accent); border-bottom:1px solid var(--border); padding-bottom:6px; margin-bottom:12px; }}
    h3 {{ font-size:13.5px; color:#ffffff; margin:14px 0 8px; }}
    h3.rep-h {{ color:var(--rep); }}
    ul {{ margin-left:18px; color:#e5e5e5; }}
    li {{ margin-bottom:6px; }}
    .tbl-wrap {{ overflow-x:auto; border:1px solid var(--border); border-radius:8px; background:#000; }}
    table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
    th {{ background:#141414; color:var(--accent); text-align:left; padding:8px 10px; border-bottom:1px solid var(--border); font-size:11.5px; text-transform:uppercase; }}
    th.rep-th {{ color:var(--rep); }}
    td {{ padding:8px 10px; border-bottom:1px solid rgba(255,255,255,0.06); color:#e5e5e5; }}
    tr:last-child td {{ border-bottom:none; }}
    tr.subtotal td {{ background:rgba(181,230,91,0.08); }}
    .num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
    .foot {{ text-align:center; color:var(--muted); font-size:11.5px; margin-top:12px; }}
    @media (max-width:860px) {{ .kpis {{ grid-template-columns:repeat(2,1fr); }} }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div class="eyebrow">Instituto Nacional de Bosques (INAB) · SIG / Monitoreo Climático Forestal</div>
      <h1>Ficha Climática Forestal Quincenal — {e(period)}</h1>
      <div class="meta">
        <span class="chip"><strong>Diagnóstico:</strong> {e(meta_info['diag_start'])} al {e(meta_info['diag_end'])} ({meta_info['diag_days']} días)</span>
        <span class="chip"><strong>Perspectiva:</strong> Próximos {meta_info['fcst_days']} días</span>
        <span class="chip"><strong>WRF INSIVUMEH:</strong> {e(meta_info.get('latest_wrf_run', '—'))} @ 250 m</span>
        <span class="chip"><strong>Generado:</strong> {e(meta_info['generated_gt'])}</span>
      </div>
    </div>

    <div class="kpis">
      <div class="kpi">
        <div class="kpi-lbl">Riesgo Integrado Alto/MA</div>
        <div class="kpi-val warn">{nac['amenazas']['integrado']['ha_alto']:,.0f} ha</div>
        <div class="kpi-sub">Diag.: {nac['amenazas']['integrado']['pct_alto']:.1f}% · Persp. 15d: {fnac['amenazas']['integrado']['pct_alto']:.1f}%</div>
      </div>
      <div class="kpi inc">
        <div class="kpi-lbl">Todos los Incentivos Forestales</div>
        <div class="kpi-val accent">{inc_diag_ha:,.0f} ha</div>
        <div class="kpi-sub">{inc_diag_proy:,} proyectos en riesgo · Persp.: {inc_fcst_ha:,.0f} ha</div>
      </div>
      <div class="kpi rep">
        <div class="kpi-lbl">Obligaciones de Repoblación</div>
        <div class="kpi-val rep">{rep_card_ha:,.0f} ha</div>
        <div class="kpi-sub">{rep_card_cnt:,} obligaciones vigentes</div>
      </div>
      <div class="kpi">
        <div class="kpi-lbl">Lluvia 15d y Suelo 40–100 cm</div>
        <div class="kpi-val">{nac['clima']['pp_15d_mm']} mm</div>
        <div class="kpi-sub">Humedad profunda: {nac['clima']['soil40_pct']}% · Persp.: {fnac['clima']['pp_15d_mm']} mm</div>
      </div>
    </div>

    <section>
      <h2>1. Resumen Nacional de Susceptibilidad (Diagnóstico vs. Perspectiva 15 días)</h2>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>Amenaza Forestal</th><th class="num">Diag. Ha Alto/MA</th><th class="num">% País</th><th class="num">Persp. 15d Ha Alto/MA</th><th class="num">% País</th></tr></thead>
          <tbody>{amenazas_rows_html}</tbody>
        </table>
      </div>
    </section>

    <section>
      <h2>2. Perfil de Humedad del Suelo y Comportamiento de Lluvias</h2>
      <ul>
        <li><strong>Lluvia acumulada media nacional (15 días):</strong> {nac['clima']['pp_15d_mm']} mm (días con lluvia efectiva ≥ 5 mm: {nac['clima']['pp_eff_days']} días; racha seca media CDD: {nac['clima']['cdd_15d']} días) | <strong>Perspectiva 15d:</strong> {fnac['clima']['pp_15d_mm']} mm.</li>
        <li><strong>Temperatura máxima media:</strong> {nac['clima']['tmax_c']} °C | <strong>Mínima absoluta registrada:</strong> {nac['clima']['tmin_min_c']} °C (Perspectiva Tmin abs.: {fnac['clima']['tmin_min_c']} °C).</li>
        <li><strong>Humedad profunda del suelo (WRF):</strong> {nac['clima']['soil40_pct']}% (40–100 cm) y {nac['clima']['soil100_pct']}% (100–200 cm) | <strong>Perspectiva 40–100 cm:</strong> {fnac['clima']['soil40_pct']}%.</li>
        <li><strong>Distribución territorial del perfil de humedad:</strong> Déficit profundo: <strong>{nac['perfil_suelo']['c1']:,.0f} ha</strong> | Solo superficie húmeda: <strong>{nac['perfil_suelo']['c2']:,.0f} ha</strong> | Reserva radicular adecuada: <strong>{nac['perfil_suelo']['c3']:,.0f} ha</strong> | Suelo saturado: <strong>{nac['perfil_suelo']['c4']:,.0f} ha</strong>.</li>
      </ul>
    </section>

    <section>
      <h2>3. Incentivos Forestales y Obligaciones de Repoblación Expuestos (IAF)</h2>
      <h3>3.1 Incentivos Forestales Activos (PROBOSQUE, PINPEP y PINFOR)</h3>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>Programa</th><th class="num">Proyectos Activos</th><th class="num">Área Total</th><th class="num">Diag. Proy. Alto/MA</th><th class="num">Diag. Ha Alto/MA</th><th class="num">Persp. 15d Ha Alto/MA</th></tr></thead>
          <tbody>{inc_rows_html}</tbody>
        </table>
      </div>
      <h3 class="rep-h">3.2 Obligaciones de Repoblación Forestal</h3>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th class="rep-th">Instrumento</th><th class="num rep-th">Obligaciones Vigentes</th><th class="num rep-th">Área Total</th><th class="num rep-th">Diag. Oblig. Alto/MA</th><th class="num rep-th">Diag. Ha Alto/MA</th><th class="num rep-th">Persp. 15d (Oblig. / Ha)</th></tr></thead>
          <tbody>{rep_row_html}</tbody>
        </table>
      </div>
    </section>

    <section>
      <h2>4. Regiones REDD+ — Diagnóstico Quincenal</h2>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>Región REDD+</th><th class="num">Ha Alto/MA</th><th class="num">%</th><th>Amenaza Dominante</th><th class="num">Lluvia 15d</th><th class="num">Tmax</th><th class="num">Tmin Abs</th><th class="num">Suelo 40–100</th><th class="num">ISC</th></tr></thead>
          <tbody>{redd_rows_html}</tbody>
        </table>
      </div>
    </section>

    <section>
      <h2>5. Validación Estadística Diaria LOOCV (WRF Crudo vs. WRF+DEM+ANACAFE)</h2>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>Variable</th><th class="num">Muestras (n)</th><th class="num">WRF Crudo (R² / RMSE)</th><th class="num">WRF Calibrado (R² / RMSE)</th><th class="num">PBIAS Calibrado</th></tr></thead>
          <tbody>{loocv_rows_html}</tbody>
        </table>
      </div>
    </section>

    <div class="foot">Fuente oficial: Modelo WRF de INSIVUMEH calibrado a 250 m con DEM 20 m, Red ANACAFE y Sentinel-3 OLCI · SIG-INAB</div>
  </div>
</body>
</html>
"""
    html_path = os.path.join(summary_dir, "ficha_climatica_quincenal.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(ficha_html)

    return exported_tables, [md_path, html_path]


def _score_to_label_es(score: float) -> str:
    if score >= 80.0:
        return "Muy Alta"
    if score >= 60.0:
        return "Alta"
    if score >= 40.0:
        return "Moderada"
    if score >= 20.0:
        return "Baja"
    return "Muy Baja"


def _round_coords_geojson(coords, ndigits: int = 6):
    if isinstance(coords, (list, tuple)):
        if coords and isinstance(coords[0], (int, float)):
            return [round(float(coords[0]), ndigits), round(float(coords[1]), ndigits)]
        return [_round_coords_geojson(c, ndigits) for c in coords]
    return coords


def _ring_area_deg2(ring) -> float:
    if not ring or len(ring) < 4:
        return 0.0
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _strip_sliver_holes(geom_dict: dict, min_hole_area_deg2: float = 1e-6) -> dict:
    """Elimina agujeros microscópicos (slivers de costura de punto flotante < ~1.2 ha)."""
    gtype = geom_dict.get("type")
    coords = geom_dict.get("coordinates")
    if gtype == "Polygon" and coords:
        outer = coords[0]
        holes = [h for h in coords[1:] if _ring_area_deg2(h) >= min_hole_area_deg2]
        return {"type": "Polygon", "coordinates": [outer] + holes}
    if gtype == "MultiPolygon" and coords:
        parts = []
        for poly in coords:
            if not poly:
                continue
            outer = poly[0]
            holes = [h for h in poly[1:] if _ring_area_deg2(h) >= min_hole_area_deg2]
            parts.append([outer] + holes)
        if len(parts) == 1:
            return {"type": "Polygon", "coordinates": parts[0]}
        return {"type": "MultiPolygon", "coordinates": parts}
    return geom_dict


def _dissolve_and_clean_geometries(geom_list: list) -> dict:
    """
    Disuelve limpiamente polígonos divididos por subregión (p. ej. Cobán, Purulhá)
    sin dejar líneas internas ni slivers, validando topología (Shapely u OGR).
    """
    if len(geom_list) == 1:
        g = _strip_sliver_holes(geom_list[0])
        return {"type": g["type"], "coordinates": _round_coords_geojson(g["coordinates"], 6)}

    # 1. Intentar con Shapely (entorno GitHub Actions)
    try:
        from shapely.geometry import shape, mapping
        from shapely.ops import unary_union

        shps = []
        for gd in geom_list:
            s = shape(gd)
            if not s.is_valid:
                s = s.buffer(0)
            shps.append(s)
        merged = unary_union(shps)
        if not merged.is_valid:
            merged = merged.buffer(0)
        g = _strip_sliver_holes(mapping(merged))
        return {"type": g["type"], "coordinates": _round_coords_geojson(g["coordinates"], 6)}
    except ImportError:
        pass

    # 2. Respaldo con GDAL/OGR (entorno ArcGIS Pro local)
    try:
        from osgeo import ogr

        merged = None
        for gd in geom_list:
            og = ogr.CreateGeometryFromJson(json.dumps(gd))
            if og is None:
                continue
            if not og.IsValid():
                og = og.MakeValid()
            merged = og if merged is None else merged.Union(og)
        if merged is not None:
            if not merged.IsValid():
                merged = merged.MakeValid()
            g = _strip_sliver_holes(json.loads(merged.ExportToJson()))
            return {"type": g["type"], "coordinates": _round_coords_geojson(g["coordinates"], 6)}
    except ImportError:
        pass

    # 3. Último recurso si no hay librerías geométricas
    parts = []
    for gd in geom_list:
        if gd["type"] == "Polygon":
            parts.append(gd["coordinates"])
        elif gd["type"] == "MultiPolygon":
            parts.extend(gd["coordinates"])
    g = _strip_sliver_holes({"type": "MultiPolygon", "coordinates": parts})
    return {"type": g["type"], "coordinates": _round_coords_geojson(g["coordinates"], 6)}


def export_portal_municipios_geojson_and_xml(diag_stats: dict, fcst_stats: dict, meta_info: dict, out_dir: str) -> list:
    """
    Genera la capa vectorial oficial lista para publicar en ArcGIS Enterprise Portal:
      - municipios_susceptibilidad_WRF.geojson (343 polígonos oficiales Municipio × Subregión INAB:
        340 municipios preservando las 3 subregiones de Cobán y 2 de Purulhá con geometría exacta)
      - municipios_susceptibilidad_WRF.geojson.xml (metadatos estándar ArcGIS / ISO 19139 listos para importar)
    """
    os.makedirs(out_dir, exist_ok=True)
    def _zkey(m: dict) -> str:
        if m.get("id_zona"):
            return str(m["id_zona"]).strip().upper().replace("_", "-") if "_" not in str(m["id_zona"]) else str(m["id_zona"]).strip()
        return f"{int(m['codigo'])}_{str(m.get('codsubreg') or '').strip().upper().replace('_', '-')}"

    diag_by_zone = {_zkey(m): m for m in (diag_stats.get("municipios") or [])}
    fcst_by_zone = {_zkey(m): m for m in (fcst_stats.get("municipios") or [])}
    if not diag_by_zone:
        return []

    # Descargar geometrías oficiales exactas de Municipios_SubregionesINAB en WGS84 (EPSG:4326)
    # SIN maxAllowableOffset para evitar auto-intersecciones y traslapes artificiales entre subregiones
    feats_raw = []
    offset = 0
    while True:
        r = requests.get(
            f"{BASE_INAB}/Municipios_SubregionesINAB/FeatureServer/0/query",
            params={
                "where": "1=1",
                "outFields": "codigo,municipio,codreg,codsubreg",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultOffset": str(offset),
                "resultRecordCount": "500",
                "f": "geojson",
            },
            timeout=90,
        )
        r.raise_for_status()
        batch = r.json().get("features") or []
        feats_raw.extend(batch)
        if len(batch) < 500:
            break
        offset += len(batch)

    dom_es = {"sequia": "Sequía", "incendios": "Incendios", "deslizamientos": "Deslizamientos", "heladas": "Heladas"}
    soil_lbls = {
        "c1": "Déficit profundo",
        "c2": "Solo superficie húmeda",
        "c3": "Reserva radicular adecuada",
        "c4": "Suelo saturado",
    }

    # Preservar cada unidad oficial Municipio × Subregión INAB (343 polígonos: Cobán en 3, Purulhá en 2)
    raw_geoms_by_zone = {}
    for ft in feats_raw:
        p = ft.get("properties") or {}
        cod = int(p.get("codigo") or 0)
        subreg = str(p.get("codsubreg") or "").strip().upper().replace("_", "-")
        zkey = f"{cod}_{subreg}"
        g = ft.get("geometry")
        if zkey not in diag_by_zone or not g:
            continue
        raw_geoms_by_zone.setdefault(zkey, []).append(g)

    geoms_by_zone = {zkey: _dissolve_and_clean_geometries(glist) for zkey, glist in raw_geoms_by_zone.items()}

    out_features = []
    for zkey in sorted(geoms_by_zone.keys(), key=lambda k: (int(k.split("_")[0]), k)):
        geom = geoms_by_zone[zkey]
        m = diag_by_zone[zkey]
        fm = fcst_by_zone.get(zkey) or m
        cod = int(m["codigo"])
        am = m["amenazas"]
        fam = fm["amenazas"]
        cl = m["clima"]
        fcl = fm["clima"]
        ps = m["perfil_suelo"]
        pt = m["patrimonio"]

        ps_dom_k = max(("c1", "c2", "c3", "c4"), key=lambda k: float(ps.get(k) or 0.0))
        pat_ha_alto = round(
            pt["PINPEP"]["integrado"]["ha_alto"]
            + pt["PROBOSQUE"]["integrado"]["ha_alto"]
            + pt["PINFOR"]["integrado"]["ha_alto"]
            + pt["REPOBLACION"]["integrado"]["ha_alto"],
            2,
        )
        pat_proy_alto = int(
            pt["PINPEP"]["integrado"]["proy_alto"]
            + pt["PROBOSQUE"]["integrado"]["proy_alto"]
            + pt["PINFOR"]["integrado"]["proy_alto"]
            + pt["REPOBLACION"]["integrado"]["proy_alto"]
        )

        props = {
            "id_zona": zkey,
            "codigo": cod,
            "municipio": m["municipio"],
            "cod_dep": int(m["cod_dep"]),
            "depto": m["depto"],
            "region_inab": INAB_REGION_NAMES.get(m["codreg"], m["codreg"]),
            "codreg": m["codreg"],
            "subregion_inab": m["codsubreg"],
            "region_redd": m["redd_nombre"],
            "ha_total": round(float(m["ha_total"]), 2),
            "periodo_id": meta_info.get("period_id", ""),
            "periodo_etiqueta": meta_info.get("period_label", ""),
            "amenaza_dominante": dom_es.get(m["amenaza_dominante"], m["amenaza_dominante"]),
            # Diagnóstico 15 días — 5 Amenazas
            "iaf_score": am["integrado"]["score"],
            "iaf_nivel": _score_to_label_es(am["integrado"]["score"]),
            "iaf_ha_alto": am["integrado"]["ha_alto"],
            "iaf_pct_alto": am["integrado"]["pct_alto"],
            "inc_score": am["incendios"]["score"],
            "inc_nivel": _score_to_label_es(am["incendios"]["score"]),
            "inc_ha_alto": am["incendios"]["ha_alto"],
            "inc_pct_alto": am["incendios"]["pct_alto"],
            "seq_score": am["sequia"]["score"],
            "seq_nivel": _score_to_label_es(am["sequia"]["score"]),
            "seq_ha_alto": am["sequia"]["ha_alto"],
            "seq_pct_alto": am["sequia"]["pct_alto"],
            "des_score": am["deslizamientos"]["score"],
            "des_nivel": _score_to_label_es(am["deslizamientos"]["score"]),
            "des_ha_alto": am["deslizamientos"]["ha_alto"],
            "des_pct_alto": am["deslizamientos"]["pct_alto"],
            "hel_score": am["heladas"]["score"],
            "hel_nivel": _score_to_label_es(am["heladas"]["score"]),
            "hel_ha_alto": am["heladas"]["ha_alto"],
            "hel_pct_alto": am["heladas"]["pct_alto"],
            # Clima y Perfil de Humedad de Suelo (Boletín Plantaciones)
            "pp_15d_mm": cl["pp_15d_mm"],
            "pp_eff_days": cl["pp_eff_days"],
            "cdd_15d": cl["cdd_15d"],
            "tmax_c": cl["tmax_c"],
            "tmin_min_c": cl["tmin_min_c"],
            "soil40_pct": cl["soil40_pct"],
            "soil100_pct": cl["soil100_pct"],
            "isc_score": cl["isc"],
            "perfil_suelo_dom": soil_lbls[ps_dom_k],
            "suelo_deficit_ha": ps["c1"],
            "suelo_solo_sup_ha": ps["c2"],
            "suelo_adecuado_ha": ps["c3"],
            "suelo_saturado_ha": ps["c4"],
            # Patrimonio Forestal Activo expuesto (CERO PII)
            "pinpep_ha_alto": pt["PINPEP"]["integrado"]["ha_alto"],
            "pinpep_proy_alto": pt["PINPEP"]["integrado"]["proy_alto"],
            "probosque_ha_alto": pt["PROBOSQUE"]["integrado"]["ha_alto"],
            "probosque_proy_alto": pt["PROBOSQUE"]["integrado"]["proy_alto"],
            "pinfor_ha_alto": pt["PINFOR"]["integrado"]["ha_alto"],
            "pinfor_proy_alto": pt["PINFOR"]["integrado"]["proy_alto"],
            "repob_ha_alto": pt["REPOBLACION"]["integrado"]["ha_alto"],
            "repob_proy_alto": pt["REPOBLACION"]["integrado"]["proy_alto"],
            "patrimonio_ha_alto": pat_ha_alto,
            "patrimonio_proy_alto": pat_proy_alto,
            # Perspectiva Próximos 15 Días (Pronóstico Oficial WRF)
            "fcst_iaf_score": fam["integrado"]["score"],
            "fcst_iaf_nivel": _score_to_label_es(fam["integrado"]["score"]),
            "fcst_iaf_ha_alto": fam["integrado"]["ha_alto"],
            "fcst_iaf_pct_alto": fam["integrado"]["pct_alto"],
            "fcst_inc_ha_alto": fam["incendios"]["ha_alto"],
            "fcst_seq_ha_alto": fam["sequia"]["ha_alto"],
            "fcst_pp_15d_mm": fcl["pp_15d_mm"],
        }
        out_features.append({"type": "Feature", "geometry": geom, "properties": props})

    gj_path = os.path.join(out_dir, "municipios_susceptibilidad_WRF.geojson")
    with open(gj_path, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "name": "municipios_susceptibilidad_WRF", "features": out_features}, fh, ensure_ascii=False, separators=(",", ":"))

    # Generar XML de metadatos estándar ArcGIS / ISO 19115 listo para importar en Portal / ArcGIS Pro
    period_lbl = meta_info.get("period_label", "")
    diag_rng = f"{meta_info.get('diag_start', '')} al {meta_info.get('diag_end', '')}"
    gen_ymd = datetime.datetime.now(GT_TZ).strftime("%Y%m%d")
    loocv_txt = json.dumps(meta_info.get("loocv") or {}, ensure_ascii=False)
    xml_title = _sax.escape(f"Susceptibilidad Climática Forestal Municipal (WRF INSIVUMEH 250 m) — {period_lbl}")
    xml_purp = _sax.escape(
        "Cuantificar quincenalmente las hectáreas en riesgo (Muy Bajo a Muy Alto) por Incendios Forestales (CONAFOR SPPIF), "
        "Sequía (CDI-WRF), Deslizamientos, Heladas e Índice Integrado Multi-Amenaza (IAF), así como el perfil de humedad del suelo "
        "y la exposición de incentivos PINPEP, PROBOSQUE, PINFOR y Obligaciones de Repoblación en las 343 unidades administrativas "
        "Municipio × Subregión INAB (340 municipios, preservando la división subregional de Cobán y Purulhá)."
    )
    xml_abs = _sax.escape(
        f"Capa oficial del Sistema de Monitoreo Climático Forestal (AstrOnium — INAB) correspondiente al periodo {period_lbl} "
        f"(ventana diagnóstico: {diag_rng}; perspectiva oficial WRF: próximos 15 días). Elaborada mediante downscaling topoclimático "
        f"de WRF INSIVUMEH (4 km a 250 m con DEM_Guatemala_20m), calibración diaria residual con ~189 estaciones in situ "
        f"(Red ANACAFE + Red Privada REDMET ICC depuradas bajo estándar OMM-488 con consenso espacial Buddy Check), fusión "
        f"multiplicativa CHIRPS v3.0 en zonas sin cobertura de estaciones, verdor vegetal Copernicus Sentinel-3 OLCI (250 m) y "
        f"memoria hídrica SPEI-3. Cero datos personales (PII) ni registros crudos privados."
    )
    xml_credit = _sax.escape(
        "Instituto Nacional de Bosques (INAB — Departamento de SIG), INSIVUMEH (Modelo WRF oficial), Red ANACAFE, "
        "Red Privada REDMET ICC (uso exclusivo para calibración), UCSB CHC (CHIRPS v3.0), Copernicus Sentinel-3 OLCI / ERA5-Land."
    )
    xml_lineage = _sax.escape(
        f"Pipeline automatizado scripts/update_insivumeh_susceptibilidad.py (corrida WRF: {meta_info.get('latest_wrf_run', '')}). "
        f"Control de calidad OMM-488 (Nivel 1 hardware + Nivel 2 Buddy Check para preservar eventos extremos). "
        f"Validación LOOCV de la quincena: {loocv_txt}. Superficies normalizadas al catastro municipal oficial INAB en hectáreas GTM."
    )
    xml_use = _sax.escape(
        "Uso institucional, técnico y académico con atribución obligatoria al INAB e INSIVUMEH. Producto de apoyo al sector forestal; "
        "las alertas oficiales nacionales de meteorología y protección civil corresponden a INSIVUMEH y CONRED."
    )
    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<metadata xml:lang="es">
  <Esri>
    <CreaDate>{gen_ymd}</CreaDate>
    <ModDate>{gen_ymd}</ModDate>
    <ArcGISFormat>1.0</ArcGISFormat>
    <ArcGISProfile>ISO19139</ArcGISProfile>
  </Esri>
  <mdLang>
    <languageCode value="spa"/>
    <countryCode value="GTM"/>
  </mdLang>
  <mdChar>
    <CharSetCd value="004"/>
  </mdChar>
  <mdHrLv>
    <ScopeCd value="005"/>
  </mdHrLv>
  <mdHrLvName>dataset</mdHrLvName>
  <mdContact>
    <rpIndName>Departamento de Sistemas de Información Geográfica (SIG-INAB)</rpIndName>
    <rpOrgName>Instituto Nacional de Bosques (INAB)</rpOrgName>
    <rpPosName>Monitoreo Climático Forestal</rpPosName>
    <role>
      <RoleCd value="007"/>
    </role>
  </mdContact>
  <mdDateSt>{gen_ymd}</mdDateSt>
  <dataIdInfo>
    <idCitation>
      <resTitle>{xml_title}</resTitle>
      <date><pubDate>{datetime.datetime.now(GT_TZ).strftime('%Y-%m-%d')}T00:00:00</pubDate></date>
    </idCitation>
    <idPurp>{xml_purp}</idPurp>
    <idAbs>{xml_abs}</idAbs>
    <idCredit>{xml_credit}</idCredit>
    <dataLang>
      <languageCode value="spa"/>
      <countryCode value="GTM"/>
    </dataLang>
    <dataChar>
      <CharSetCd value="004"/>
    </dataChar>
    <tpCat>
      <TopicCatCd value="004"/>
    </tpCat>
    <tpCat>
      <TopicCatCd value="007"/>
    </tpCat>
    <searchKeys>
      <keyword>INAB</keyword>
      <keyword>INSIVUMEH</keyword>
      <keyword>WRF</keyword>
      <keyword>Susceptibilidad Forestal</keyword>
      <keyword>Incendios Forestales SPPIF</keyword>
      <keyword>Sequía CDI</keyword>
      <keyword>Deslizamientos</keyword>
      <keyword>Heladas</keyword>
      <keyword>PINPEP</keyword>
      <keyword>PROBOSQUE</keyword>
      <keyword>REDD+</keyword>
      <keyword>Guatemala</keyword>
    </searchKeys>
    <resConst>
      <Consts><useLimit>{xml_use}</useLimit></Consts>
    </resConst>
    <dataExt>
      <geoEle>
        <GeoBndBox esriExtentType="search">
          <westBL>-92.30</westBL>
          <eastBL>-88.15</eastBL>
          <northBL>17.85</northBL>
          <southBL>13.70</southBL>
        </GeoBndBox>
      </geoEle>
    </dataExt>
  </dataIdInfo>
  <dqInfo>
    <dqScope>
      <scpLvl><ScopeCd value="005"/></scpLvl>
    </dqScope>
    <dataLineage>
      <statement>{xml_lineage}</statement>
    </dataLineage>
  </dqInfo>
</metadata>
"""
    xml_path = os.path.join(out_dir, "municipios_susceptibilidad_WRF.geojson.xml")
    with open(xml_path, "w", encoding="utf-8") as fh:
        fh.write(xml_content)

    print(f"✓ Capa Portal lista: {gj_path} ({len(out_features)} unidades Municipio×Subregión, {os.path.getsize(gj_path)/1024:.1f} KB) + XML ArcGIS/ISO.", flush=True)
    return [gj_path, xml_path]


# ── SINCRONIZACIÓN AUTOMÁTICA CLOUD-TO-CLOUD CON ARCGIS ENTERPRISE PORTAL ────
PORTAL_BASE = "https://sig.inab.gob.gt/portal"
PORTAL_SERVICES = {
    "susceptibilidad": f"{BASE_INAB}/Susceptibilidad_Climatica_Forestal_WRF/FeatureServer/0",
    "incentivos": f"{BASE_INAB}/estadisticas_incentivos_programas/FeatureServer/0",
    "ecosistemas": f"{BASE_INAB}/estadisticas_ecosistemas/FeatureServer/0",
}


def _portal_generate_token(username: str, password: str) -> str:
    """Obtiene token efímero (60 min) de ArcGIS Enterprise Portal sin registrar credenciales."""
    resp = requests.post(
        f"{PORTAL_BASE}/sharing/rest/generateToken",
        data={
            "username": username,
            "password": password,
            "client": "referer",
            "referer": PORTAL_BASE,
            "expiration": "60",
            "f": "json",
        },
        headers={"Referer": PORTAL_BASE},
        timeout=30,
    )
    resp.raise_for_status()
    doc = resp.json()
    if "error" in doc or not doc.get("token"):
        err = doc.get("error") or {}
        raise RuntimeError(f"Error generando token Portal (code={err.get('code')}): {err.get('message', 'sin detalle')}")
    return str(doc["token"])


def _portal_fetch_oid_map(layer_url: str, key_field: str, token: str) -> dict:
    """Consulta pares (key_field -> objectid) del FeatureServer alojado."""
    oid_map = {}
    offset = 0
    while True:
        r = requests.get(
            f"{layer_url}/query",
            params={
                "where": "1=1",
                "outFields": f"objectid,{key_field}",
                "returnGeometry": "false",
                "resultOffset": str(offset),
                "resultRecordCount": "1000",
                "f": "json",
                "token": token,
            },
            headers={"Referer": PORTAL_BASE},
            timeout=60,
        )
        r.raise_for_status()
        doc = r.json()
        if "error" in doc:
            raise RuntimeError(f"Error consultando {layer_url}: {doc['error']}")
        batch = doc.get("features") or []
        for ft in batch:
            attrs = ft.get("attributes") or {}
            oid = attrs.get("objectid") if "objectid" in attrs else attrs.get("OBJECTID")
            kval = attrs.get(key_field)
            if oid is not None and kval is not None:
                oid_map[str(kval).strip()] = int(oid)
        if len(batch) < 1000:
            break
        offset += len(batch)
    return oid_map


def _portal_batch_update_attributes(layer_url: str, updates: list, token: str, batch_size: int = 100) -> tuple:
    """Actualiza solo atributos (sin tocar geometría ni OIDs) vía REST /updateFeatures."""
    ok_n = 0
    err_samples = []
    for i in range(0, len(updates), batch_size):
        chunk = updates[i : i + batch_size]
        r = requests.post(
            f"{layer_url}/updateFeatures",
            data={
                "features": json.dumps(chunk, ensure_ascii=False),
                "rollbackOnFailure": "false",
                "f": "json",
                "token": token,
            },
            headers={"Referer": PORTAL_BASE},
            timeout=90,
        )
        r.raise_for_status()
        doc = r.json()
        if "error" in doc:
            raise RuntimeError(f"REST updateFeatures error en {layer_url}: {doc['error']}")
        for ur in doc.get("updateResults") or []:
            if ur.get("success"):
                ok_n += 1
            elif len(err_samples) < 3:
                err_samples.append(ur.get("error"))
    return ok_n, err_samples


def sync_portal_hosted_layers(geojson_path: str, prog_csv_path: str, eco_csv_path: str) -> dict:
    """
    Sincroniza quincenalmente los atributos de los 3 FeatureServers alojados en sig.inab.gob.gt/portal:
      1. Susceptibilidad_Climatica_Forestal_WRF (343 unidades por id_zona, geometría intacta)
      2. estadisticas_incentivos_programas (4 programas por programa)
      3. estadisticas_ecosistemas (4 ecosistemas por id)
    Requiere variables de entorno ARCGIS_PORTAL_USER y ARCGIS_PORTAL_PASSWORD (GitHub Secrets).
    """
    user = os.environ.get("ARCGIS_PORTAL_USER", "").strip()
    pwd = os.environ.get("ARCGIS_PORTAL_PASSWORD", "").strip()
    if not user or not pwd:
        print("  Info Portal: ARCGIS_PORTAL_USER / ARCGIS_PORTAL_PASSWORD no configurados; se omite sincronización automática.", flush=True)
        return {"skipped": True}

    print("Sincronizando 3 servicios alojados en ArcGIS Enterprise Portal (sig.inab.gob.gt)...", flush=True)
    token = _portal_generate_token(user, pwd)
    summary = {}

    # 1. Capa vectorial de 343 unidades (Susceptibilidad_Climatica_Forestal_WRF)
    if geojson_path and os.path.exists(geojson_path):
        url_sus = PORTAL_SERVICES["susceptibilidad"]
        oid_map = _portal_fetch_oid_map(url_sus, "id_zona", token)
        with open(geojson_path, "r", encoding="utf-8") as fh:
            gj = json.load(fh)
        updates = []
        for ft in gj.get("features") or []:
            props = dict(ft.get("properties") or {})
            zkey = str(props.get("id_zona") or "").strip()
            oid = oid_map.get(zkey)
            if oid is None:
                continue
            props["objectid"] = oid
            updates.append({"attributes": props})
        ok_n, errs = _portal_batch_update_attributes(url_sus, updates, token, batch_size=100)
        summary["susceptibilidad"] = {"updated": ok_n, "total": len(updates), "errors": errs}
        print(f"  ✓ Portal Susceptibilidad_Climatica_Forestal_WRF: {ok_n}/{len(updates)} registros actualizados.", flush=True)
        if errs:
            print(f"    Avisos actualización susceptibilidad: {errs}", flush=True)

    # 2. Tabla estadisticas_incentivos_programas (4 filas)
    if prog_csv_path and os.path.exists(prog_csv_path):
        url_inc = PORTAL_SERVICES["incentivos"]
        oid_map = _portal_fetch_oid_map(url_inc, "programa", token)
        int_cols = {"proyectos_activos", "iaf_proy_alto"}
        flt_cols = {"ha_total", "iaf_ha_alto", "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto"}
        updates = []
        with open(prog_csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                prog = str(row.get("programa") or "").strip()
                oid = oid_map.get(prog)
                if oid is None:
                    continue
                attrs = {"objectid": oid, "programa": prog}
                for k in int_cols:
                    if k in row and row[k] != "":
                        attrs[k] = int(float(row[k]))
                for k in flt_cols:
                    if k in row and row[k] != "":
                        attrs[k] = float(row[k])
                updates.append({"attributes": attrs})
        ok_n, errs = _portal_batch_update_attributes(url_inc, updates, token, batch_size=50)
        summary["incentivos"] = {"updated": ok_n, "total": len(updates), "errors": errs}
        print(f"  ✓ Portal estadisticas_incentivos_programas: {ok_n}/{len(updates)} filas actualizadas.", flush=True)
        if errs:
            print(f"    Avisos actualización incentivos: {errs}", flush=True)

    # 3. Tabla estadisticas_ecosistemas (4 filas)
    if eco_csv_path and os.path.exists(eco_csv_path):
        url_eco = PORTAL_SERVICES["ecosistemas"]
        oid_map = _portal_fetch_oid_map(url_eco, "id", token)
        flt_cols = {"ha_total", "iaf_ha_alto", "iaf_pct_alto", "incendios_ha_alto", "sequia_ha_alto", "deslizamientos_ha_alto", "heladas_ha_alto"}
        updates = []
        with open(eco_csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                eid = str(row.get("id") or "").strip()
                oid = oid_map.get(eid)
                if oid is None:
                    continue
                attrs = {"objectid": oid, "id": int(eid), "tipoecosistema": str(row.get("tipoecosistema") or "").strip()}
                for k in flt_cols:
                    if k in row and row[k] != "":
                        attrs[k] = float(row[k])
                updates.append({"attributes": attrs})
        ok_n, errs = _portal_batch_update_attributes(url_eco, updates, token, batch_size=50)
        summary["ecosistemas"] = {"updated": ok_n, "total": len(updates), "errors": errs}
        print(f"  ✓ Portal estadisticas_ecosistemas: {ok_n}/{len(updates)} filas actualizadas.", flush=True)
        if errs:
            print(f"    Avisos actualización ecosistemas: {errs}", flush=True)

    return summary


# ── FUNCIÓN PRINCIPAL ────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Pipeline Quincenal de Susceptibilidad WRF INSIVUMEH — SIG-INAB")
    parser.add_argument("--max-days", type=int, default=15, help="Días de ventana de diagnóstico WRF (default 15)")
    parser.add_argument("--skip-upload", action="store_true", help="No subir a ownCloud PRODUCTOS_BOLETIN (solo pruebas)")
    parser.add_argument("--skip-gtm", action="store_true", help="Omitir réplicas GTM para prueba rápida")
    args = parser.parse_args()

    t_start = time.monotonic()
    now_gt = datetime.datetime.now(GT_TZ)
    quincena = "Q1" if now_gt.day <= 15 else "Q2"
    period_id = f"{now_gt.strftime('%Y-%m')}_{quincena}"
    period_label = f"{MESES_ES[now_gt.month]} {now_gt.year} ({'1.ª Quincena' if quincena == 'Q1' else '2.ª Quincena'})"
    print(f"=== PIPELINE QUINCENAL SUSCEPTIBILIDAD WRF INSIVUMEH [{period_id}] ===", flush=True)

    # 1. Conectar a ownCloud raíz CLIMA
    clima_base, clima_auth = resolve_clima_connection()
    if not clima_base or not clima_auth:
        raise RuntimeError("No se encontró configuración OWNCLOUD_CLIMA_CONFIG / OWNCLOUD_CLIMA_TOKEN.")
    print("✓ Conexión WebDAV CLIMA resuelta.", flush=True)

    # 2. Cargar malla maestra DEM 20m @ 250m y máscaras oficiales INAB 250m
    dem_npz = np.load(os.path.join(REPO_ROOT, "data", "dem", "dem_guatemala_20m_grid.npz"))
    dem_m = dem_npz["dem_m_i16"].astype(np.float32)
    slope_deg = dem_npz["slope_x10_u16"].astype(np.float32) / 10.0
    lats_1d = dem_npz["lats_1d"].astype(np.float32)
    lons_1d = dem_npz["lons_1d"].astype(np.float32)
    dem_smooth_4km = gaussian_filter(dem_m, sigma=8.0).astype(np.float32)  # ~4 km efectivo (16 px)

    mask_npz = np.load(os.path.join(REPO_ROOT, "data", "metadata", "gt_muni_eco_masks_250m.npz"))
    zone_id_u16 = mask_npz["zone_id_u16"] if "zone_id_u16" in mask_npz else mask_npz["muni_code_u16"]
    eco_id_u8 = mask_npz["eco_id_u8"]
    gt_mask = zone_id_u16 > 0
    zone_catalog = json.loads(str(mask_npz["zone_meta_json"])) if "zone_meta_json" in mask_npz else json.loads(str(mask_npz["muni_meta_json"]))
    eco_catalog = json.loads(str(mask_npz["eco_meta_json"]))
    with open(os.path.join(REPO_ROOT, "data", "metadata", "gt_deptos_outline.json"), "r", encoding="utf-8") as fh:
        outline_doc = json.load(fh)
    print(f"✓ Malla maestra 250 m cargada: {dem_m.shape} | {len(zone_catalog)} unidades Municipio×Subregión | {len(eco_catalog)} ecosistemas.", flush=True)

    # 3. Cargar NDVI Sentinel-3 OLCI (reesampleado bilinealmente a 250 m) y SPEI-3 (memoria multimes)
    ndvi_250m = decode_u16_png_to_master(
        os.path.join(REPO_ROOT, "layers", "diario", "ndvi_u16.png"), 0.0, 1.0, lats_1d, lons_1d
    )
    if ndvi_250m is None:
        print("  Aviso: layers/diario/ndvi_u16.png ausente; usando valor neutral 0.58.", flush=True)
        ndvi_250m = np.full(dem_m.shape, 0.58, dtype=np.float32)
    else:
        print(f"✓ NDVI Copernicus Sentinel-3 OLCI reesampleado a 250 m ({ndvi_250m.shape}).", flush=True)

    spei3_250m = decode_u16_png_to_master(
        os.path.join(REPO_ROOT, "layers", "climatologia", "spei3_u16.png"), -3.5, 3.5, lats_1d, lons_1d
    )
    if spei3_250m is None:
        spei3_250m = np.zeros(dem_m.shape, dtype=np.float32)
    else:
        print("✓ Memoria hídrica SPEI-3 reesampleada a 250 m.", flush=True)

    # 4. Directorios temporales de trabajo y caché
    cache_dir = os.path.join(REPO_ROOT, ".cache", "wrf_boletin")
    os.makedirs(cache_dir, exist_ok=True)
    boletin_local = os.path.join(cache_dir, "out", period_id)
    dir_rasters = os.path.join(boletin_local, "01_RASTERS_250M")
    dir_tables = os.path.join(boletin_local, "02_TABLAS_ESTADISTICAS")
    dir_charts = os.path.join(boletin_local, "03_GRAFICOS_PNG")
    dir_maps = os.path.join(boletin_local, "04_MAPAS_BOLETIN")
    dir_summary = os.path.join(boletin_local, "05_RESUMEN_CLIMATICO")

    # 5. Cargar ANACAFE y descargar WRF Diagnóstico (15d) + Perspectiva (15d)
    anacafe_by_date = load_anacafe_daily_records(clima_base, clima_auth, cache_dir)
    diag_wx = fetch_wrf_diagnostic_window(
        clima_base, clima_auth, cache_dir, lats_1d, lons_1d, dem_m, dem_smooth_4km, anacafe_by_date, max_days=args.max_days
    )
    diag_wx["pp_15d"], chirps_audit = apply_chirps_v3_bias_merging(
        diag_wx["pp_15d"],
        diag_wx.get("pp_by_date") or {},
        anacafe_by_date,
        diag_wx["dates_used"],
        lats_1d,
        lons_1d,
        gt_mask,
        cache_dir,
    )
    diag_wx.pop("pp_by_date", None)
    fcst_wx = fetch_wrf_forecast_15d(
        clima_base, clima_auth, cache_dir, lats_1d, lons_1d, dem_m, dem_smooth_4km, diag_wx["soil40_last"], diag_wx["soil100_last"]
    )

    # 6. Calcular las 5 Amenazas Oficiales + Perfil de Humedad (Diagnóstico y Perspectiva)
    doy = now_gt.timetuple().tm_yday
    et0_engine = (
        f"FAO-56 Penman-Monteith (climate_indices v{CLIMATE_INDICES_VERSION}, Tmax/Tmin/RH/Viento 10m/DEM 20m)"
        if HAS_CLIMATE_INDICES
        else "FAO-56 Penman-Monteith (NumPy exacto, Tmax/Tmin/RH/Viento 10m/DEM 20m)"
    )
    print(f"Calculando las 5 amenazas oficiales (Diagnóstico y Perspectiva 15d · ET0: {et0_engine})...", flush=True)
    diag_res = compute_five_threats(diag_wx, ndvi_250m, spei3_250m, slope_deg, eco_id_u8, gt_mask, lats_1d, doy, dem_m=dem_m)
    fcst_res = compute_five_threats(fcst_wx, ndvi_250m, spei3_250m, slope_deg, eco_id_u8, gt_mask, lats_1d, (doy + 15) % 365 + 1, dem_m=dem_m)

    # 7. Descargar patrimonio forestal (Incentivos + Repoblación — CERO PII) y calcular estadísticas
    patrimony_records = fetch_patrimony_centroids()
    print("Calculando estadísticas zonales exactas (343 unidades Municipio×Subregión, 22 deptos, INAB, REDD+, ecosistemas, incentivos)...", flush=True)
    diag_stats = compute_all_statistics(diag_res, diag_wx, zone_id_u16, eco_id_u8, zone_catalog, eco_catalog, patrimony_records, lats_1d, lons_1d)
    fcst_stats = compute_all_statistics(fcst_res, fcst_wx, zone_id_u16, eco_id_u8, zone_catalog, eco_catalog, patrimony_records, lats_1d, lons_1d)

    # 8. Exportar PNGs ligeros Web Mercator para GitHub Pages (susceptibilidad.html)
    web_diag_dir = os.path.join(REPO_ROOT, "layers", "susceptibilidad", "diagnostico")
    web_fcst_dir = os.path.join(REPO_ROOT, "layers", "susceptibilidad", "perspectiva")
    for k in ("integrado", "incendios", "sequia", "deslizamientos", "heladas", "isc", "perfil_humedad"):
        pal = FROST_RGBA if k == "heladas" else (SOIL_PROFILE_RGBA if k == "perfil_humedad" else RISK_RGBA)
        export_web_mercator_class_png(diag_res["classes"][k], pal, os.path.join(web_diag_dir, f"{k}.png"))
    for k in ("integrado", "incendios", "sequia", "deslizamientos", "heladas", "perfil_humedad"):
        pal = FROST_RGBA if k == "heladas" else (SOIL_PROFILE_RGBA if k == "perfil_humedad" else RISK_RGBA)
        export_web_mercator_class_png(fcst_res["classes"][k], pal, os.path.join(web_fcst_dir, f"{k}.png"))
    print("✓ Capas web PNG (Web Mercator 720x720) generadas en layers/susceptibilidad/.", flush=True)

    # 9. Guardar JSON maestro compacto para susceptibilidad.html
    meta_info = {
        "period_id": period_id,
        "period_label": period_label,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_gt": now_gt.strftime("%d/%m/%Y %H:%M (Hora Guatemala)"),
        "diag_start": diag_wx["dates_used"][0],
        "diag_end": diag_wx["dates_used"][-1],
        "diag_days": diag_wx["n_days"],
        "fcst_days": fcst_wx["n_days"],
        "latest_wrf_run": diag_wx["latest_run"],
        "soil_source": diag_wx["soil_source"],
        "ndvi_source": "Copernicus Sentinel-3 OLCI 300 m → reesampleado a 250 m",
        "dem_source": "DEM Guatemala 20 m (INAB/IGN) @ 250 m/píxel",
        "fire_model": "Adaptación CONAFOR México (SPPIF: ISC + p_incendios_exp INSIVUMEH + viento + combustible)",
        "et0_model": et0_engine,
        "loocv": diag_wx["loocv"],
        "chirps_audit": chirps_audit,
    }
    web_json_path = os.path.join(REPO_ROOT, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    os.makedirs(os.path.dirname(web_json_path), exist_ok=True)

    def _compact_web_block(st: dict) -> dict:
        return {
            "nacional": st["nacional"],
            "patrimonio_programas": st["patrimonio_programas"],
            "regiones_redd": st["regiones_redd"],
            "ecosistemas": st["ecosistemas"],
            "municipios": st["municipios"],
        }

    web_doc = {
        "meta": meta_info,
        "diagnostico": _compact_web_block(diag_stats),
        "perspectiva": _compact_web_block(fcst_stats),
    }
    with open(web_json_path, "w", encoding="utf-8") as fh:
        json.dump(web_doc, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"✓ JSON maestro guardado: {web_json_path} ({os.path.getsize(web_json_path)/1024:.1f} KB)", flush=True)

    # 10. Exportar GeoTIFFs 250 m (EPSG:4326 + GTM) para ownCloud PRODUCTOS_BOLETIN/01_RASTERS_250M
    raster_files = []
    raster_specs = [
        ("diag_01_amenaza_integrada_IAF", diag_res["scores"]["integrado"], "float32", -9999.0),
        ("diag_02_incendios_SPPIF", diag_res["scores"]["incendios"], "float32", -9999.0),
        ("diag_02b_isc_sequedad_combustible", diag_res["scores"]["isc"], "float32", -9999.0),
        ("diag_03_sequia_CDI_WRF", diag_res["scores"]["sequia"], "float32", -9999.0),
        ("diag_04_deslizamientos_WRF", diag_res["scores"]["deslizamientos"], "float32", -9999.0),
        ("diag_05_heladas_WRF", diag_res["scores"]["heladas"], "float32", -9999.0),
        ("diag_06_perfil_humedad_suelo", diag_res["classes"]["perfil_humedad"], "uint8", 0),
        ("diag_07_amenaza_dominante", diag_res["dominant"], "uint8", 0),
        ("fcst15d_01_amenaza_integrada_IAF", fcst_res["scores"]["integrado"], "float32", -9999.0),
        ("fcst15d_02_incendios_SPPIF", fcst_res["scores"]["incendios"], "float32", -9999.0),
        ("fcst15d_06_perfil_humedad_suelo", fcst_res["classes"]["perfil_humedad"], "uint8", 0),
    ]
    for rname, arr, dt_s, ndv in raster_specs:
        wgs_p = os.path.join(dir_rasters, f"{rname}_250m_WGS84.tif")
        gtm_p = None if args.skip_gtm else os.path.join(dir_rasters, f"{rname}_250m_GTM.tif")
        arr_clean = np.where(np.isfinite(arr), arr, ndv) if dt_s == "float32" else arr
        write_geotiff(wgs_p, arr_clean, BBOX_GT, nodata_val=ndv, dtype_str=dt_s, write_gtm_copy=gtm_p)
        raster_files.append(wgs_p)
        if gtm_p and os.path.exists(gtm_p):
            raster_files.append(gtm_p)

    readme_path = os.path.join(dir_rasters, "README_BOLETIN.txt")
    with open(readme_path, "w", encoding="utf-8") as fh:
        fh.write(
            f"PRODUCTOS CLIMÁTICOS FORESTALES QUINCENALES — SIG-INAB ({period_id})\n"
            f"Periodo diagnóstico: {meta_info['diag_start']} al {meta_info['diag_end']} ({meta_info['diag_days']} días)\n"
            f"Corrida WRF oficial INSIVUMEH: {meta_info['latest_wrf_run']}\n"
            f"Resolución espacial: 250 m/píxel (reproyección oficial WGS84 EPSG:4326 y GTM IGN)\n"
            f"Fuentes: INSIVUMEH (WRF ecmwf_bmj_4km / regional / gfsd1), DEM Guatemala 20 m (INAB/IGN),\n"
            f"         Red ANACAFE + Red Privada REDMET ICC (QC OMM-488 y calibración diaria LOOCV / Regresión-Kriging),\n"
            f"         Copernicus Sentinel-3 OLCI NDVI (250 m) y memoria hídrica SPEI-3 (CHIRPS v3.0 / ERA5-Land).\n"
            f"Escala de índices continuos: 0–100 (1=Muy Baja <20, 2=Baja 20–40, 3=Moderada 40–60, 4=Alta 60–80, 5=Muy Alta >=80).\n"
            f"Perfil de humedad del suelo (uint8): 1=Déficit profundo, 2=Solo superficie húmeda, 3=Reserva radicular adecuada, 4=Suelo saturado.\n"
            f"Amenaza dominante (uint8): 1=Sequía, 2=Incendios, 3=Deslizamientos, 4=Heladas.\n"
        )
    raster_files.append(readme_path)
    print(f"✓ GeoTIFFs 250 m generados: {len(raster_files)} archivos.", flush=True)

    # 11. Exportar tablas CSV, JSON y Ficha Climática
    table_files, summary_files = export_csv_tables_and_summary(diag_stats, fcst_stats, meta_info, dir_tables, dir_summary)
    ficha_val_src = os.path.join(REPO_ROOT, "data", "metadata", "ficha_tecnica_validacion_wrf.md")
    if os.path.exists(ficha_val_src):
        ficha_val_dst = os.path.join(dir_summary, "ficha_tecnica_validacion_wrf.md")
        shutil.copy2(ficha_val_src, ficha_val_dst)
        summary_files.append(ficha_val_dst)
    # Copiar JSON maestro también en 02_TABLAS_ESTADISTICAS
    json_copy = os.path.join(dir_tables, "susceptibilidad_quincenal.json")
    with open(json_copy, "w", encoding="utf-8") as fh:
        json.dump(web_doc, fh, ensure_ascii=False)
    table_files.append(json_copy)

    # Exportar GeoJSON municipal (340 polígonos) + XML ArcGIS/ISO 19139 listos para ArcGIS Enterprise Portal
    try:
        portal_files = export_portal_municipios_geojson_and_xml(diag_stats, fcst_stats, meta_info, dir_tables)
        table_files.extend(portal_files)
    except Exception as exc:
        print(f"  Aviso exportación GeoJSON Portal: {exc}", flush=True)

    # 12. Generar 5 gráficos 300 DPI + 7 mapas cartográficos automáticos 300 DPI (PNG + PDF)
    print("Generando gráficos (300 DPI) y mapas cartográficos automáticos (300 DPI PNG + PDF)...", flush=True)
    chart_files = render_bulletin_charts(diag_stats, period_label, dir_charts)

    nac = diag_stats["nacional"]
    fnac = fcst_stats["nacional"]
    map_specs = [
        (
            "mapa_01_amenaza_integrada_IAF", diag_res["classes"]["integrado"], RISK_HEX,
            ["Muy Baja (0–20)", "Baja (20–40)", "Moderada (40–60)", "Alta (60–80)", "Muy Alta (80–100)"],
            "Susceptibilidad Multi-Amenaza Forestal (IAF)", "Diagnóstico Quincenal — WRF INSIVUMEH + ANACAFE/ICC + Sentinel-3 (250 m)",
            [f"RESUMEN NACIONAL (IAF)", f"Muy Alta: {nac['amenazas']['integrado']['ha_c5']:>10,.0f} ha", f"Alta:     {nac['amenazas']['integrado']['ha_c4']:>10,.0f} ha", f"Moderada: {nac['amenazas']['integrado']['ha_c3']:>10,.0f} ha", f"Alto+MA:  {nac['amenazas']['integrado']['pct_alto']:>9.1f}%"],
            "Índice Integrado (IAF): envolvente ponderada de Incendios (SPPIF), Sequía (CDI-WRF), Deslizamientos y Heladas.",
        ),
        (
            "mapa_02_incendios_forestales_SPPIF", diag_res["classes"]["incendios"], RISK_HEX,
            ["Muy Baja", "Baja", "Media", "Alta", "Muy Alta"],
            "Susceptibilidad a Incendios Forestales (SPPIF / WRF)", "Modelo CONAFOR adaptado: ISC + p_incendios_exp INSIVUMEH + NDVI 250 m",
            [f"INCENDIOS FORESTALES", f"Extremo:  {nac['amenazas']['incendios']['ha_c5']:>10,.0f} ha", f"Alto:     {nac['amenazas']['incendios']['ha_c4']:>10,.0f} ha", f"Medio:    {nac['amenazas']['incendios']['ha_c3']:>10,.0f} ha", f"ISC Nac.: {nac['clima']['isc']:>9.1f}"],
            "Metodología SPPIF (CONAFOR México) adaptada con WRF INSIVUMEH (Tmax, RH, CDD, viento, p_incendios_exp) y NDVI Sentinel-3 OLCI (250 m).",
        ),
        (
            "mapa_03_sequia_forestal_CDI_WRF", diag_res["classes"]["sequia"], RISK_HEX,
            ["Muy Baja", "Baja", "Moderada", "Alta", "Muy Alta"],
            "Susceptibilidad a Sequía Forestal (CDI-WRF)", "Lluvia 15d + Humedad Profunda WRF + ET0 + NDVI 250 m + SPEI-3",
            [f"SEQUÍA FORESTAL", f"Muy Alta: {nac['amenazas']['sequia']['ha_c5']:>10,.0f} ha", f"Alta:     {nac['amenazas']['sequia']['ha_c4']:>10,.0f} ha", f"Lluvia:   {nac['clima']['pp_15d_mm']:>7.1f} mm", f"CDD med.: {nac['clima']['cdd_15d']:>7.1f} d"],
            "Índice Compuesto de Sequía Forestal (CDI-WRF) integrando déficit quincenal, humedad profunda 40–200 cm, demanda evaporativa y SPEI-3.",
        ),
        (
            "mapa_04_deslizamientos_forestales", diag_res["classes"]["deslizamientos"], RISK_HEX,
            ["Muy Baja", "Baja", "Moderada", "Alta", "Muy Alta"],
            "Susceptibilidad a Deslizamientos en Zonas Forestales", "Pendiente DEM 20 m + Lluvia 72h/15d + Saturación Suelo WRF",
            [f"DESLIZAMIENTOS", f"Muy Alta: {nac['amenazas']['deslizamientos']['ha_c5']:>10,.0f} ha", f"Alta:     {nac['amenazas']['deslizamientos']['ha_c4']:>10,.0f} ha", f"Moderada: {nac['amenazas']['deslizamientos']['ha_c3']:>10,.0f} ha", f"Alto+MA:  {nac['amenazas']['deslizamientos']['pct_alto']:>9.1f}%"],
            "Combina pendiente topográfica (DEM 20 m @ 250 m), precipitación detonante WRF (72 h y 15 d), saturación radicular y cobertura vegetal.",
        ),
        (
            "mapa_05_heladas_forestales", diag_res["classes"]["heladas"], FROST_HEX,
            ["Sin riesgo (>10 °C)", "Baja (6–10 °C)", "Moderada (3–6 °C)", "Alta (0.5–3 °C)", "Muy Alta (≤0.5 °C)"],
            "Susceptibilidad a Heladas Forestales", "Tmin Absoluta Calibrada (DEM 20 m + ANACAFE) + Sensación Fría WRF",
            [f"HELADAS FORESTALES", f"Muy Alta: {nac['amenazas']['heladas']['ha_c5']:>10,.0f} ha", f"Alta:     {nac['amenazas']['heladas']['ha_c4']:>10,.0f} ha", f"Moderada: {nac['amenazas']['heladas']['ha_c3']:>10,.0f} ha", f"Tmin Abs: {nac['clima']['tmin_min_c']:>7.1f} °C"],
            "Temperatura mínima absoluta quincenal reescalada por gradiente adiabático (-0.0065 °C/m) con calibración diaria Red ANACAFE.",
        ),
        (
            "mapa_06_perfil_humedad_suelo_plantaciones", diag_res["classes"]["perfil_humedad"], SOIL_PROFILE_HEX,
            ["Déficit profundo (<28%)", "Solo superficie húmeda", "Reserva radicular adecuada", "Suelo saturado (≥42%)"],
            "Perfil de Humedad del Suelo (40–100 cm vs. Superficie)", "Diagnóstico Climático de Reserva Hídrica en Profundidad — WRF INSIVUMEH",
            [f"PERFIL DE SUELO", f"Déficit:  {nac['perfil_suelo']['c1']:>10,.0f} ha", f"Superf.:  {nac['perfil_suelo']['c2']:>10,.0f} ha", f"Adecuada: {nac['perfil_suelo']['c3']:>10,.0f} ha", f"Saturado: {nac['perfil_suelo']['c4']:>10,.0f} ha"],
            "Contrasta humedad radicular profunda (WRF soilw40_100cm) frente a lluvia reciente de 72 h para distinguir humedad superficial de reserva real.",
        ),
        (
            "mapa_07_perspectiva_15d_amenaza_integrada", fcst_res["classes"]["integrado"], RISK_HEX,
            ["Muy Baja (0–20)", "Baja (20–40)", "Moderada (40–60)", "Alta (60–80)", "Muy Alta (80–100)"],
            "Perspectiva Climática 15 Días — Multi-Amenaza (IAF)", "Pronóstico Oficial WRF INSIVUMEH (regional + gfsd1) @ 250 m",
            [f"PERSPECTIVA 15 DÍAS", f"Muy Alta: {fnac['amenazas']['integrado']['ha_c5']:>10,.0f} ha", f"Alta:     {fnac['amenazas']['integrado']['ha_c4']:>10,.0f} ha", f"Lluvia:   {fnac['clima']['pp_15d_mm']:>7.1f} mm", f"Alto+MA:  {fnac['amenazas']['integrado']['pct_alto']:>9.1f}%"],
            "Pronóstico oficial WRF INSIVUMEH a 15 días (regional + gfsd1) reescalado con DEM 20 m. Referencia operativa para alerta temprana forestal.",
        ),
    ]

    map_files = []
    for fname, cls_arr, pal_hex, leg_lbls, ttl, sub, box_l, fn_txt in map_specs:
        png_p = os.path.join(dir_maps, f"{fname}.png")
        pdf_p = os.path.join(dir_maps, f"{fname}.pdf")
        render_cartographic_map(cls_arr, ttl, sub, period_label, box_l, png_p, pdf_p, outline_doc, pal_hex, leg_lbls, fn_txt)
        map_files.extend([png_p, pdf_p])
    print(f"✓ {len(chart_files)} gráficos y {len(map_specs)} mapas (PNG+PDF 300 DPI) generados.", flush=True)

    # 13. Sincronizar todos los entregables a ownCloud CLIMA/PRODUCTOS_BOLETIN/YYYY-MM_Q1|Q2/
    if not args.skip_upload:
        remote_root = f"PRODUCTOS_BOLETIN/{period_id}"
        uploads = []
        for f in raster_files:
            uploads.append({"local_path": f, "remote_dir": f"{remote_root}/01_RASTERS_250M"})
        for f in table_files:
            uploads.append({"local_path": f, "remote_dir": f"{remote_root}/02_TABLAS_ESTADISTICAS"})
        for f in chart_files:
            uploads.append({"local_path": f, "remote_dir": f"{remote_root}/03_GRAFICOS_PNG"})
        for f in map_files:
            uploads.append({"local_path": f, "remote_dir": f"{remote_root}/04_MAPAS_BOLETIN"})
        for f in summary_files:
            uploads.append({"local_path": f, "remote_dir": f"{remote_root}/05_RESUMEN_CLIMATICO"})

        print(f"Subiendo {len(uploads)} archivos a ownCloud [{remote_root}]...", flush=True)
        ok_n = upload_files_to_clima(uploads, max_total_seconds=420)
        print(f"✓ ownCloud PRODUCTOS_BOLETIN sincronizado: {ok_n}/{len(uploads)} archivos.", flush=True)

    # 14. Sincronizar atributos quincenales hacia los 3 FeatureServers alojados en ArcGIS Enterprise Portal
    try:
        sync_portal_hosted_layers(
            os.path.join(dir_tables, "municipios_susceptibilidad_WRF.geojson"),
            os.path.join(dir_tables, "estadisticas_incentivos_programas.csv"),
            os.path.join(dir_tables, "estadisticas_ecosistemas.csv"),
        )
    except Exception as exc:
        print(f"  Aviso sincronización automática ArcGIS Portal: {exc}", flush=True)

    print(f"=== PIPELINE FINALIZADO EN {time.monotonic() - t_start:.1f}s ===", flush=True)


if __name__ == "__main__":
    main()
