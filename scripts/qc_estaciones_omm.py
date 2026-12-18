#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
MOTOR DE CONTROL DE CALIDAD AUTOMÁTICO OMM-488 / OMM-1203 — SIG-INAB
=============================================================================
Aplica control de calidad meteorológico en 2 niveles sobre series diarias de
estaciones automáticas (ANACAFE + REDMET ICC) SIN perder eventos climáticos
extremos reales (huracanes, frentes fríos intensos, olas de calor o sequías):

  Nivel 1 — Fallas determinísticas de hardware (imposibles físicamente):
    * Orden térmico inválido (Tmin > Tmed, Tmed > Tmax, Tmin > Tmax)
    * Tope físico térmico superior de Guatemala (Tmax > 45 °C, Tmed > 44 °C, Tmin > 40 °C; preservando heladas reales < 0 °C en Altiplano)
    * Amplitud térmica diurna < 0.4 °C (sensor congelado / 1 lectura) o > 28 °C
    * Persistencia plana ("sensor pegado"): |ΔT| < 0.01 °C durante >= 3 días seguidos
    * Humedad relativa < 10% o > 100% en Guatemala (umbral físico homologado con ICC)
    * Desvío sistemático permanente > 8.5 °C respecto al gradiente altitudinal
      esperado de Guatemala (ej. estaciones hidrológicas -RLS reportando 0–8 °C en costa)

  Nivel 2 — Consenso Espacial ("Buddy Check" OMM-488) para preservar extremos reales:
    * Lluvia > 200 mm/día: se CONSERVA como EXTREMO_VALIDADO si >= 1 estación vecina
      (< 55 km) registró >= 45 mm/día en ventana ±1 día; solo se excluye si es un pico
      aislado sin respaldo espacial (rebote de balancín).
    * Saltos térmicos > 7.5 °C/día o anomalía altitudinal 5.5–8.5 °C: se CONSERVA si
      estaciones vecinas (< 60 km) muestran un cambio/anomalía coherente; se excluye
      si discrepa aisladamente.
    * Pluviómetro en 0.0 mm continuo (>= 30 días): solo se marca como EXCL_PLUVIO_TAPADO
      si las vecinas (< 45 km) acumularon >= 40 mm en el mismo periodo (jamás descarta
      una sequía real como el Corredor Seco).
