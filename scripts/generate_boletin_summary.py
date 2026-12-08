#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generador automático de estadísticas zonales por Regiones REDD+ (5) y Departamentos (22)
para la sección de Datos Relevantes / Base de Boletín Climático Forestal (contenido.html).

Lee directamente las matrices numéricas lossless RGB-16bit (*_u16.png) de Monitoreo Diario
y Climatología Forestal, el archivo de validación científica LOOCV y el JSON compacto
pulso_era5_redd.json, cruzándolos contra la máscara oficial rasterizada de los 22
departamentos del INAB (data/metadata/gt_deptos_mask_720.npz).

Salida: data/boletin/resumen_operativo.json
"""

import datetime
import json
import os
import sys
import numpy as np
from PIL import Image

DEPT_CANONICAL = {
    1:  ("Guatemala",       "centro_oriente",  "Centro-oriente"),
    2:  ("El Progreso",     "centro_oriente",  "Centro-oriente"),
    3:  ("Sacatepéquez",    "centro_oriente",  "Centro-oriente"),
    4:  ("Chimaltenango",   "occidente",       "Occidente"),
    5:  ("Escuintla",       "costa_sur",       "Costa Sur"),
    6:  ("Santa Rosa",      "costa_sur",       "Costa Sur"),
    7:  ("Sololá",          "occidente",       "Occidente"),
    8:  ("Totonicapán",     "occidente",       "Occidente"),
    9:  ("Quetzaltenango",  "occidente",       "Occidente"),
    10: ("Suchitepéquez",   "costa_sur",       "Costa Sur"),
    11: ("Retalhuleu",      "costa_sur",       "Costa Sur"),
    12: ("San Marcos",      "occidente",       "Occidente"),
    13: ("Huehuetenango",   "occidente",       "Occidente"),
    14: ("Quiché",          "occidente",       "Occidente"),
    15: ("Baja Verapaz",    "sarstun_motagua", "Sarstún-Motagua"),
    16: ("Alta Verapaz",    "sarstun_motagua", "Sarstún-Motagua"),
    17: ("Petén",           "tierras_bajas",   "Tierras Bajas del Norte"),
    18: ("Izabal",          "sarstun_motagua", "Sarstún-Motagua"),
    19: ("Zacapa",          "centro_oriente",  "Centro-oriente"),
    20: ("Chiquimula",      "centro_oriente",  "Centro-oriente"),
    21: ("Jalapa",          "centro_oriente",  "Centro-oriente"),
    22: ("Jutiapa",         "centro_oriente",  "Centro-oriente"),
}

REDD_ORDER = [
    ("tierras_bajas",   "Tierras Bajas del Norte", [17]),
    ("sarstun_motagua", "Sarstún-Motagua",         [15, 16, 18]),
    ("centro_oriente",  "Centro-oriente",          [1, 2, 3, 19, 20, 21, 22]),
    ("occidente",       "Occidente",               [4, 7, 8, 9, 12, 13, 14]),
    ("costa_sur",       "Costa Sur",               [5, 6, 10, 11]),
]

DAILY_LAYERS = {
    "precip":            (0.0, 300.0),
    "temp":              (-10.0, 48.0),
    "suscHelada":        (-12.0, 32.0),
    "ndvi":              (0.0, 1.0),
    "suscSequia":        (0.0, 1.0),
    "suscDeslizamiento": (0.0, 1.0),
    "calidadAire":       (0.0, 150.0),
    "etReal":            (0.0, 12.0),
}

CLIM_LAYERS = {
    "precipMensual": (0.0, 1500.0),
    "bhc":           (-300.0, 900.0),
    "spei3":         (-3.5, 3.5),
    "cdd":           (0.0, 95.0),
    "anomaliaLst":   (-5.0, 5.0),
}


def decode_u16_png(path: str, vmin: float, vmax: float):
    if not os.path.exists(path):
        return None
    arr = np.array(Image.open(path).convert("RGB"), dtype=np.uint16)
    q = (arr[:, :, 0] << 8) | arr[:, :, 1]
    out = np.full(q.shape, np.nan, dtype=np.float32)
    valid = q < 65535
    out[valid] = vmin + (q[valid].astype(np.float32) / 65534.0) * (vmax - vmin)
    return out


def safe_stat(arr, mask, fn="mean", dec=2):
    if arr is None:
        return None
    vals = arr[mask]
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return None
    if fn == "mean":
        v = float(np.mean(vals))
    elif fn == "max":
        v = float(np.max(vals))
    elif fn == "min":
        v = float(np.min(vals))
    elif fn == "p90":
        v = float(np.percentile(vals, 90))
    else:
        v = float(np.mean(vals))
    return round(v, dec)


def classify_alert(rec: dict) -> dict:
    alerts = []
    if rec.get("tmin_min_c") is not None and rec["tmin_min_c"] <= 3.0:
        alerts.append(("Helada", "alta" if rec["tmin_min_c"] <= 0.5 else "media"))
    if rec.get("deslizamiento_max") is not None and rec["deslizamiento_max"] >= 0.68:
        alerts.append(("Deslizamiento", "alta" if rec["deslizamiento_max"] >= 0.78 else "media"))
    if rec.get("sequia_cdi") is not None and rec["sequia_cdi"] >= 0.55:
        alerts.append(("Sequía CDI", "alta" if rec["sequia_cdi"] >= 0.70 else "media"))
    if rec.get("pm25_ugm3") is not None and rec["pm25_ugm3"] >= 35.0:
        alerts.append(("Humo PM2.5", "alta" if rec["pm25_ugm3"] >= 55.0 else "media"))
    if rec.get("precip_max_mm") is not None and rec["precip_max_mm"] >= 45.0:
        alerts.append(("Lluvia intensa", "alta" if rec["precip_max_mm"] >= 70.0 else "media"))

    if not alerts:
        return {"nivel": "normal", "etiqueta": "Condición estable"}
    alerts.sort(key=lambda x: 0 if x[1] == "alta" else 1)
    top_lbl, top_lvl = alerts[0]
    return {"nivel": top_lvl, "etiqueta": ", ".join(a[0] for a in alerts[:2])}


def load_pulso_anomalies(repo_root: str) -> dict:
    path = os.path.join(repo_root, "data", "pulso", "pulso_era5_redd.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        scale = float(doc.get("scale") or 10.0)
        cur_y = str(doc.get("cur_year") or 2026)
        regions = doc.get("regions") or {}
        out = {}
        for rid, yrs in regions.items():
            cur = yrs.get(cur_y)
            if not cur:
                continue
            t_cur = cur.get("t") or []
            r_cur = cur.get("r") or []
            valid_days = [i for i, v in enumerate(t_cur) if v is not None]
            if not valid_days:
                continue
            last_d = valid_days[-1]
            # Promedio de anomalía térmica del año en curso vs 1991-2020 y % lluvia acumulada
            t_diffs = []
            r_cur_sum = sum((r_cur[d] or 0) / scale for d in range(last_d + 1) if r_cur[d] is not None)
            r_norm_sums = []
            for y_int in range(1991, 2021):
                yo = yrs.get(str(y_int))
                if not yo:
                    continue
                rr = yo.get("r") or []
                r_norm_sums.append(sum((rr[d] or 0) / scale for d in range(last_d + 1) if d < len(rr) and rr[d] is not None))
            for d in valid_days:
                nv = [yrs[str(y_int)]["t"][d] / scale for y_int in range(1991, 2021) if str(y_int) in yrs and d < len(yrs[str(y_int)]["t"]) and yrs[str(y_int)]["t"][d] is not None]
                if nv:
                    t_diffs.append((t_cur[d] / scale) - (sum(nv) / len(nv)))
            t_anom_ytd = round(sum(t_diffs) / len(t_diffs), 2) if t_diffs else None
            r_norm_mean = (sum(r_norm_sums) / len(r_norm_sums)) if r_norm_sums else None
            r_pct_vs_norm = round(((r_cur_sum - r_norm_mean) / r_norm_mean) * 100.0, 1) if (r_norm_mean and r_norm_mean > 1.0) else None
            out[rid] = {
                "temp_anom_ytd_c": t_anom_ytd,
                "lluvia_acum_ytd_mm": round(r_cur_sum, 0),
                "lluvia_vs_normal_pct": r_pct_vs_norm,
                "latest_iso": doc.get("latest_iso"),
            }
        return out
    except Exception:
        return {}


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mask_path = os.path.join(repo_root, "data", "metadata", "gt_deptos_mask_720.npz")
    if not os.path.exists(mask_path):
        raise FileNotFoundError(f"Falta máscara departamental: {mask_path}")

    depto_grid = np.load(mask_path)["depto_id"]

    # Leer manifests para usar rangos exactos y metadatos de corte
    d_manifest_path = os.path.join(repo_root, "layers", "diario", "manifest.json")
    c_manifest_path = os.path.join(repo_root, "layers", "climatologia", "manifest.json")
    val_path = os.path.join(repo_root, "data", "validacion", "validacion_monitoreo_diario.json")

    d_manifest = json.load(open(d_manifest_path, encoding="utf-8")) if os.path.exists(d_manifest_path) else {}
    c_manifest = json.load(open(c_manifest_path, encoding="utf-8")) if os.path.exists(c_manifest_path) else {}
    val_doc = json.load(open(val_path, encoding="utf-8")) if os.path.exists(val_path) else {}

    daily_arrays = {}
    for k, (vmin, vmax) in DAILY_LAYERS.items():
        spec = (d_manifest.get("layers") or {}).get(k) or {}
        u_min = float(spec.get("u16_min", vmin))
        u_max = float(spec.get("u16_max", vmax))
        daily_arrays[k] = decode_u16_png(os.path.join(repo_root, "layers", "diario", f"{k}_u16.png"), u_min, u_max)

    clim_arrays = {}
    for k, (vmin, vmax) in CLIM_LAYERS.items():
        spec = (c_manifest.get("layers") or {}).get(k) or {}
        u_min = float(spec.get("u16_min", vmin))
        u_max = float(spec.get("u16_max", vmax))
        clim_arrays[k] = decode_u16_png(os.path.join(repo_root, "layers", "climatologia", f"{k}_u16.png"), u_min, u_max)

    def summarize_mask(mask: np.ndarray) -> dict:
        rec = {
            "precip_mean_mm":     safe_stat(daily_arrays["precip"], mask, "mean", 1),
            "precip_max_mm":      safe_stat(daily_arrays["precip"], mask, "max", 1),
            "temp_mean_c":        safe_stat(daily_arrays["temp"], mask, "mean", 1),
            "temp_max_c":         safe_stat(daily_arrays["temp"], mask, "max", 1),
            "tmin_min_c":         safe_stat(daily_arrays["suscHelada"], mask, "min", 1),
            "ndvi_mean":          safe_stat(daily_arrays["ndvi"], mask, "mean", 2),
            "sequia_cdi":         safe_stat(daily_arrays["suscSequia"], mask, "mean", 2),
            "deslizamiento_mean": safe_stat(daily_arrays["suscDeslizamiento"], mask, "mean", 2),
            "deslizamiento_max":  safe_stat(daily_arrays["suscDeslizamiento"], mask, "max", 2),
            "pm25_ugm3":          safe_stat(daily_arrays["calidadAire"], mask, "mean", 1),
            "eta_mm_d":           safe_stat(daily_arrays["etReal"], mask, "mean", 2),
            "precip_30d_mm":      safe_stat(clim_arrays["precipMensual"], mask, "mean", 0),
            "bhc_mm":             safe_stat(clim_arrays["bhc"], mask, "mean", 0),
            "spei3":              safe_stat(clim_arrays["spei3"], mask, "mean", 2),
            "cdd_dias":           safe_stat(clim_arrays["cdd"], mask, "mean", 1),
            "anom_lst_c":         safe_stat(clim_arrays["anomaliaLst"], mask, "mean", 2),
        }
        rec["alerta"] = classify_alert(rec)
        return rec

    pulso_anom = load_pulso_anomalies(repo_root)

    # 1. Resumen Nacional
    nat_mask = depto_grid > 0
    nacional = summarize_mask(nat_mask)

    # 2. Resumen por 5 Regiones REDD+
    redd_list = []
    for rid, rname, dep_ids in REDD_ORDER:
        rmask = np.isin(depto_grid, dep_ids)
        row = summarize_mask(rmask)
        row["id"] = rid
        row["nombre"] = rname
        row["departamentos"] = [DEPT_CANONICAL[d][0] for d in dep_ids]
        if rid in pulso_anom:
            row["pulso_ytd"] = pulso_anom[rid]
        redd_list.append(row)

    # 3. Resumen por 22 Departamentos
    depto_list = []
    for cid in range(1, 23):
        dname, rid, rname = DEPT_CANONICAL[cid]
        dmask = depto_grid == cid
        row = summarize_mask(dmask)
        row["cod_dep"] = cid
        row["departamento"] = dname
        row["region_redd_id"] = rid
        row["region_redd"] = rname
        depto_list.append(row)

    # Ordenar departamentos alfabéticamente para lectura clara en tablas
    depto_list.sort(key=lambda x: x["departamento"])

    out_doc = {
        "schema": "inab_boletin_resumen_v1",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "daily_updated_at_utc": d_manifest.get("updated_at_utc"),
        "clim_target_period": c_manifest.get("target_period"),
        "sources": {
            "chirps": d_manifest.get("chirps_latest_date"),
            "ndvi": d_manifest.get("ndvi_source"),
            "cams": d_manifest.get("cams_source"),
            "ifs_cycle": d_manifest.get("ifs_cycle_utc"),
        },
        "validation_loocv": (val_doc.get("temperature_2m") or {}).get("post_hybrid_loocv") or d_manifest.get("validation_summary"),
        "n_stations_anacafe": (val_doc.get("temperature_2m") or {}).get("n_stations"),
        "nacional": nacional,
        "regiones_redd": redd_list,
        "departamentos": depto_list,
    }

    out_dir = os.path.join(repo_root, "data", "boletin")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "resumen_operativo.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(out_doc, fh, ensure_ascii=False, indent=2)

    print(f"✓ Resumen operativo REDD+ (5) y Departamentos (22) generado en {out_path} ({os.path.getsize(out_path)/1024:.1f} KB).", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Aviso generate_boletin_summary.py: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
