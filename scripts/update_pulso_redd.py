#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generador incremental del JSON compacto de Series Temporales Diarias ERA5-Land
para las 5 Regiones REDD+ oficiales de Guatemala (1981-presente).

Salida: data/pulso/pulso_era5_redd.json
- Primera ejecución: descarga 1981-presente región por región con reintentos suaves.
- Ejecuciones diarias subsecuentes: actualiza únicamente el año en curso (< 2 s).
"""

import csv
import datetime
import json
import os
import sys
import time
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from owncloud_client import OC_FOLDERS, upload_files_to_owncloud
except ImportError:
    OC_FOLDERS = {"escenarios": "03_ESCENARIOS"}
    upload_files_to_owncloud = None

REDD_REGIONS = [
    {"id": "tierras_bajas",   "name": "Tierras Bajas del Norte", "lat": 16.92, "lon": -89.89},
    {"id": "sarstun_motagua", "name": "Sarstún-Motagua",         "lat": 15.48, "lon": -89.15},
    {"id": "centro_oriente",  "name": "Centro-oriente",          "lat": 14.85, "lon": -89.55},
    {"id": "occidente",       "name": "Occidente",               "lat": 14.92, "lon": -91.45},
    {"id": "costa_sur",       "name": "Costa Sur",               "lat": 14.28, "lon": -91.15},
]

MONTH_START_DOY = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]


def iso_to_doy365(iso_str: str) -> int:
    m = int(iso_str[5:7]) - 1
    d = int(iso_str[8:10])
    if m == 1 and d == 29:
        return -1
    return MONTH_START_DOY[m] + (d - 1)


def fetch_archive_point(lat: float, lon: float, start_iso: str, end_iso: str) -> dict:
    url = (
        "https://archive-api.open-meteo.com/v1/archive"
        f"?latitude={lat:.2f}&longitude={lon:.2f}"
        f"&start_date={start_iso}&end_date={end_iso}"
        "&daily=temperature_2m_mean,precipitation_sum&timezone=America%2FGuatemala"
    )
    last_err = None
    for attempt in range(4):
        try:
            r = requests.get(url, timeout=45, headers={"User-Agent": "SIG-INAB-PulsoREDD/1.0"})
            if r.status_code == 200:
                return r.json()
            last_err = f"HTTP {r.status_code}"
            if r.status_code not in (429, 500, 502, 503, 504):
                break
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Error consultando ERA5-Land ({lat},{lon}): {last_err}")


def merge_daily_into_years(years_dict: dict, payload: dict) -> str:
    dly = payload.get("daily") or {}
    times = dly.get("time") or []
    t_arr = dly.get("temperature_2m_mean") or []
    p_arr = dly.get("precipitation_sum") or []

    latest_iso = ""
    for i, iso in enumerate(times):
        tv = t_arr[i] if i < len(t_arr) else None
        pv = p_arr[i] if i < len(p_arr) else None
        if tv is None:
            continue
        doy = iso_to_doy365(iso)
        if doy < 0 or doy >= 365:
            continue
        y_key = iso[:4]
        if y_key not in years_dict:
            years_dict[y_key] = {"t": [None] * 365, "r": [None] * 365}
        years_dict[y_key]["t"][doy] = int(round(float(tv) * 10.0))
        years_dict[y_key]["r"][doy] = int(round(max(0.0, float(pv or 0.0)) * 10.0))
        if iso > latest_iso:
            latest_iso = iso
    return latest_iso


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(repo_root, "data", "pulso")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "pulso_era5_redd.json")

    today_utc = datetime.datetime.now(datetime.timezone.utc).date()
    end_date = today_utc - datetime.timedelta(days=4)
    end_iso = end_date.isoformat()
    cur_year = end_date.year

    existing = None
    if os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as fh:
                cand = json.load(fh)
            if isinstance(cand, dict) and isinstance(cand.get("regions"), dict):
                if all(r["id"] in cand["regions"] and "1991" in cand["regions"][r["id"]] for r in REDD_REGIONS):
                    existing = cand
        except Exception:
            existing = None

    incremental = existing is not None
    start_iso = f"{cur_year}-01-01" if incremental else "1981-01-01"
    print(
        f"Actualizando Pulso REDD+ ERA5-Land ({'incremental ' + str(cur_year) if incremental else 'histórico completo 1981-' + str(cur_year)})...",
        flush=True,
    )

    regions_data = existing["regions"] if incremental else {r["id"]: {} for r in REDD_REGIONS}
    latest_iso_global = (existing or {}).get("latest_iso", "")

    for idx, reg in enumerate(REDD_REGIONS):
        rid = reg["id"]
        payload = fetch_archive_point(reg["lat"], reg["lon"], start_iso, end_iso)
        l_iso = merge_daily_into_years(regions_data[rid], payload)
        if l_iso > latest_iso_global:
            latest_iso_global = l_iso
        print(f"  ✓ {reg['name']}: hasta {l_iso or end_iso}", flush=True)
        if idx < len(REDD_REGIONS) - 1:
            time.sleep(1.2)

    all_years = sorted({int(y) for r in regions_data.values() for y in r.keys()})
    doc = {
        "schema": "inab_pulso_redd_v1",
        "source": "Copernicus C3S ERA5-Land",
        "updated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start_year": all_years[0] if all_years else 1981,
        "cur_year": all_years[-1] if all_years else cur_year,
        "latest_iso": latest_iso_global or end_iso,
        "scale": 10,
        "region_meta": REDD_REGIONS,
        "regions": regions_data,
    }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))

    size_kb = os.path.getsize(out_path) / 1024.0
    print(f"✓ JSON compacto REDD+ publicado en {out_path} ({size_kb:.1f} KB, hasta {doc['latest_iso']}).", flush=True)

    # Exportar CSV anual oficial (Serie_Temporal_Gt_{AÑO}.csv) y respaldar en ownCloud
    active_year = int(doc["cur_year"])
    csv_name = f"Serie_Temporal_Gt_{active_year}.csv"
    csv_path = os.path.join(out_dir, csv_name)
    _export_annual_series_csv(doc, csv_path, active_year)
    print(f"✓ CSV anual generado: {csv_path} ({os.path.getsize(csv_path)/1024:.1f} KB).", flush=True)

    if upload_files_to_owncloud is not None:
        oc_sub = f"{OC_FOLDERS.get('escenarios', '03_ESCENARIOS')}/01_SERIES_TEMPORALES_REDD"
        try:
            ok_oc = upload_files_to_owncloud([
                {"local_path": out_path, "remote_dir": oc_sub, "remote_name": "pulso_era5_redd.json"},
                {"local_path": csv_path, "remote_dir": oc_sub, "remote_name": csv_name},
            ])
            print(f"✓ Backup ownCloud ({oc_sub}): {ok_oc}/2 archivos sincronizados.", flush=True)
        except Exception as exc_oc:
            print(f"  Aviso backup ownCloud series temporales: {exc_oc}", flush=True)


def _export_annual_series_csv(doc: dict, csv_path: str, cur_year: int):
    """Exporta Serie_Temporal_Gt_{AÑO}.csv (UTF-8 BOM) con temperatura y lluvia diaria Nacional + 5 Regiones REDD+."""
    regions = doc.get("regions") or {}
    scale = float(doc.get("scale") or 10.0)
    y_cur = str(cur_year)
    y_prev = str(cur_year - 1)
    rids = [r["id"] for r in REDD_REGIONS]
    month_names = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
    month_len = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

    def _doy_label(d0: int) -> str:
        rem = d0
        for mi, ml in enumerate(month_len):
            if rem < ml:
                return f"{rem + 1:02d}-{month_names[mi]}"
            rem -= ml
        return "31-Dic"

    def _nat_val(yr_str: str, key: str, d0: int):
        vals = []
        for rid in rids:
            arr = ((regions.get(rid) or {}).get(yr_str) or {}).get(key)
            if arr and d0 < len(arr) and arr[d0] is not None:
                vals.append(float(arr[d0]) / scale)
        return round(sum(vals) / len(vals), 2) if vals else ""

    def _norm_val(key: str, d0: int):
        vals = []
        for yr in range(1991, 2021):
            v = _nat_val(str(yr), key, d0)
            if v != "":
                vals.append(v)
        return round(sum(vals) / len(vals), 2) if vals else ""

    headers = [
        "dia_anio", "fecha_calendario",
        f"temp_nacional_{y_cur}_c", f"temp_nacional_{y_prev}_c", "temp_normal_1991_2020_c",
        f"lluvia_nacional_{y_cur}_mm", f"lluvia_nacional_{y_prev}_mm", "lluvia_normal_1991_2020_mm",
    ]
    for r in REDD_REGIONS:
        headers.append(f"temp_{r['id']}_{y_cur}_c")
        headers.append(f"lluvia_{r['id']}_{y_cur}_mm")

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        for d0 in range(365):
            row = [
                d0 + 1, _doy_label(d0),
                _nat_val(y_cur, "t", d0), _nat_val(y_prev, "t", d0), _norm_val("t", d0),
                _nat_val(y_cur, "r", d0), _nat_val(y_prev, "r", d0), _norm_val("r", d0),
            ]
            for rid in rids:
                yobj = (regions.get(rid) or {}).get(y_cur) or {}
                tv = yobj.get("t", [None] * 365)[d0]
                rv = yobj.get("r", [None] * 365)[d0]
                row.append(round(float(tv) / scale, 2) if tv is not None else "")
                row.append(round(float(rv) / scale, 2) if rv is not None else "")
            w.writerow(row)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Aviso update_pulso_redd.py: {e}", file=sys.stderr, flush=True)
        sys.exit(1)