=============================================================================
"""

from collections import defaultdict
import math
import numpy as np


def _pf(v):
    if v in (None, "", "None", "null"):
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _dist_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = (lat2 - lat1) * 111.1
    dlon = (lon2 - lon1) * 111.1 * math.cos(math.radians(0.5 * (lat1 + lat2)))
    return math.hypot(dlat, dlon)


def run_wmo_qc_on_integrated(rows: list) -> tuple:
    """
    Evalúa y etiqueta in-place una lista de dicts homologados (ANACAFE + ICC).
    Agrega a cada fila:
      - qc_temp:   OK | EXTREMO_VALIDADO | EXCL_RANGO_TEMP | EXCL_ORDEN | EXCL_AMPLITUD | EXCL_PEGADO | EXCL_ALTITUD | EXCL_SALTO_AISLADO | VACIO
      - qc_precip: OK | EXTREMO_VALIDADO | EXCL_RANGO | EXCL_LLUVIA_AISLADA | EXCL_PLUVIO_TAPADO | VACIO
      - qc_rh:     OK | EXCL_RH_NULA | VACIO
    Retorna (rows_etiquetadas, rows_limpias_calibracion, reporte_qc_dict).
    """
    # Agrupar por estación única (fuente, id_estacion) y por fecha
    by_st = defaultdict(list)
    by_date = defaultdict(list)
    st_meta = {}

    for idx, r in enumerate(rows):
        key = (r.get("fuente", ""), r.get("id_estacion", ""))
        lat = _pf(r.get("latitud"))
        lon = _pf(r.get("longitud"))
        alt = _pf(r.get("altitud_msnm"))
        by_st[key].append((idx, r))
        by_date[r.get("fecha", "")].append((idx, key, lat, lon, alt, r))
        if key not in st_meta and lat is not None and lon is not None:
            st_meta[key] = {
                "fuente": r.get("fuente", ""),
                "codigo": r.get("codigo", ""),
                "lat": lat,
                "lon": lon,
                "alt": alt,
            }

    # Pre-calcular vecinas (< 60 km) para Buddy Check OMM-488
    neighbors_60 = defaultdict(list)
    st_keys = list(st_meta.keys())
    for i in range(len(st_keys)):
        k1 = st_keys[i]
        m1 = st_meta[k1]
        for j in range(i + 1, len(st_keys)):
            k2 = st_keys[j]
            m2 = st_meta[k2]
            dkm = _dist_km(m1["lat"], m1["lon"], m2["lat"], m2["lon"])
            if dkm <= 60.0:
                neighbors_60[k1].append((k2, dkm))
                neighbors_60[k2].append((k1, dkm))

    # Inicializar banderas
    qc_temp = ["OK"] * len(rows)
    qc_precip = ["OK"] * len(rows)
    qc_rh = ["OK"] * len(rows)

    # Gradiente altitudinal físico de referencia Guatemala (verificado en ANACAFE: 27.5 - 5.8 °C/km)
    def _t_expected_gt(alt_m: float) -> float:
        return 27.5 - 0.0058 * max(0.0, float(alt_m))

    # ── PASO 1: Reglas determinísticas de hardware por estación y fecha ──────
    st_day_tmed = {}
    st_day_precip = {}
    st_day_dt = {}
    suspect_stations = defaultdict(lambda: defaultdict(int))

    for key, items in by_st.items():
        items.sort(key=lambda t: t[1].get("fecha", ""))
        m = st_meta.get(key, {"alt": None, "codigo": str(key)})
        t_exp = _t_expected_gt(m["alt"]) if m.get("alt") is not None else None

        # Detección de persistencia plana (sensor pegado >= 3 días exactos)
        t_seq = [(idx, r.get("fecha", ""), _pf(r.get("temp_media_c"))) for idx, r in items]
        stuck_indices = set()
        run_idxs = []
        last_val = None
        for idx, dt, tv in t_seq:
            if tv is not None and last_val is not None and abs(tv - last_val) < 1e-4:
                run_idxs.append(idx)
            else:
                if len(run_idxs) >= 3:
                    stuck_indices.update(run_idxs)
                run_idxs = [idx] if tv is not None else []
                last_val = tv
        if len(run_idxs) >= 3:
            stuck_indices.update(run_idxs)

        prev_t = None
        prev_date = None
        for idx, r in items:
            dt = r.get("fecha", "")
            tm = _pf(r.get("temp_media_c"))
            tx = _pf(r.get("temp_max_c"))
            tn = _pf(r.get("temp_min_c"))
            rh = _pf(r.get("humedad_rel_pct"))
            pp = _pf(r.get("precipitacion_mm"))

            st_day_tmed[(key, dt)] = tm
            st_day_precip[(key, dt)] = pp

            # A. Temperatura
            if tm is None and tx is None and tn is None:
                qc_temp[idx] = "VACIO"
            elif (
                (tx is not None and (tx > 45.0 or tx < -8.0))
                or (tm is not None and (tm > 44.0 or tm < -10.0))
                or (tn is not None and (tn > 40.0 or tn < -12.0))
            ):
                qc_temp[idx] = "EXCL_RANGO_TEMP"
            elif tx is not None and tn is not None and (
                tn > tx + 0.1 or (tm is not None and (tm > tx + 0.25 or tm < tn - 0.25))
            ):
                qc_temp[idx] = "EXCL_ORDEN"
            elif tx is not None and tn is not None and ((tx - tn) < 0.4 or (tx - tn) > 28.0):
                qc_temp[idx] = "EXCL_AMPLITUD"
            elif idx in stuck_indices:
                qc_temp[idx] = "EXCL_PEGADO"
            elif tm is not None and t_exp is not None and abs(tm - t_exp) > 8.5:
                # Desvío físicamente imposible en Guatemala (ej. 0-12 °C a 5 m s. n. m.)
                qc_temp[idx] = "EXCL_ALTITUD"

            # Guardar salto día a día para Buddy Check en Paso 2
            if tm is not None and prev_t is not None and prev_date:
                try:
                    import datetime
                    d_diff = (datetime.date.fromisoformat(dt) - datetime.date.fromisoformat(prev_date)).days
                    if d_diff == 1:
                        st_day_dt[(key, dt)] = tm - prev_t
                except Exception:
                    pass
            if tm is not None and qc_temp[idx] == "OK":
                prev_t = tm
                prev_date = dt

            # B. Humedad Relativa (umbral físico mínimo 10% homologado con ICC)
            if rh is None:
                qc_rh[idx] = "VACIO"
            elif rh < 10.0 or rh > 100.0:
                qc_rh[idx] = "EXCL_RH_NULA"

            # C. Precipitación (rango físico base)
            if pp is None:
                qc_precip[idx] = "VACIO"
            elif pp < 0.0 or pp > 450.0:
                qc_precip[idx] = "EXCL_RANGO"

    # ── PASO 2: Consenso Espacial (Buddy Check OMM-488) para eventos extremos ─
    # 2a. Saltos térmicos > 7.5 °C/d y anomalías altitudinales moderadas (5.5..8.5 °C)
    # 2b. Lluvias extremas > 200 mm/d (preserva huracanes/tormentas si vecinas confirman lluvia)
    import datetime as _dt

    def _neighbor_days(dt_str: str):
        try:
            d0 = _dt.date.fromisoformat(dt_str)
            return [(d0 + _dt.timedelta(days=k)).isoformat() for k in (-1, 0, 1)]
        except Exception:
            return [dt_str]

    for idx, r in enumerate(rows):
        key = (r.get("fuente", ""), r.get("id_estacion", ""))
        dt = r.get("fecha", "")
        m = st_meta.get(key, {"alt": None})
        t_exp = _t_expected_gt(m["alt"]) if m.get("alt") is not None else None
        tm = _pf(r.get("temp_media_c"))
        pp = _pf(r.get("precipitacion_mm"))

        # Buddy check en temperatura (solo si pasó Nivel 1)
        if qc_temp[idx] == "OK" and tm is not None:
            dt_jump = st_day_dt.get((key, dt))
            alt_anom = (tm - t_exp) if t_exp is not None else 0.0
            if (dt_jump is not None and abs(dt_jump) > 7.5) or (t_exp is not None and abs(alt_anom) > 5.5):
                # Consultar vecinas limpias en el mismo día (ajustadas por gradiente altitudinal)
                neigh_anoms = []
                neigh_jumps = []
                for nk, _ in neighbors_60.get(key, []):
                    ntm = st_day_tmed.get((nk, dt))
                    n_alt = st_meta[nk].get("alt")
                    if ntm is not None and n_alt is not None:
                        n_exp = _t_expected_gt(n_alt)
                        neigh_anoms.append(ntm - n_exp)
                    nj = st_day_dt.get((nk, dt))
                    if nj is not None:
                        neigh_jumps.append(nj)

                # Confirmar si las vecinas también presentan el evento extremo
                confirmed_ext = False
                if dt_jump is not None and abs(dt_jump) > 7.5 and neigh_jumps:
                    same_sign = [j for j in neigh_jumps if (j * dt_jump) > 0 and abs(j) >= 3.5]
                    if same_sign:
                        confirmed_ext = True
                if t_exp is not None and abs(alt_anom) > 5.5 and neigh_anoms:
                    med_na = float(np.median(neigh_anoms))
                    if abs(alt_anom - med_na) <= 3.8:
                        confirmed_ext = True

                if confirmed_ext:
                    qc_temp[idx] = "EXTREMO_VALIDADO"
                elif dt_jump is not None and abs(dt_jump) > 7.5:
                    qc_temp[idx] = "EXCL_SALTO_AISLADO"
                elif t_exp is not None and abs(alt_anom) > 5.5 and neigh_anoms:
                    qc_temp[idx] = "EXCL_ALTITUD"

        # Buddy check en lluvia extrema (> 200 mm/día)
        if qc_precip[idx] == "OK" and pp is not None and pp > 200.0:
            win_days = _neighbor_days(dt)
            neigh_heavy = 0
            neigh_checked = 0
            for nk, dkm in neighbors_60.get(key, []):
                if dkm > 55.0:
                    continue
                n_max_pp = max((st_day_precip.get((nk, wd)) or -1.0) for wd in win_days)
                if n_max_pp >= 0.0:
                    neigh_checked += 1
                    if n_max_pp >= 45.0:
                        neigh_heavy += 1
            if neigh_heavy >= 1 or neigh_checked == 0:
                qc_precip[idx] = "EXTREMO_VALIDADO"
            else:
                qc_precip[idx] = "EXCL_LLUVIA_AISLADA"

    # 2c. Pluviómetro tapado (0.0 mm continuos >= 30 días mientras vecinas < 45 km acumulan >= 40 mm)
    for key, items in by_st.items():
        valid_pp_items = [(idx, r.get("fecha", ""), _pf(r.get("precipitacion_mm"))) for idx, r in items if qc_precip[idx] == "OK"]
        if len(valid_pp_items) >= 30 and sum(v for _, _, v in valid_pp_items) == 0.0:
            dates_set = [dt for _, dt, _ in valid_pp_items]
            neigh_sums = []
            for nk, dkm in neighbors_60.get(key, []):
                if dkm > 45.0:
                    continue
                nsum = sum((st_day_precip.get((nk, dt)) or 0.0) for dt in dates_set)
                nobs = sum(1 for dt in dates_set if st_day_precip.get((nk, dt)) is not None)
                if nobs >= 20:
                    neigh_sums.append(nsum)
            if neigh_sums and float(np.median(neigh_sums)) >= 40.0:
                for idx, _, _ in valid_pp_items:
                    qc_precip[idx] = "EXCL_PLUVIO_TAPADO"

    # ── PASO 3: Construir salida etiquetada, salida limpia para calibración y reporte ─
    labeled_rows = []
    clean_rows = []
    stats_by_src = defaultdict(lambda: defaultdict(int))

    for idx, r in enumerate(rows):
        qt, qp, qr = qc_temp[idx], qc_precip[idx], qc_rh[idx]
        src = r.get("fuente", "")
        cod = r.get("codigo", "")

        r_lab = dict(r)
        r_lab["qc_temp"] = qt
        r_lab["qc_precip"] = qp
        r_lab["qc_rh"] = qr
        labeled_rows.append(r_lab)

        stats_by_src[src]["total_filas"] += 1
        stats_by_src[src][f"temp_{qt}"] += 1
        stats_by_src[src][f"precip_{qp}"] += 1
        stats_by_src[src][f"rh_{qr}"] += 1

        if qt.startswith("EXCL_"):
            suspect_stations[(src, cod)][qt] += 1
        if qp.startswith("EXCL_"):
            suspect_stations[(src, cod)][qp] += 1
        if qr.startswith("EXCL_"):
            suspect_stations[(src, cod)][qr] += 1

        # Fila limpia para calibración: conserva solo variables validadas (OK o EXTREMO_VALIDADO)
        temp_ok = qt in ("OK", "EXTREMO_VALIDADO")
        prec_ok = qp in ("OK", "EXTREMO_VALIDADO")
        rh_ok = qr in ("OK", "EXTREMO_VALIDADO")
        if temp_ok or prec_ok:
            r_cln = dict(r_lab)
            if not temp_ok:
                r_cln["temp_media_c"] = ""
                r_cln["temp_max_c"] = ""
                r_cln["temp_min_c"] = ""
            if not prec_ok:
                r_cln["precipitacion_mm"] = ""
            if not rh_ok:
                r_cln["humedad_rel_pct"] = ""
            clean_rows.append(r_cln)

    alertas_estaciones = []
    for (src, cod), counts in sorted(suspect_stations.items(), key=lambda kv: -sum(kv[1].values())):
        alertas_estaciones.append({
            "fuente": src,
            "codigo": cod,
            "total_exclusiones": sum(counts.values()),
            "detalle": dict(counts),
        })

    report = {
        "estandar": "OMM-488 / OMM-1203 (Nivel 1 Hardware + Nivel 2 Buddy Check Espacial)",
        "total_filas_evaluadas": len(rows),
        "total_filas_limpias_calibracion": len(clean_rows),
        "resumen_por_fuente": {k: dict(v) for k, v in stats_by_src.items()},
        "estaciones_con_alertas_qc": alertas_estaciones[:40],
    }
    return labeled_rows, clean_rows, report
