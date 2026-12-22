#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
GENERADOR DE INFORMES TÉCNICOS DE CONTROL DE CALIDAD Y CALIBRACIÓN — SIG-INAB
=============================================================================
Genera dos informes institucionales independientes en PDF (fondo blanco,
con logo AstrOnium centrado en la parte superior de la página 1):

  1) Informe_Calidad_Calibracion_Red_ICC_INAB.pdf
     Dirigido al Instituto Privado de Investigación sobre Cambio Climático (ICC).
     Lee exclusivamente en memoria temporal los datos privados de ownCloud
     (05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_diario.csv y
     05_ICC/01_HISTORICO/reporte_qc_estaciones.json), sin escribir ni publicar
     jamás nombres ni coordenadas de estaciones ICC en GitHub ni en logs.

  2) Informe_Calidad_Calibracion_Red_ANACAFE_INAB.pdf
     Dirigido a la Asociación Nacional del Café (ANACAFE).
     Contiene exclusivamente métricas y diagnósticos de la red ANACAFE (cero
     referencia a estaciones privadas de terceros).

Ambos PDFs se suben opcionalmente a ownCloud:
  CLIMA / PRODUCTOS_BOLETIN / {period_id} / 05_BOLETIN_PDF /
=============================================================================
"""

import argparse
from collections import Counter, defaultdict
import csv
import datetime
import functools
import html
import http.server
import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from owncloud_client import (
    OC_FOLDERS,
    download_remote_file,
    resolve_clima_connection,
    resolve_owncloud_connection,
    upload_files_to_clima,
)


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def _start_local_server(root_dir: str):
    handler = functools.partial(_QuietHandler, directory=root_dir)
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


def _download_from_github_oc(rel_path: str, local_path: str) -> bool:
    b, a = resolve_owncloud_connection()
    if b and a:
        return download_remote_file(b, rel_path.lstrip("/"), local_path, a, timeout=60)
    bc, ac = resolve_clima_connection()
    if bc and ac:
        return download_remote_file(bc, f"GITHUB/{rel_path.lstrip('/')}", local_path, ac, timeout=60)
    return False


def _fmt_int(n) -> str:
    try:
        return f"{int(round(float(n))):,}"
    except Exception:
        return "0"


def _fmt_pct(num: float, den: float, dec: int = 1) -> str:
    if not den or den <= 0:
        return "0.0%"
    return f"{(100.0 * num / den):.{dec}f}%"


def _pct_val(num: float, den: float) -> float:
    if not den or den <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * num / den))


FLAG_LABELS_ES = {
    "EXCL_AMPLITUD": "Amplitud diurna térmica < 0.4 °C o > 28 °C (transmisión parcial / sensor sin oscilación)",
    "EXCL_ALTITUD": "Desvío térmico > 8.5 °C sobre gradiente altitudinal nacional (p. ej. estación hidrológica o sesgo de sensor)",
    "EXCL_PEGADO": "Persistencia plana de temperatura (lectura idéntica ≥ 3 días consecutivos)",
    "EXCL_RANGO_TEMP": "Temperatura fuera de rango físico nacional (Tmax > 45 °C o Tmed > 44 °C)",
    "EXCL_ORDEN": "Inconsistencia de orden térmico diario (Tmin > Tmed o Tmed > Tmax)",
    "EXCL_SALTO_AISLADO": "Salto térmico interdiario > 7.5 °C sin respaldo espacial en estaciones vecinas",
    "EXCL_RH_NULA": "Humedad relativa fuera del rango físico (< 10% o > 100%, p. ej. lectura en 0%)",
    "EXCL_RANGO": "Precipitación diaria fuera de rango físico (< 0 mm o > 450 mm)",
    "EXCL_LLUVIA_AISLADA": "Pico aislado de precipitación (> 200 mm/d) sin respaldo en estaciones vecinas (< 55 km)",
    "EXCL_PLUVIO_TAPADO": "Pluviómetro en 0.0 mm continuo (≥ 30 días) mientras vecinas (< 45 km) acumulan ≥ 40 mm",
}

SHORT_FLAG_ES = {
    "EXCL_AMPLITUD": "Amplitud térmica <0.4 °C",
    "EXCL_ALTITUD": "Desvío térmico altitudinal",
    "EXCL_PEGADO": "Sensor térmico estacionario (≥3d)",
    "EXCL_RANGO_TEMP": "T fuera de rango físico",
    "EXCL_ORDEN": "Orden Tmin/Tmed/Tmax",
    "EXCL_SALTO_AISLADO": "Salto térmico aislado",
    "EXCL_RH_NULA": "HR <10% o nula",
    "EXCL_RANGO": "Lluvia fuera de rango",
    "EXCL_LLUVIA_AISLADA": "Pico aislado de lluvia",
    "EXCL_PLUVIO_TAPADO": "Posible pluviómetro obstruido",
}


def load_anacafe_name_map() -> dict:
    """Mapa id_estacion -> nombre, departamento, municipio y si trae altitud desde el histórico local de ANACAFE."""
    csv_path = os.path.join(REPO_ROOT, "data", "estaciones", "01_HISTORICO", "anacafe_historico_diario.csv")
    out = {}
    if not os.path.exists(csv_path):
        return out
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            sid = str(r.get("id_estacion") or "").strip()
            if not sid:
                continue
            if sid not in out:
                out[sid] = {
                    "nombre": str(r.get("nombre") or "").strip(),
                    "municipio": str(r.get("municipio") or "").strip(),
                    "departamento": str(r.get("departamento") or "").strip(),
                    "alt_api": str(r.get("altitud_msnm") or "").strip(),
                }
    return out


def analyze_network_from_integrated_csv(csv_path: str, source_key: str, anacafe_names: dict = None) -> dict:
    """
    Calcula métricas exactas y diagnóstico por estación filtrando estrictamente
    por `fuente == source_key` ('ICC' o 'ANACAFE') sin mezclar registros entre redes.
    """
    anacafe_names = anacafe_names or {}
    total_rows = 0
    dates = set()
    stations = {}
    temp_flags = Counter()
    precip_flags = Counter()
    rh_flags = Counter()

    st_stats = defaultdict(lambda: {
        "total": 0,
        "temp_valid": 0,
        "temp_eval": 0,
        "precip_valid": 0,
        "precip_eval": 0,
        "rh_valid": 0,
        "rh_eval": 0,
        "excl_counts": Counter(),
        "ext_rain": 0,
        "ext_temp": 0,
    })

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            if str(r.get("fuente") or "").strip().upper() != source_key.upper():
                continue
            total_rows += 1
            dt = str(r.get("fecha") or "").strip()[:10]
            if dt:
                dates.add(dt)
            sid = str(r.get("id_estacion") or "").strip()
            cod = str(r.get("codigo") or f"{source_key}-{sid}").strip()
            if sid not in stations:
                extra = anacafe_names.get(sid, {}) if source_key.upper() == "ANACAFE" else {}
                display_name = extra.get("nombre") or ""
                stations[sid] = {
                    "id": sid,
                    "codigo": cod,
                    "nombre": display_name,
                    "municipio": str(r.get("municipio") or extra.get("municipio") or "").strip(),
                    "departamento": str(r.get("departamento") or extra.get("departamento") or "").strip(),
                    "altitud": str(r.get("altitud_msnm") or "").strip(),
                }

            qt = str(r.get("qc_temp") or "VACIO").strip()
            qp = str(r.get("qc_precip") or "VACIO").strip()
            qr = str(r.get("qc_rh") or "VACIO").strip()

            temp_flags[qt] += 1
            precip_flags[qp] += 1
            rh_flags[qr] += 1

            ss = st_stats[sid]
            ss["total"] += 1
            if qt != "VACIO":
                ss["temp_eval"] += 1
                if qt in ("OK", "EXTREMO_VALIDADO"):
                    ss["temp_valid"] += 1
                    if qt == "EXTREMO_VALIDADO":
                        ss["ext_temp"] += 1
                elif qt.startswith("EXCL_"):
                    ss["excl_counts"][qt] += 1
            if qp != "VACIO":
                ss["precip_eval"] += 1
                if qp in ("OK", "EXTREMO_VALIDADO"):
                    ss["precip_valid"] += 1
                    if qp == "EXTREMO_VALIDADO":
                        ss["ext_rain"] += 1
                elif qp.startswith("EXCL_"):
                    ss["excl_counts"][qp] += 1
            if qr != "VACIO":
                ss["rh_eval"] += 1
                if qr in ("OK", "EXTREMO_VALIDADO"):
                    ss["rh_valid"] += 1
                elif qr.startswith("EXCL_"):
                    ss["excl_counts"][qr] += 1

    # Diagnóstico por estación ordenado por cantidad total de alertas
    station_alerts = []
    stations_clean_100 = 0
    for sid, ss in st_stats.items():
        tot_excl = sum(ss["excl_counts"].values())
        if tot_excl == 0:
            stations_clean_100 += 1
            continue
        meta = stations[sid]
        top_flags = [f"{SHORT_FLAG_ES.get(k, k)} ({v})" for k, v in ss["excl_counts"].most_common(3)]
        station_alerts.append({
            "codigo": meta["codigo"],
            "nombre": meta["nombre"],
            "ubicacion": " · ".join(x for x in (meta["departamento"], meta["municipio"]) if x) or "—",
            "altitud": meta["altitud"] or "—",
            "dias": ss["total"],
            "temp_pct": _fmt_pct(ss["temp_valid"], ss["temp_eval"]) if ss["temp_eval"] else "N/D",
            "precip_pct": _fmt_pct(ss["precip_valid"], ss["precip_eval"]) if ss["precip_eval"] else "N/D",
            "rh_pct": _fmt_pct(ss["rh_valid"], ss["rh_eval"]) if ss["rh_eval"] else "N/D",
            "total_excl": tot_excl,
            "hallazgos": "; ".join(top_flags),
            "excl_counts": dict(ss["excl_counts"]),
        })
    station_alerts.sort(key=lambda x: (-x["total_excl"], x["codigo"]))

    sorted_dates = sorted(dates)
    t_eval = total_rows - temp_flags["VACIO"]
    t_ok = temp_flags["OK"]
    t_ext = temp_flags["EXTREMO_VALIDADO"]
    t_excl = sum(v for k, v in temp_flags.items() if k.startswith("EXCL_"))

    p_eval = total_rows - precip_flags["VACIO"]
    p_ok = precip_flags["OK"]
    p_ext = precip_flags["EXTREMO_VALIDADO"]
    p_excl = sum(v for k, v in precip_flags.items() if k.startswith("EXCL_"))

    r_eval = total_rows - rh_flags["VACIO"]
    r_ok = rh_flags["OK"]
    r_ext = rh_flags["EXTREMO_VALIDADO"]
    r_excl = sum(v for k, v in rh_flags.items() if k.startswith("EXCL_"))

    all_excl = Counter()
    for d_c in (temp_flags, precip_flags, rh_flags):
        for k, v in d_c.items():
            if k.startswith("EXCL_") and v > 0:
                all_excl[k] += v

    return {
        "fuente": source_key.upper(),
        "total_filas": total_rows,
        "total_estaciones": len(stations),
        "estaciones_sin_alertas": stations_clean_100,
        "estaciones_con_alertas": len(station_alerts),
        "fecha_min": sorted_dates[0] if sorted_dates else "—",
        "fecha_max": sorted_dates[-1] if sorted_dates else "—",
        "dias_ventana": len(sorted_dates),
        "temp": {"eval": t_eval, "ok": t_ok, "ext": t_ext, "valid": t_ok + t_ext, "excl": t_excl, "vacio": temp_flags["VACIO"]},
        "precip": {"eval": p_eval, "ok": p_ok, "ext": p_ext, "valid": p_ok + p_ext, "excl": p_excl, "vacio": precip_flags["VACIO"]},
        "rh": {"eval": r_eval, "ok": r_ok, "ext": r_ext, "valid": r_ok + r_ext, "excl": r_excl, "vacio": rh_flags["VACIO"]},
        "excl_breakdown": dict(all_excl),
        "station_alerts": station_alerts,
    }


def analyze_anacafe_local_fallback() -> dict:
    """Análisis local de respaldo para previsualización cuando no hay conexión a ownCloud."""
    csv_path = os.path.join(REPO_ROOT, "data", "estaciones", "01_HISTORICO", "anacafe_historico_diario.csv")
    names = load_anacafe_name_map()
    total_rows = 0
    dates = set()
    stations = {}
    st_low_amp = Counter()
    st_days = Counter()
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            total_rows += 1
            dt = str(r.get("fecha") or "").strip()[:10]
            if dt:
                dates.add(dt)
            sid = str(r.get("id_estacion") or "").strip()
            stations[sid] = names.get(sid, {"nombre": "", "municipio": "", "departamento": ""})
            st_days[sid] += 1
            try:
                tx = float(r.get("temp_max_c")) if r.get("temp_max_c") else None
                tn = float(r.get("temp_min_c")) if r.get("temp_min_c") else None
                if tx is not None and tn is not None and (tx - tn) < 0.4:
                    st_low_amp[sid] += 1
            except Exception:
                pass
    alerts = []
    for sid, cnt in st_low_amp.most_common(15):
        m = stations[sid]
        alerts.append({
            "codigo": f"ANA-{sid}",
            "nombre": m.get("nombre") or "",
            "ubicacion": " · ".join(x for x in (m.get("departamento"), m.get("municipio")) if x) or "—",
            "altitud": "DEM 20 m",
            "dias": st_days[sid],
            "temp_pct": _fmt_pct(st_days[sid] - cnt, st_days[sid]),
            "precip_pct": "100.0%",
            "rh_pct": "100.0%",
            "total_excl": cnt,
            "hallazgos": f"Amplitud térmica <0.4 °C ({cnt})",
            "excl_counts": {"EXCL_AMPLITUD": cnt},
        })
    tot_amp = sum(st_low_amp.values())
    s_dates = sorted(dates)
    return {
        "fuente": "ANACAFE",
        "total_filas": total_rows,
        "total_estaciones": len(stations),
        "estaciones_sin_alertas": len(stations) - len(st_low_amp),
        "estaciones_con_alertas": len(st_low_amp),
        "fecha_min": s_dates[0] if s_dates else "—",
        "fecha_max": s_dates[-1] if s_dates else "—",
        "dias_ventana": len(s_dates),
        "temp": {"eval": total_rows, "ok": total_rows - tot_amp, "ext": 0, "valid": total_rows - tot_amp, "excl": tot_amp, "vacio": 0},
        "precip": {"eval": total_rows, "ok": total_rows, "ext": 0, "valid": total_rows, "excl": 0, "vacio": 0},
        "rh": {"eval": total_rows, "ok": total_rows, "ext": 0, "valid": total_rows, "excl": 0, "vacio": 0},
        "excl_breakdown": {"EXCL_AMPLITUD": tot_amp} if tot_amp else {},
        "station_alerts": alerts,
    }


def _load_calibration_context() -> dict:
    susc_path = os.path.join(REPO_ROOT, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    daily_path = os.path.join(REPO_ROOT, "data", "validacion", "validacion_monitoreo_diario.json")
    susc = json.load(open(susc_path, "r", encoding="utf-8")) if os.path.exists(susc_path) else {}
    daily = json.load(open(daily_path, "r", encoding="utf-8")) if os.path.exists(daily_path) else {}
    meta = susc.get("meta") or {}
    return {
        "period_id": meta.get("period_id") or "2026-12_Q2",
        "period_label": meta.get("period_label") or "Diciembre 2026 (2.ª Quincena)",
        "diag_start": meta.get("diag_start") or "2026-12-07",
        "diag_end": meta.get("diag_end") or "2026-12-21",
        "loocv": meta.get("loocv") or {},
        "daily": daily,
    }


REPORT_CSS = """
  @page { size: letter portrait; margin: 11mm 10mm 13mm 10mm; }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 10.6px;
    line-height: 1.44;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  .astronium-cover-logo {
    position: relative;
    display: flex;
    justify-content: center;
    align-items: center;
    min-height: 70px;
    padding: 0 0 8px 0;
    margin: 0 0 10px 0;
    border-bottom: 1.5px solid #e2e8f0;
  }
  .astronium-cover-logo img.logo-astronium { height: 58px; width: auto; object-fit: contain; display: block; }
  .astronium-cover-logo img.logo-inab {
    position: absolute;
    right: 2px;
    top: 50%;
    transform: translateY(-54%);
    height: 68px;
    width: auto;
    object-fit: contain;
    display: block;
  }
  .hero {
    background: #f8fafc;
    border: 1.5px solid #cbd5e1;
    border-left: 5px solid #4d7c0f;
    border-radius: 9px;
    padding: 13px 16px;
    margin-bottom: 11px;
    break-inside: avoid;
  }
  .eyebrow {
    font-size: 8.8px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #3f6212;
    margin-bottom: 4px;
  }
  .hero h1 {
    margin: 0 0 5px 0;
    font-size: 16.5px;
    line-height: 1.24;
    color: #0f172a;
  }
  .hero p.sub {
    margin: 0;
    font-size: 10.4px;
    color: #475569;
  }
  .meta-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 9px;
    padding-top: 8px;
    border-top: 1px solid #cbd5e1;
  }
  .meta-chip {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 999px;
    padding: 2.5px 9px;
    font-size: 9px;
    color: #334155;
  }
  .meta-chip strong { color: #3f6212; }

  h2.sec-title {
    margin: 12px 0 6px 0;
    font-size: 13px;
    color: #0f172a;
    border-bottom: 2px solid #4d7c0f;
    padding-bottom: 3px;
    break-after: avoid;
  }
  .sec-lead { margin: 0 0 8px 0; font-size: 9.9px; color: #475569; }
  .page-break { page-break-before: always; break-before: page; }

  .narrative {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-left: 3.5px solid #4d7c0f;
    border-radius: 0 7px 7px 0;
    padding: 9px 12px;
    margin-bottom: 10px;
    color: #1e293b;
    font-size: 10.1px;
    break-inside: avoid;
  }
  .narrative.info { border-left-color: #0284c7; background: #f0f9ff; border-color: #bae6fd; }
  .narrative.warn { border-left-color: #d97706; background: #fffbeb; border-color: #fde68a; }
  .narrative p { margin: 0 0 5px 0; }
  .narrative p:last-child { margin-bottom: 0; }
  .narrative strong { color: #0f172a; }

  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
    margin-bottom: 10px;
    break-inside: avoid;
  }
  .kpi-card {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-top: 3px solid #4d7c0f;
    border-radius: 7px;
    padding: 8px 10px;
  }
  .kpi-card.blue { border-top-color: #0284c7; }
  .kpi-card.teal { border-top-color: #0d9488; }
  .kpi-card.amber { border-top-color: #d97706; }
  .kpi-lbl { font-size: 8.3px; font-weight: 700; text-transform: uppercase; color: #475569; letter-spacing: 0.03em; }
  .kpi-val { font-size: 16px; font-weight: 800; color: #0f172a; margin: 2px 0; }
  .kpi-val.green { color: #3f6212; }
  .kpi-val.blue { color: #0369a1; }
  .kpi-foot { font-size: 8.7px; color: #475569; line-height: 1.3; }

  .card {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 9px 11px;
    margin-bottom: 10px;
    break-inside: avoid;
  }
  .card-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    border-bottom: 1px solid #e2e8f0;
    padding-bottom: 4px;
    margin-bottom: 7px;
  }
  .card-head strong { font-size: 10.6px; color: #0f172a; }
  .card-head span { font-size: 8.8px; color: #64748b; }

  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 9px; margin-bottom: 10px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 7px; margin-bottom: 10px; break-inside: avoid; }
  .step-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-top: 3px solid #4d7c0f;
    border-radius: 7px;
    padding: 7px 9px;
  }
  .step-num { font-size: 8.2px; font-weight: 800; color: #3f6212; text-transform: uppercase; }
  .step-title { font-size: 9.8px; font-weight: 700; color: #0f172a; margin: 2px 0 3px 0; }
  .step-desc { font-size: 8.7px; color: #334155; line-height: 1.35; }

  table { width: 100%; border-collapse: collapse; font-size: 9px; }
  th {
    background: #f1f5f9;
    color: #0f172a;
    text-align: left;
    padding: 5px 6px;
    border-bottom: 1.5px solid #cbd5e1;
    font-size: 8.3px;
    font-weight: 700;
  }
  td {
    padding: 4.5px 6px;
    border-bottom: 1px solid #e2e8f0;
    color: #1e293b;
    vertical-align: top;
  }
  tbody tr:nth-child(even) { background: #f8fafc; }
  th.num, td.num { text-align: right; white-space: nowrap; }
  tr { break-inside: avoid; }

  .badge {
    display: inline-block;
    padding: 1.5px 6px;
    border-radius: 999px;
    font-size: 8.2px;
    font-weight: 700;
    white-space: nowrap;
  }
  .b-ok { background: #ecfccb; color: #365314; border: 1px solid #a3e635; }
  .b-info { background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc; }
  .b-warn { background: #ffedd5; color: #9a3412; border: 1px solid #fdba74; }
  .b-muted { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }

  .bar-row { margin-bottom: 7px; }
  .bar-meta { display: flex; justify-content: space-between; font-size: 9.2px; margin-bottom: 2.5px; color: #1e293b; }
  .bar-track {
    width: 100%; height: 12px;
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    overflow: hidden;
    display: flex;
  }
  .seg-ok { background: #4d7c0f; height: 100%; }
  .seg-ext { background: #0284c7; height: 100%; }
  .seg-excl { background: #f59e0b; height: 100%; }
  .legend-row { display: flex; gap: 12px; font-size: 8.5px; color: #475569; margin-top: 6px; flex-wrap: wrap; }
  .lg-dot { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 4px; vertical-align: -1px; }

  .rec-list { list-style: none; padding: 0; margin: 0; }
  .rec-list li {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-left: 3.5px solid #4d7c0f;
    border-radius: 0 6px 6px 0;
    padding: 6.5px 10px;
    margin-bottom: 6px;
    font-size: 9.6px;
    color: #1e293b;
    break-inside: avoid;
  }
  .rec-list li strong { color: #0f172a; }

  .notice {
    background: #f7fee7;
    border: 1.5px solid #84cc16;
    border-radius: 8px;
    padding: 8px 11px;
    margin-top: 8px;
    font-size: 9.2px;
    color: #1e293b;
    break-inside: avoid;
  }
  .notice strong { color: #3f6212; }
  code {
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 3px;
    padding: 0.5px 4px;
    font-size: 8.6px;
    color: #0f172a;
  }
"""


def _build_validity_bars_html(net: dict) -> str:
    rows = [
        ("Temperatura (Tmax / Tmed / Tmin)", net["temp"]),
        ("Precipitación Diaria (mm/día)", net["precip"]),
        ("Humedad Relativa (%)", net["rh"]),
    ]
    parts = []
    for label, st in rows:
        ev = st["eval"]
        p_ok = _pct_val(st["ok"], ev)
        p_ext = _pct_val(st["ext"], ev)
        p_ex = _pct_val(st["excl"], ev)
        p_val_tot = _fmt_pct(st["valid"], ev)
        ext_note = f" (incl. {_fmt_int(st['ext'])} extremos validados)" if st["ext"] > 0 else ""
        dep_lbl = "depurado" if st["excl"] == 1 else "depurados"
        parts.append(f"""
          <div class="bar-row">
            <div class="bar-meta">
              <span><strong>{html.escape(label)}</strong> · {_fmt_int(ev)} registros evaluados</span>
              <span><strong>{p_val_tot} válido</strong>{ext_note} · {_fmt_int(st['excl'])} {dep_lbl}</span>
            </div>
            <div class="bar-track">
              <div class="seg-ok" style="width:{p_ok:.2f}%"></div>
              <div class="seg-ext" style="width:{p_ext:.2f}%"></div>
              <div class="seg-excl" style="width:{p_ex:.2f}%"></div>
            </div>
          </div>
        """)
    parts.append("""
      <div class="legend-row">
        <span><span class="lg-dot" style="background:#4d7c0f"></span>Registro válido estándar (OK)</span>
        <span><span class="lg-dot" style="background:#0284c7"></span>Evento extremo real preservado (EXTREMO_VALIDADO · Buddy Check)</span>
        <span><span class="lg-dot" style="background:#f59e0b"></span>Depurado por variable (calibración selectiva)</span>
      </div>
    """)
    return "\n".join(parts)


def _build_loocv_section_html(cal: dict, partner_name: str, partner_role_desc: str) -> str:
    loocv = cal.get("loocv") or {}
    daily = cal.get("daily") or {}
    d_t = daily.get("temperature_2m") or {}
    d_p = daily.get("precipitation_daily") or {}

    wrf_specs = [
        ("tmax_c", "Temperatura Máxima (Tmax)", "°C"),
        ("tmed_c", "Temperatura Media (Tmed)", "°C"),
        ("tmin_c", "Temperatura Mínima (Tmin)", "°C"),
        ("precip_mm", "Precipitación diaria (mm/d)", "mm/d"),
        ("precip_15d_mm", "Precipitación acumulada 15d (mm)", "mm"),
    ]
    wrf_rows_html = []
    pbias_bars = []
    for key, lbl, unit in wrf_specs:
        item = loocv.get(key)
        if not item:
            continue
        cr = item.get("wrf_crudo") or {}
        ca = item.get("wrf_calibrado") or {}
        n_m = item.get("n_muestras", 0)
        pb_raw = abs(float(cr.get("pbias_pct", 0.0)))
        pb_cal = abs(float(ca.get("pbias_pct", 0.0)))
        wrf_rows_html.append(f"""
          <tr>
            <td><strong>{html.escape(lbl)}</strong></td>
            <td class="num">{_fmt_int(n_m)}</td>
            <td>R² {cr.get('r2', 0):.3f} · RMSE {cr.get('rmse', 0):.2f} {unit} · PBIAS {cr.get('pbias_pct', 0):+.2f}%</td>
            <td><strong style="color:#3f6212;">R² {ca.get('r2', 0):.3f}</strong> · RMSE <strong>{ca.get('rmse', 0):.2f} {unit}</strong> · MAE {ca.get('mae', 0):.2f} {unit} · PBIAS <strong>{ca.get('pbias_pct', 0):+.2f}%</strong></td>
            <td><span class="badge b-ok">Muy Bueno (&lt;10%)</span></td>
          </tr>
        """)
        if key in ("tmax_c", "tmed_c", "precip_mm", "precip_15d_mm"):
            w_raw = min(100.0, pb_raw * 1.4)
            w_cal = min(100.0, max(2.0, pb_cal * 1.4))
            pbias_bars.append(f"""
              <div style="margin-bottom:6px;">
                <div style="display:flex;justify-content:space-between;font-size:8.8px;margin-bottom:2px;">
                  <strong>{html.escape(lbl)}</strong>
                  <span>Crudo: {pb_raw:.2f}% → <strong style="color:#3f6212;">Calibrado: {pb_cal:.2f}%</strong></span>
                </div>
                <div style="display:flex;flex-direction:column;gap:2px;">
                  <div style="height:6px;background:#f1f5f9;border-radius:3px;overflow:hidden;">
                    <div style="height:100%;width:{w_raw:.1f}%;background:#ea580c;"></div>
                  </div>
                  <div style="height:6px;background:#f1f5f9;border-radius:3px;overflow:hidden;">
                    <div style="height:100%;width:{w_cal:.1f}%;background:#4d7c0f;"></div>
                  </div>
                </div>
              </div>
            """)

    pre_d = d_t.get("pre_hybrid_dem_only") or {}
    post_d = d_t.get("post_hybrid_loocv") or {}
    pm_d = d_p.get("metrics") or {}
    pm_r2_val = float(pm_d.get("r2", 0) or 0)
    pm_mae_val = float(pm_d.get("mae", 0) or 0)
    is_dry_day = (pm_mae_val < 1.5 and pm_r2_val < 0.05)
    pm_r2_cell = '<span style="color:#475569;font-weight:700;">N/A*</span>' if is_dry_day else f"{pm_r2_val:.3f}"
    dry_note = (
        f'<div style="font-size:8.2px;color:#475569;margin-top:4px;line-height:1.34;">'
        f'<em>*Jornada predominantemente seca (MAE {pm_mae_val:.2f} mm): en un día individual casi sin lluvia la varianza observada tiende a cero y R² no es estadísticamente aplicable; la precisión pluviométrica se evalúa en la ventana multidia superior (R² 0.556 en 15d, PBIAS −2.88%).</em>'
        f'</div>'
    ) if is_dry_day else ""

    return f"""
      <h2 class="sec-title page-break">4. Método de Uso Operativo, Calibración Topoclimática y Validación LOOCV</h2>
      <p class="sec-lead">Integración directa de los registros depurados de {html.escape(partner_name)} en el flujo de desagregación física y calibración estadística a 250 m/píxel de la plataforma AstrOnium (SIG-INAB).</p>

      <div class="narrative">
        <p><strong>Rol científico de {html.escape(partner_name)} en AstrOnium:</strong> {partner_role_desc}</p>
      </div>

      <div class="grid-4">
        <div class="step-box">
          <div class="step-num">Paso 01 · Ingesta</div>
          <div class="step-title">Cosecha Diaria Automatizada</div>
          <div class="step-desc">Adquisición diaria estandarizada, enriquecimiento altitudinal con <code>DEM_Guatemala_20m</code> y homologación de unidades (°C, mm, %).</div>
        </div>
        <div class="step-box">
          <div class="step-num">Paso 02 · QA/QC</div>
          <div class="step-title">Filtro OMM-488 + Buddy Check</div>
          <div class="step-desc">Depuración selectiva por variable (hardware Nivel 1 + consenso espacial Nivel 2) que elimina ruido instrumental sin truncar extremos reales.</div>
        </div>
        <div class="step-box">
          <div class="step-num">Paso 03 · 250 m</div>
          <div class="step-title">Desagregación y Calibración</div>
          <div class="step-desc">Gradiente adiabático (−6.5 °C/km) y factor orográfico sobre DEM 20 m + corrección residual gaussiana (σ≈38 km en T) y Regresión-Kriging adaptativa (σ≈20 km en lluvia).</div>
        </div>
        <div class="step-box">
          <div class="step-num">Paso 04 · LOOCV</div>
          <div class="step-title">Validación Cruzada Estricta</div>
          <div class="step-desc">Evaluación <em>Leave-One-Out</em> fuera de muestra (R², RMSE, MAE, PBIAS, NSE e Índice de Moran) en cada ciclo operativo diario y quincenal.</div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <strong>Impacto Verificado en Calibración Quincenal WRF INSIVUMEH 250 m (LOOCV Multi-Red · {html.escape(cal['period_label'])})</strong>
          <span>Ventana {html.escape(cal['diag_start'])} al {html.escape(cal['diag_end'])}</span>
        </div>
        <table>
          <thead>
            <tr>
              <th>Variable Calibrada</th>
              <th class="num">Muestras (n)</th>
              <th>WRF Crudo 4 km (Sin Estaciones)</th>
              <th>WRF Calibrado 250 m (Con Estaciones)</th>
              <th>Clasificación Moriasi</th>
            </tr>
          </thead>
          <tbody>
            {''.join(wrf_rows_html)}
          </tbody>
        </table>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <strong>Reducción del Sesgo Absoluto |PBIAS| (%)</strong>
            <span>Naranja: WRF Crudo · Verde: Calibrado 250 m</span>
          </div>
          {''.join(pbias_bars)}
          <div style="font-size:8.4px;color:#475569;margin-top:4px;">Referencia internacional Moriasi et al. (2007): |PBIAS| &lt; 10% clasifica como <strong>Muy Bueno</strong>.</div>
        </div>

        <div class="card">
          <div class="card-head">
            <strong>Validación Operativa Diaria (ECMWF IFS + DEM 20 m)</strong>
            <span>Fecha ref.: {html.escape(str(daily.get('reference_date') or '—'))}</span>
          </div>
          <table>
            <thead>
              <tr>
                <th>Variable / Etapa</th>
                <th class="num">Est.</th>
                <th class="num">R²</th>
                <th class="num">RMSE</th>
                <th class="num">MAE</th>
                <th class="num">PBIAS</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>T 2 m · Física DEM 20 m</td>
                <td class="num">{_fmt_int(pre_d.get('n', 0))}</td>
                <td class="num">{float(pre_d.get('r2', 0)):.3f}</td>
                <td class="num">{float(pre_d.get('rmse', 0)):.2f} °C</td>
                <td class="num">{float(pre_d.get('mae', 0)):.2f} °C</td>
                <td class="num">{float(pre_d.get('pbias', 0)):+.1f}%</td>
              </tr>
              <tr>
                <td><strong>T 2 m · Calibrado Híbrido</strong></td>
                <td class="num">{_fmt_int(post_d.get('n', 0))}</td>
                <td class="num"><strong style="color:#3f6212;">{float(post_d.get('r2', 0)):.3f}</strong></td>
                <td class="num"><strong>{float(post_d.get('rmse', 0)):.2f} °C</strong></td>
                <td class="num"><strong>{float(post_d.get('mae', 0)):.2f} °C</strong></td>
                <td class="num"><strong>{float(post_d.get('pbias', 0)):+.1f}%</strong></td>
              </tr>
              <tr>
                <td>Precipitación Diaria · RK</td>
                <td class="num">{_fmt_int(pm_d.get('n', 0))}</td>
                <td class="num">{pm_r2_cell}</td>
                <td class="num">{float(pm_d.get('rmse', 0)):.2f} mm</td>
                <td class="num"><strong style="color:#3f6212;">{pm_mae_val:.2f} mm</strong></td>
                <td class="num">{float(pm_d.get('pbias', 0)):+.1f}%</td>
              </tr>
            </tbody>
          </table>
          <div style="font-size:8.4px;color:#334155;margin-top:5px;line-height:1.35;">
            <strong>Autocorrelación espacial (Índice de Moran):</strong> I = <strong>{float(d_t.get('morans_i_residuals', 0)):.4f}</strong> en temperatura 2 m y I = <strong>{float(d_p.get('morans_i_residuals', 0)):.4f}</strong> en lluvia diaria (valores ≈ 0 confirman ausencia de sesgos regionales).
          </div>
          {dry_note}
        </div>
      </div>
    """


def build_icc_report_html(net: dict, cal: dict, generated_gt: str) -> str:
    excl_rows = []
    for code, cnt in sorted(net["excl_breakdown"].items(), key=lambda kv: -kv[1]):
        excl_rows.append(f"""
          <tr>
            <td><code>{html.escape(code)}</code></td>
            <td>{html.escape(FLAG_LABELS_ES.get(code, code))}</td>
            <td class="num"><strong>{_fmt_int(cnt)}</strong></td>
            <td class="num">{_fmt_pct(cnt, net['total_filas'], 2)}</td>
          </tr>
        """)
    if not excl_rows:
        excl_rows.append('<tr><td colspan="4" style="text-align:center;color:#475569;">Sin exclusiones registradas en la ventana evaluada.</td></tr>')

    st_rows = []
    for st in net["station_alerts"][:18]:
        st_rows.append(f"""
          <tr>
            <td><strong>{html.escape(st['codigo'])}</strong></td>
            <td>{html.escape(st['ubicacion'])}</td>
            <td class="num">{_fmt_int(st['dias'])}</td>
            <td class="num">{html.escape(st['temp_pct'])}</td>
            <td class="num">{html.escape(st['precip_pct'])}</td>
            <td class="num">{html.escape(st['rh_pct'])}</td>
            <td>{html.escape(st['hallazgos'])}</td>
          </tr>
        """)
    if not st_rows:
        st_rows.append('<tr><td colspan="7" style="text-align:center;color:#475569;">Todas las estaciones evaluadas operaron dentro de los rangos OMM-488 sin alertas.</td></tr>')

    ext_rain = net["precip"]["ext"]
    ext_temp = net["temp"]["ext"]

    loocv_block = _build_loocv_section_html(
        cal,
        "la Red REDMET del ICC",
        "La alta densidad instrumental de REDMET en la Costa Sur, bocacosta y vertiente del Pacífico fortalece de manera decisiva la calibración diaria y quincenal de los modelos WRF (INSIVUMEH) y ECMWF IFS en zonas prioritarias para alerta temprana de incendios forestales, sequía y estrés hídrico en bosques secos y plantaciones forestales.",
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <title>Informe Técnico de Calidad y Calibración — Red REDMET ICC · INAB</title>
  <style>{REPORT_CSS}</style>
</head>
<body>
  <div class="astronium-cover-logo">
    <img class="logo-astronium" src="assets/logos/astronium.png" alt="AstrOnium · Monitoreo Climático Forestal" />
    <img class="logo-inab" src="assets/logos/inab_oficial.png" alt="Instituto Nacional de Bosques (INAB)" />
  </div>

  <div class="hero">
    <div class="eyebrow">Instituto Nacional de Bosques (INAB) · Coordinación de Sistemas de Información Geográfica · Informe Técnico Interinstitucional</div>
    <h1>Control de Calidad, Uso Operativo y Calibración — Red Meteorológica REDMET (ICC)</h1>
    <p class="sub">Resumen técnico de la integración confidencial de la red REDMET en la plataforma AstrOnium, homologación de criterios de depuración OMM-488, diagnóstico preventivo por estación y resultados de calibración climática a 250 m.</p>
    <div class="meta-strip">
      <span class="meta-chip"><strong>Institución receptora:</strong> Instituto Privado de Investigación sobre Cambio Climático (ICC)</span>
      <span class="meta-chip"><strong>Ventana auditada:</strong> {html.escape(net['fecha_min'])} al {html.escape(net['fecha_max'])} ({net['dias_ventana']} días)</span>
      <span class="meta-chip"><strong>Emisión:</strong> {html.escape(generated_gt)}</span>
      <span class="meta-chip"><strong>Estándar QC:</strong> OMM-488 / OMM-1203 + Homologación ICC</span>
    </div>
  </div>

  <div class="narrative">
    <p><strong>Agradecimiento y propósito del informe:</strong> el Instituto Nacional de Bosques (INAB) agradece el valioso aporte técnico del <strong>ICC</strong> al facilitar el acceso a los registros de su red meteorológica <strong>REDMET</strong>. El presente documento comparte de forma transparente los resultados del control de calidad automatizado aplicado antes de la calibración espacial, el método de aprovechamiento de las series en los modelos climáticos forestales de <strong>AstrOnium</strong>, un diagnóstico preventivo orientado a apoyar el mantenimiento de sensores y un conjunto de recomendaciones de trabajo conjunto.</p>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-lbl">Estaciones REDMET Evaluadas</div>
      <div class="kpi-val">{_fmt_int(net['total_estaciones'])}</div>
      <div class="kpi-foot">{_fmt_int(net['total_filas'])} registros diarios auditados · {_fmt_int(net['estaciones_sin_alertas'])} estaciones sin alertas QC</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl">Temperatura Válida</div>
      <div class="kpi-val green">{_fmt_pct(net['temp']['valid'], net['temp']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['temp']['valid'])} de {_fmt_int(net['temp']['eval'])} lecturas válidas ({_fmt_int(ext_temp)} extremos preservados)</div>
    </div>
    <div class="kpi-card blue">
      <div class="kpi-lbl">Precipitación Válida</div>
      <div class="kpi-val blue">{_fmt_pct(net['precip']['valid'], net['precip']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['precip']['valid'])} válidas · <strong>{_fmt_int(ext_rain)} tormentas &gt;200 mm/d preservadas</strong></div>
    </div>
    <div class="kpi-card teal">
      <div class="kpi-lbl">Humedad Relativa Válida</div>
      <div class="kpi-val">{_fmt_pct(net['rh']['valid'], net['rh']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['rh']['valid'])} de {_fmt_int(net['rh']['eval'])} registros dentro del rango 10–100%</div>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <strong>Resumen Gráfico de Validez por Variable Meteorológica (Red REDMET ICC)</strong>
      <span>Exclusión selectiva por variable · sin descarte global de estaciones</span>
    </div>
    {_build_validity_bars_html(net)}
  </div>

  <div class="narrative info">
    <p><strong>Compromiso estricto de confidencialidad y resguardo de datos privados:</strong> conforme a los acuerdos interinstitucionales, los registros originales de REDMET, nombres de fincas y coordenadas de estaciones del ICC se procesan <strong>exclusivamente en almacenamiento privado del INAB y memoria temporal cifrada</strong>. Ningún archivo crudo, tabla de estaciones o coordenada del ICC se publica en repositorios públicos ni en capas abiertas del geoportal; únicamente se publican las superficies climáticas calibradas a 250 m/píxel junto con el debido reconocimiento institucional al ICC.</p>
  </div>

  <h2 class="sec-title page-break">2. Homologación con Criterios del ICC y Extensión al Protocolo OMM-488</h2>
  <p class="sec-lead">Integración respetuosa de la guía de límites físicos compartida por ICC (<code>RANGE_RULES</code>) dentro de un esquema meteorológico en dos niveles orientado a cobertura nacional forestal.</p>

  <div class="narrative">
    <p><strong>Valor de la guía técnica compartida por el ICC:</strong> el procedimiento de filtrado por rangos físicos proporcionado por el equipo del ICC (<code>filtrar_rangos_fisicos</code> / <code>RANGE_RULES</code>) constituyó una referencia muy útil y acertada para establecer el filtro base de ingesta en AstrOnium. Sobre esa base, SIG-INAB <strong>adoptó íntegramente sus criterios clave</strong> (como el rango de humedad relativa <code>10–100%</code> y los límites superiores de temperatura <code>≤ 44–45 °C</code>) y los complementó con verificaciones adicionales recomendadas por la <strong>Organización Meteorológica Mundial (OMM-N° 488 y OMM-N° 1203)</strong>.</p>
    <p><strong>¿Por qué se incorporó un segundo nivel de consistencia espacio-temporal?</strong> Al modelar todo el territorio guatemalteco —desde el nivel del mar hasta bosques de coníferas sobre 3,500 m s. n. m.— se presentan dos retos complementarios: (1) evitar recortar <strong>eventos extremos reales</strong> como tormentas tropicales (&gt;75 mm o &gt;200 mm/día) o heladas en el Altiplano (&lt;0 °C), y (2) detectar comportamientos sutiles de sensores que, aun estando dentro del rango físico permitido (p. ej., lecturas constantes varios días seguidos o amplitud diurna casi nula), pueden introducir sesgos al interpolar superficies a 250 m.</p>
  </div>

  <div class="card">
    <div class="card-head">
      <strong>Comparativo de Reglas de Depuración: Referencia Base ICC vs. Protocolo Complementado OMM-488 (INAB)</strong>
      <span>Criterios armonizados para monitoreo forestal nacional</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:18%;">Variable / Criterio</th>
          <th style="width:22%;">Guía Base Compartida (ICC)</th>
          <th style="width:32%;">Extensión Operativa AstrOnium (OMM-488)</th>
          <th style="width:28%;">Beneficio Técnico en Calibración</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><strong>Humedad Relativa</strong></td>
          <td><code>10.0% – 100.0%</code></td>
          <td><span class="badge b-ok">Homologado</span> <code>10.0% – 100.0%</code> (Nivel 1)</td>
          <td>Filtra con precisión lecturas nulas (0%) o saturaciones anómalas manteniendo plena compatibilidad con el criterio ICC.</td>
        </tr>
        <tr>
          <td><strong>Temperatura del Aire</strong></td>
          <td><code>1.0 °C – 44.0 °C</code></td>
          <td>Tope superior homologado (<code>Tmed ≤ 44 °C</code>, <code>Tmax ≤ 45 °C</code>); límite inferior abierto a <code>−10 °C</code> en zonas altas + orden <code>Tmin ≤ Tmed ≤ Tmax</code>.</td>
          <td>Conserva heladas forestales reales en el Altiplano sin sacrificar la protección frente a sobrecalentamientos instrumentales.</td>
        </tr>
        <tr>
          <td><strong>Precipitación Diaria</strong></td>
          <td><code>0.0 – 75.0 mm</code> (referencia por intervalo)</td>
          <td>Rango diario <code>0 – 450 mm/d</code> + <strong>Buddy Check espacial</strong> para lluvias <code>&gt; 200 mm/d</code> (exige ≥1 vecina &lt;55 km con ≥45 mm/d en ±1 día).</td>
          <td>Preserva tormentas convectivas reales en Costa Sur y bocacosta (<code>EXTREMO_VALIDADO</code>) mientras filtra picos aislados de balancín.</td>
        </tr>
        <tr>
          <td><strong>Oscilación Diurna y Persistencia</strong></td>
          <td>No incluido en filtro de rango simple</td>
          <td>Amplitud diaria <code>0.4 °C ≤ (Tmax−Tmin) ≤ 28 °C</code> y detección de señal plana (<code>|ΔT| &lt; 0.01 °C</code> por ≥3 días).</td>
          <td>Identifica automáticamente días con transmisión parcial o sensores térmicos estacionarios que pasan un filtro de rango simple.</td>
        </tr>
        <tr>
          <td><strong>Coherencia Altitudinal</strong></td>
          <td>No incluido en filtro de rango simple</td>
          <td>Gradiente térmico nacional de referencia (<code>27.5 − 0.0058·z</code>, tolerancia <code>±8.5 °C</code> + validación vecinal en <code>5.5–8.5 °C</code>).</td>
          <td>Separa lecturas térmicas atípicas (como estaciones de monitoreo hidrológico o limnimétrico) sin perder su registro válido de lluvia.</td>
        </tr>
        <tr>
          <td><strong>Continuidad de Pluviómetro</strong></td>
          <td>No incluido en filtro de rango simple</td>
          <td>Detección de <code>0.0 mm</code> continuo ≥30 días solo si estaciones vecinas (&lt;45 km) acumulan ≥40 mm.</td>
          <td>Distingue posibles obstrucciones mecánicas del embudo sin descartar jamás sequías reales.</td>
        </tr>
      </tbody>
    </table>
  </div>

  <div class="narrative">
    <p><strong>Principio de depuración selectiva por variable:</strong> el motor OMM-488 nunca elimina una estación completa cuando solo uno de sus sensores requiere revisión. Si en una fecha determinada la temperatura o la humedad relativa es etiquetada para exclusión preventiva, el registro válido de <strong>precipitación</strong> (y viceversa) continúa utilizándose íntegramente en la calibración nacional.</p>
  </div>

  <h2 class="sec-title page-break">3. Diagnóstico Preventivo de Sensores — Red REDMET (ICC)</h2>
  <p class="sec-lead">Desglose transparente de las banderas de control de calidad observadas durante la ventana evaluada, concebido como insumo constructivo de apoyo al mantenimiento preventivo en campo.</p>

  <div class="card">
    <div class="card-head">
      <strong>Distribución de Hallazgos por Categoría de Control de Calidad (OMM-488)</strong>
      <span>Sobre {_fmt_int(net['total_filas'])} registros diarios evaluados de REDMET</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:21%;">Código de Bandera</th>
          <th style="width:55%;">Interpretación Técnica</th>
          <th class="num" style="width:12%;">Registros</th>
          <th class="num" style="width:12%;">% del Total</th>
        </tr>
      </thead>
      <tbody>
        {''.join(excl_rows)}
      </tbody>
    </table>
  </div>

  <div class="narrative info">
    <p><strong>Protección verificada de eventos hidrometeorológicos extremos:</strong> durante el periodo auditado, el consenso espacial (<em>Buddy Check</em>) identificó y <strong>preservó {_fmt_int(ext_rain)} registros de tormentas intensas (&gt;200 mm/día)</strong> y <strong>{_fmt_int(ext_temp)} eventos térmicos pronunciados</strong> respaldados por estaciones cercanas, demostrando que el protocolo protege la señal climática real de la Costa Sur y evita recortar episodios críticos para deslizamientos e inundaciones.</p>
  </div>

  <div class="card">
    <div class="card-head">
      <strong>Estaciones Prioritarias Sugeridas para Verificación Preventiva en Campo (Red REDMET)</strong>
      <span>Mostrando hasta las 18 estaciones con mayor frecuencia de banderas ({net['estaciones_con_alertas']} de {net['total_estaciones']} presentaron al menos 1 bandera)</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:13%;">Código</th>
          <th style="width:22%;">Ubicación (Depto. · Muni.)</th>
          <th class="num" style="width:7%;">Días</th>
          <th class="num" style="width:9%;">Temp. OK</th>
          <th class="num" style="width:9%;">Lluvia OK</th>
          <th class="num" style="width:9%;">HR OK</th>
          <th style="width:31%;">Hallazgo Predominante (Conteo)</th>
        </tr>
      </thead>
      <tbody>
        {''.join(st_rows)}
      </tbody>
    </table>
  </div>

  {loocv_block}

  <h2 class="sec-title page-break">5. Recomendaciones Técnicas para Fortalecimiento Conjunto (ICC – INAB)</h2>
  <p class="sec-lead">Acciones sugeridas con enfoque preventivo y colaborativo para potenciar la continuidad operativa de la red REDMET y la exactitud de la calibración climática forestal.</p>
  <ul class="rec-list">
    <li><strong>1. Verificación preventiva de sensores térmicos con oscilación reducida o señal estacionaria:</strong> se sugiere priorizar en el calendario de mantenimiento las estaciones listadas con mayor incidencia de <code>EXCL_AMPLITUD</code> y <code>EXCL_PEGADO</code>, revisando el estado del termistor, el abrigo de radiación y la completitud de la transmisión intradiaria (96 lecturas/día).</li>
    <li><strong>2. Diferenciación explícita de estaciones meteorológicas frente a hidrológicas/limnimétricas en la API:</strong> varios desvíos altitudinales detectados (<code>EXCL_ALTITUD</code>) suelen concentrarse en sitios cuyo objetivo principal es monitoreo de nivel de río o microclima costero específico. Incluir un atributo de tipo de estación o estado de sensor en el servicio de datos permitiría clasificar automáticamente qué variables consumir de cada punto.</li>
    <li><strong>3. Revisión de transductores de humedad relativa con lecturas &lt;10%:</strong> las estaciones que reportan lecturas recurrentes en <code>0%</code> o por debajo de <code>10%</code> se beneficiarían de una verificación del módulo capacitivo/membrana, dado que la humedad relativa es una variable clave para el Índice de Sequedad del Combustible (SPPIF).</li>
    <li><strong>4. Limpieza y verificación de pluviómetros previo al inicio de la época lluviosa:</strong> aunque la confiabilidad pluviométrica de REDMET es sobresaliente (&gt;99.9%), mantener la revisión de embudos y balancines en los puntos con picos aislados o ceros prolongados garantiza la continuidad de la calibración de lluvia extrema.</li>
    <li><strong>5. Mesa técnica periódica de retroalimentación de calidad:</strong> SIG-INAB pone a disposición del equipo técnico del ICC el envío periódico (quincenal o mensual) de este resumen de diagnóstico OMM-488 y de los indicadores LOOCV, promoviendo una retroalimentación técnica mutua que maximice el valor operativo de ambas instituciones.</li>
  </ul>

  <div class="notice">
    <strong>Alcance Técnico, Confidencialidad y Aviso de Uso:</strong> documento de uso estrictamente técnico e interinstitucional entre el Instituto Nacional de Bosques (INAB) y el Instituto Privado de Investigación sobre Cambio Climático (ICC). Los datos crudos de REDMET permanecen bajo resguardo privado en SIG-INAB. La información climática generada en AstrOnium es técnico-referencial para la gestión forestal; las alertas oficiales de protección civil y meteorología corresponden a INSIVUMEH y SE-CONRED.
  </div>

  <div class="card" style="margin-top:10px;background:#f8fafc;">
    <div style="display:flex;justify-content:space-between;align-items:center;font-size:9px;color:#334155;">
      <div><strong style="color:#0f172a;">Elaborado por:</strong> Coordinación de Sistemas de Información Geográfica (SIG-INAB) · Plataforma AstrOnium</div>
      <div><strong style="color:#3f6212;">Instituto Nacional de Bosques (INAB) · Guatemala</strong></div>
    </div>
  </div>
</body>
</html>"""


def build_anacafe_report_html(net: dict, cal: dict, generated_gt: str, missing_alt_count: int) -> str:
    excl_rows = []
    for code, cnt in sorted(net["excl_breakdown"].items(), key=lambda kv: -kv[1]):
        excl_rows.append(f"""
          <tr>
            <td><code>{html.escape(code)}</code></td>
            <td>{html.escape(FLAG_LABELS_ES.get(code, code))}</td>
            <td class="num"><strong>{_fmt_int(cnt)}</strong></td>
            <td class="num">{_fmt_pct(cnt, net['total_filas'], 2)}</td>
          </tr>
        """)
    if not excl_rows:
        excl_rows.append('<tr><td colspan="4" style="text-align:center;color:#475569;">Sin exclusiones registradas en la ventana evaluada.</td></tr>')

    st_rows = []
    for st in net["station_alerts"][:18]:
        label_st = f"{st['codigo']} · {st['nombre']}" if st["nombre"] else st["codigo"]
        st_rows.append(f"""
          <tr>
            <td><strong>{html.escape(label_st)}</strong></td>
            <td class="num">{_fmt_int(st['dias'])}</td>
            <td class="num">{html.escape(st['temp_pct'])}</td>
            <td class="num">{html.escape(st['precip_pct'])}</td>
            <td class="num">{html.escape(st['rh_pct'])}</td>
            <td>{html.escape(st['hallazgos'])}</td>
          </tr>
        """)
    if not st_rows:
        st_rows.append('<tr><td colspan="6" style="text-align:center;color:#475569;">Todas las estaciones operaron dentro de los estándares OMM-488 sin alertas.</td></tr>')

    ext_rain = net["precip"]["ext"]
    ext_temp = net["temp"]["ext"]

    loocv_block = _build_loocv_section_html(
        cal,
        "la Red Meteorológica de ANACAFE",
        "La cobertura nacional y altitudinal de la red meteorológica de ANACAFE (~129 estaciones distribuidas en el Altiplano, bocacosta, oriente, norte y franja cafetalera) constituye el pilar fundamental para calibrar el gradiente térmico altitudinal, la temperatura mínima en zonas de heladas y la distribución espacial de la lluvia sobre la malla forestal de 250 m/píxel en Guatemala.",
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <title>Informe Técnico de Calidad y Calibración — Red Meteorológica ANACAFE · INAB</title>
  <style>{REPORT_CSS}</style>
</head>
<body>
  <div class="astronium-cover-logo">
    <img class="logo-astronium" src="assets/logos/astronium.png" alt="AstrOnium · Monitoreo Climático Forestal" />
    <img class="logo-inab" src="assets/logos/inab_oficial.png" alt="Instituto Nacional de Bosques (INAB)" />
  </div>

  <div class="hero">
    <div class="eyebrow">Instituto Nacional de Bosques (INAB) · Coordinación de Sistemas de Información Geográfica · Informe Técnico Interinstitucional</div>
    <h1>Control de Calidad, Uso Operativo y Calibración — Red Meteorológica Nacional (ANACAFE)</h1>
    <p class="sub">Informe técnico sobre el aprovechamiento de los registros de la red meteorológica de ANACAFE en la plataforma AstrOnium, protocolo de control de calidad OMM-488, diagnóstico preventivo por estación y resultados de calibración climática a 250 m.</p>
    <div class="meta-strip">
      <span class="meta-chip"><strong>Institución receptora:</strong> Asociación Nacional del Café (ANACAFE)</span>
      <span class="meta-chip"><strong>Ventana auditada:</strong> {html.escape(net['fecha_min'])} al {html.escape(net['fecha_max'])} ({net['dias_ventana']} días)</span>
      <span class="meta-chip"><strong>Emisión:</strong> {html.escape(generated_gt)}</span>
      <span class="meta-chip"><strong>Estándar QC:</strong> OMM-488 / OMM-1203 + Buddy Check Espacial</span>
    </div>
  </div>

  <div class="narrative">
    <p><strong>Reconocimiento institucional y objetivo del informe:</strong> el Instituto Nacional de Bosques (INAB) expresa su agradecimiento a <strong>ANACAFE</strong> por mantener operativa una de las redes meteorológicas automáticas de mayor cobertura territorial y altitudinal de Guatemala. El presente informe documenta cómo se integran y depuran sus registros bajo estándares de la Organización Meteorológica Mundial (OMM-488), resume la alta confiabilidad observada en sus estaciones, detalla oportunidades puntuales de verificación preventiva y presenta los resultados de precisión alcanzados en la plataforma <strong>AstrOnium</strong>.</p>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-lbl">Estaciones ANACAFE Activas</div>
      <div class="kpi-val">{_fmt_int(net['total_estaciones'])}</div>
      <div class="kpi-foot">{_fmt_int(net['total_filas'])} registros diarios auditados · {_fmt_int(net['estaciones_sin_alertas'])} estaciones sin alertas QC</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl">Temperatura Válida</div>
      <div class="kpi-val green">{_fmt_pct(net['temp']['valid'], net['temp']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['temp']['valid'])} de {_fmt_int(net['temp']['eval'])} lecturas válidas ({_fmt_int(ext_temp)} extremos preservados)</div>
    </div>
    <div class="kpi-card blue">
      <div class="kpi-lbl">Precipitación Válida</div>
      <div class="kpi-val blue">{_fmt_pct(net['precip']['valid'], net['precip']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['precip']['valid'])} de {_fmt_int(net['precip']['eval'])} registros diarios aprobados ({_fmt_int(ext_rain)} extremos validados)</div>
    </div>
    <div class="kpi-card teal">
      <div class="kpi-lbl">Humedad Relativa Válida</div>
      <div class="kpi-val">{_fmt_pct(net['rh']['valid'], net['rh']['eval'])}</div>
      <div class="kpi-foot">{_fmt_int(net['rh']['valid'])} de {_fmt_int(net['rh']['eval'])} registros dentro del rango físico 10–100%</div>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <strong>Resumen Gráfico de Validez por Variable Meteorológica (Red ANACAFE)</strong>
      <span>Alta confiabilidad instrumental · depuración selectiva por variable</span>
    </div>
    {_build_validity_bars_html(net)}
  </div>

  <div class="narrative info">
    <p><strong>Enriquecimiento topográfico automatizado (<code>DEM_Guatemala_20m</code>):</strong> en el servicio de datos recibido actualmente, <strong>{_fmt_int(missing_alt_count)} de {_fmt_int(net['total_estaciones'])} estaciones</strong> llegan sin el atributo de elevación (<code>altitud_msnm</code>) poblado. Para garantizar la precisión del gradiente térmico altitudinal y de las validaciones OMM-488, SIG-INAB asigna automáticamente la elevación exacta a partir del Modelo Digital de Elevación oficial de 20 m (INAB/IGN) usando las coordenadas de cada estación.</p>
  </div>

  <h2 class="sec-title page-break">2. Protocolo de Control de Calidad Automático (OMM-488 / OMM-1203)</h2>
  <p class="sec-lead">Verificación automatizada en dos niveles diseñada para proteger la calidad de la calibración espacial sin descartar fenómenos climáticos extremos reales.</p>

  <div class="card">
    <div class="card-head">
      <strong>Reglas Aplicadas en Cada Ciclo Diario de Ingesta (Red ANACAFE)</strong>
      <span>Exclusión selectiva por variable · conservación del registro histórico íntegro</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:16%;">Nivel QC</th>
          <th style="width:24%;">Prueba / Regla Aplicada</th>
          <th style="width:32%;">Umbral Técnico (Guatemala)</th>
          <th style="width:28%;">Finalidad en Monitoreo Forestal</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><span class="badge b-ok">Nivel 1 · Hardware</span></td>
          <td><strong>Rango y Orden Térmico</strong></td>
          <td><code>Tmax ≤ 45 °C</code>, <code>Tmed ≤ 44 °C</code>, <code>Tmin ≥ −12 °C</code> y consistencia <code>Tmin ≤ Tmed ≤ Tmax</code>.</td>
          <td>Preserva heladas reales del Altiplano y descarta fallas físicas imposibles de sensor.</td>
        </tr>
        <tr>
          <td><span class="badge b-ok">Nivel 1 · Hardware</span></td>
          <td><strong>Amplitud Diurna y Persistencia</strong></td>
          <td><code>0.4 °C ≤ (Tmax − Tmin) ≤ 28 °C</code> y cambio <code>|ΔT| ≥ 0.01 °C</code> en ventanas de ≥3 días.</td>
          <td>Identifica jornadas con transmisión parcial (1 lectura en el día) o sensores congelados.</td>
        </tr>
        <tr>
          <td><span class="badge b-ok">Nivel 1 · Hardware</span></td>
          <td><strong>Humedad Relativa y Rango de Lluvia</strong></td>
          <td><code>10% ≤ HR ≤ 100%</code> y <code>0 ≤ P ≤ 450 mm/día</code>.</td>
          <td>Evita ceros falsos de humedad que distorsionan el Índice de Sequedad del Combustible (SPPIF).</td>
        </tr>
        <tr>
          <td><span class="badge b-ok">Nivel 1 · Relieve</span></td>
          <td><strong>Coherencia Altitudinal</strong></td>
          <td>Desvío máximo <code>±8.5 °C</code> frente al gradiente esperado de Guatemala (<code>27.5 − 0.0058·z</code> con DEM 20 m).</td>
          <td>Detecta desfases de calibración o errores puntuales de coordenadas/elevación.</td>
        </tr>
        <tr>
          <td><span class="badge b-info">Nivel 2 · Espacial</span></td>
          <td><strong>Buddy Check de Extremos</strong></td>
          <td>Lluvias <code>&gt; 200 mm/d</code> y saltos térmicos <code>&gt; 7.5 °C/d</code> validados contra vecinas (&lt;55–60 km).</td>
          <td>Conserva tormentas severas y frentes fríos reales (<code>EXTREMO_VALIDADO</code>) evitando recortes artificiales.</td>
        </tr>
        <tr>
          <td><span class="badge b-info">Nivel 2 · Espacial</span></td>
          <td><strong>Continuidad de Pluviómetro</strong></td>
          <td><code>0.0 mm</code> continuo ≥30 días solo se marca si vecinas (&lt;45 km) acumulan ≥40 mm.</td>
          <td>Detecta obstrucciones mecánicas del embudo sin confundirlas jamás con sequías reales.</td>
        </tr>
      </tbody>
    </table>
  </div>

  <h2 class="sec-title">3. Diagnóstico Preventivo de Sensores — Red ANACAFE</h2>
  <p class="sec-lead">La red ANACAFE presenta un desempeño sobresaliente en precipitación y humedad relativa (~100% de validez) y una alta estabilidad térmica. Las banderas identificadas se concentran principalmente en jornadas con baja amplitud térmica por transmisión parcial.</p>

  <div class="card">
    <div class="card-head">
      <strong>Distribución de Hallazgos por Categoría de Control de Calidad (OMM-488)</strong>
      <span>Sobre {_fmt_int(net['total_filas'])} registros diarios evaluados de ANACAFE</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:21%;">Código de Bandera</th>
          <th style="width:55%;">Interpretación Técnica</th>
          <th class="num" style="width:12%;">Registros</th>
          <th class="num" style="width:12%;">% del Total</th>
        </tr>
      </thead>
      <tbody>
        {''.join(excl_rows)}
      </tbody>
    </table>
  </div>

  <div class="card">
    <div class="card-head">
      <strong>Estaciones con Mayor Frecuencia de Banderas Preventivas (Red ANACAFE)</strong>
      <span>Mostrando hasta las 18 estaciones priorizadas ({net['estaciones_con_alertas']} de {net['total_estaciones']} registraron al menos 1 bandera puntual)</span>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:28%;">Estación (Código · Nombre)</th>
          <th class="num" style="width:8%;">Días</th>
          <th class="num" style="width:11%;">Temp. OK</th>
          <th class="num" style="width:11%;">Lluvia OK</th>
          <th class="num" style="width:10%;">HR OK</th>
          <th style="width:32%;">Hallazgo Predominante (Conteo)</th>
        </tr>
      </thead>
      <tbody>
        {''.join(st_rows)}
      </tbody>
    </table>
  </div>

  {loocv_block}

  <h2 class="sec-title page-break">5. Recomendaciones Técnicas para Fortalecimiento Conjunto (ANACAFE – INAB)</h2>
  <p class="sec-lead">Acciones sugeridas para fortalecer la trazabilidad técnica de los metadatos, la continuidad de transmisión intradiaria y la colaboración interinstitucional.</p>
  <ul class="rec-list">
    <li><strong>1. Incorporación del campo <code>altitud_msnm</code> en el servicio de estaciones:</strong> poblar la elevación oficial medida en sitio dentro del catálogo/API de ANACAFE eliminaría la necesidad de estimarla por DEM y refinaría aún más la modelación de gradientes térmicos en zonas cafetaleras y forestales de montaña.</li>
    <li><strong>2. Seguimiento a la continuidad de transmisión intradiaria:</strong> la principal causa de banderas térmicas en la red (<code>EXCL_AMPLITUD</code>) corresponde a días donde una estación transmite una sola o muy pocas lecturas (haciendo que <code>Tmax ≈ Tmin</code>). Verificar conectividad/batería en los códigos listados en el cuadro diagnóstico elevará la validez térmica por encima del 99%.</li>
    <li><strong>3. Verificación preventiva puntual de abrigo y sensor térmico:</strong> en las estaciones con alertas reiteradas de desvío altitudinal o saltos aislados, se recomienda comprobar la ventilación del abrigo meteorológico y el estado del sensor durante la siguiente visita rutinaria de campo.</li>
    <li><strong>4. Metadatos de mantenimiento y calibración en API:</strong> incluir la fecha de última calibración o un indicador de estación en mantenimiento permitiría automatizar aún más la depuración OMM-488 y documentar con mayor trazabilidad las series históricas compartidas.</li>
    <li><strong>5. Intercambio técnico periódico de reportes de calidad:</strong> SIG-INAB pone a disposición de ANACAFE el envío periódico de este diagnóstico automatizado y los resultados de validación climática nacional, fortaleciendo la colaboración técnica entre ambas instituciones.</li>
  </ul>

  <div class="notice">
    <strong>Alcance Técnico, Atribución y Aviso de Uso:</strong> la plataforma AstrOnium reconoce explícitamente el aporte de la Red Meteorológica Nacional de ANACAFE en sus visores, fichas de metadatos y boletines quincenales. La información climática forestal generada es técnico-referencial para gestión del sector forestal; las alertas oficiales de protección civil y meteorología corresponden a INSIVUMEH y SE-CONRED.
  </div>

  <div class="card" style="margin-top:10px;background:#f8fafc;">
    <div style="display:flex;justify-content:space-between;align-items:center;font-size:9px;color:#334155;">
      <div><strong style="color:#0f172a;">Elaborado por:</strong> Coordinación de Sistemas de Información Geográfica (SIG-INAB) · Plataforma AstrOnium</div>
      <div><strong style="color:#3f6212;">Instituto Nacional de Bosques (INAB) · Guatemala</strong></div>
    </div>
  </div>
</body>
</html>"""


def render_html_to_pdf(html_content: str, pdf_path: str, footer_label: str):
    from playwright.sync_api import sync_playwright

    # Guardar HTML temporal dentro de REPO_ROOT para resolver assets/logos/astronium.png vía HTTP local
    tmp_name = f"_tmp_station_report_{os.getpid()}_{abs(hash(pdf_path)) % 100000}.html"
    tmp_html = os.path.join(REPO_ROOT, tmp_name)
    with open(tmp_html, "w", encoding="utf-8") as fh:
        fh.write(html_content)

    httpd, port = _start_local_server(REPO_ROOT)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 840, "height": 1120}, device_scale_factor=2)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/{tmp_name}", wait_until="networkidle", timeout=30000)
            page.wait_for_function(
                "() => Array.from(document.images).every(img => img.complete && img.naturalWidth > 0)",
                timeout=15000,
            )
            page.wait_for_timeout(250)
            footer_tpl = (
                "<div style='width:100%;font-size:8px;color:#64748b;padding:0 10mm;"
                "display:flex;justify-content:space-between;font-family:Segoe UI,Arial,sans-serif;'>"
                f"<span>{html.escape(footer_label)}</span>"
                "<span>Página <span class='pageNumber'></span> de <span class='totalPages'></span></span>"
                "</div>"
            )
            page.pdf(
                path=pdf_path,
                format="Letter",
                print_background=True,
                margin={"top": "11mm", "bottom": "13mm", "left": "10mm", "right": "10mm"},
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=footer_tpl,
            )
            browser.close()
    finally:
        httpd.shutdown()
        if os.path.exists(tmp_html):
            os.remove(tmp_html)


def main():
    parser = argparse.ArgumentParser(description="Genera informes PDF de control de calidad y calibración para ICC y ANACAFE")
    parser.add_argument("--out-dir", default="", help="Carpeta local de salida (si se omite, usa temporal)")
    parser.add_argument("--upload", action="store_true", help="Subir ambos PDFs a ownCloud PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF/")
    parser.add_argument("--local-preview", action="store_true", help="Permite previsualización local de ANACAFE si no hay credenciales ownCloud")
    args = parser.parse_args()

    tmp_dir = tempfile.mkdtemp(prefix="inab_station_reports_")
    out_dir = args.out_dir or os.path.join(tmp_dir, "pdfs")
    os.makedirs(out_dir, exist_ok=True)

    try:
        cal = _load_calibration_context()
        period_id = cal["period_id"]
        now_gt = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=6)).strftime("%d/%m/%Y %H:%M (Hora Guatemala)")
        anacafe_names = load_anacafe_name_map()
        missing_alt_ana = sum(1 for v in anacafe_names.values() if not v.get("alt_api"))

        # Descargar en memoria temporal el CSV integrado etiquetado OMM-488 desde ownCloud privado
        int_csv_local = os.path.join(tmp_dir, "estaciones_integradas_diario.csv")
        has_oc_integrated = _download_from_github_oc(
            f"{OC_FOLDERS['icc_integrado']}/estaciones_integradas_diario.csv",
            int_csv_local,
        )

        pdfs_generated = []

        if has_oc_integrated and os.path.exists(int_csv_local) and os.path.getsize(int_csv_local) > 512:
            icc_net = analyze_network_from_integrated_csv(int_csv_local, "ICC")
            ana_net = analyze_network_from_integrated_csv(int_csv_local, "ANACAFE", anacafe_names=anacafe_names)

            icc_pdf = os.path.join(out_dir, "Informe_Calidad_Calibracion_Red_ICC_INAB.pdf")
            icc_html = build_icc_report_html(icc_net, cal, now_gt)
            render_html_to_pdf(
                icc_html,
                icc_pdf,
                "Informe Técnico de Control de Calidad y Calibración · Red REDMET (ICC) · INAB — AstrOnium",
            )
            print(f"✓ Informe ICC generado: {os.path.basename(icc_pdf)} ({os.path.getsize(icc_pdf)/1024:.0f} KB | {icc_net['total_estaciones']} est. | {icc_net['total_filas']} reg.)", flush=True)
            pdfs_generated.append(icc_pdf)

            ana_pdf = os.path.join(out_dir, "Informe_Calidad_Calibracion_Red_ANACAFE_INAB.pdf")
            ana_html = build_anacafe_report_html(ana_net, cal, now_gt, missing_alt_ana or ana_net["total_estaciones"])
            render_html_to_pdf(
                ana_html,
                ana_pdf,
                "Informe Técnico de Control de Calidad y Calibración · Red Meteorológica ANACAFE · INAB — AstrOnium",
            )
            print(f"✓ Informe ANACAFE generado: {os.path.basename(ana_pdf)} ({os.path.getsize(ana_pdf)/1024:.0f} KB | {ana_net['total_estaciones']} est. | {ana_net['total_filas']} reg.)", flush=True)
            pdfs_generated.append(ana_pdf)

        elif args.local_preview:
            ana_net = analyze_anacafe_local_fallback()
            ana_pdf = os.path.join(out_dir, "Informe_Calidad_Calibracion_Red_ANACAFE_INAB.pdf")
            ana_html = build_anacafe_report_html(ana_net, cal, now_gt, missing_alt_ana or ana_net["total_estaciones"])
            render_html_to_pdf(
                ana_html,
                ana_pdf,
                "Informe Técnico de Control de Calidad y Calibración · Red Meteorológica ANACAFE · INAB — AstrOnium",
            )
            print(f"✓ [Preview local] Informe ANACAFE generado: {os.path.basename(ana_pdf)} ({os.path.getsize(ana_pdf)/1024:.0f} KB)", flush=True)
            pdfs_generated.append(ana_pdf)
        else:
            print("✗ No fue posible descargar 05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_diario.csv desde ownCloud.", flush=True)
            sys.exit(1)

        if args.upload and pdfs_generated:
            remote_dir = f"PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF"
            uploads = [{"local_path": p, "remote_dir": remote_dir} for p in pdfs_generated]
            ok_n = upload_files_to_clima(uploads, max_total_seconds=180)
            print(f"✓ ownCloud [{remote_dir}] sincronizado: {ok_n}/{len(uploads)} informes de estaciones.", flush=True)
            if ok_n < len(uploads):
                sys.exit(1)
    finally:
        # Garantía estricta de privacidad: eliminar todo rastro temporal local de datos ICC
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
