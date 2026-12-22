#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Exportador de Gráficos del Boletín Climático Forestal en Alta Resolución (Fondo Blanco · 300 DPI)
==================================================================================================
Renderiza exactamente los 15 gráficos actuales de boletin.html (alimentados por
data/susceptibilidad/susceptibilidad_quincenal.json) sobre fondo blanco editorial
en escala 4x (~3,440 px de ancho, metadato 300 DPI embebido con Pillow) y los
sincroniza opcionalmente en ownCloud CLIMA/PRODUCTOS_BOLETIN/{period_id}/03_GRAFICOS_PNG/.
"""
import argparse
import functools
import http.server
import json
import os
import socketserver
import sys
import tempfile
import threading
import urllib.parse

from PIL import Image

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

try:
    import requests as _requests
except ImportError:
    _requests = None

from owncloud_client import (
    _encode_remote_path,
    download_remote_file,
    ensure_remote_dirs,
    list_remote_dir,
    resolve_clima_connection,
    resolve_owncloud_connection,
    upload_files_to_clima,
)

# Catálogo ordenado de los 15 gráficos actuales de boletin.html
CHART_EXPORT_SPECS = [
    ("chartSubregRank10", "01_ranking10_subregiones_inab_iaf.png", True),
    ("chartRegInab",      "02_susceptibilidad_regiones_inab.png", True),
    ("chartSubregInc",    "03_incentivos_expuestos_ranking10_subregiones.png", True),
    ("chartSubregRep",    "04_repoblacion_expuesta_ranking10_subregiones.png", True),
    ("chartTipoSusc",     "05_incentivos_por_tipo_susceptibilidad.png", False),
    ("chartTipoSuscRep",  "06_repoblacion_por_tipo_susceptibilidad.png", False),
    ("chartCompAmenazas", "07_comparativo_nacional_amenazas.png", False),
    ("chartDistBol",      "08_distribucion_territorial_niveles_iaf.png", False),
    ("chartIncProg",      "09_incentivos_por_programa_iaf.png", False),
    ("chartRepAmenazas",  "10_repoblacion_por_amenaza.png", False),
    ("chartTop10Diag",    "11_ranking10_departamentos_diagnostico.png", True),
    ("chartTop10Fcst",    "12_ranking10_departamentos_perspectiva15d.png", True),
    ("chartReddBol",      "13_comparativo_regiones_redd.png", False),
    ("chartEcoBol",       "14_ecosistemas_estrategicos_riesgo.png", False),
    ("chartSoilBol",      "15_perfil_humedad_suelo_nacional.png", False),
]

WHITE_THEME_CSS = """
  html, body {
    background: #ffffff !important;
    color: #0f172a !important;
    overflow: visible !important;
    height: auto !important;
  }
  .bulletin-shell, .bulletin-wrap {
    background: #ffffff !important;
    overflow: visible !important;
    height: auto !important;
    max-width: none !important;
    padding: 0 !important;
  }
  .sticky-nav, .bulletin-footer, #loadingBanner { display: none !important; }
  .boletin-section { display: block !important; background: #ffffff !important; }
  .grid-2, .grid-2-uneven {
    display: block !important;
  }
  .export-chart-card {
    width: 860px !important;
    max-width: 860px !important;
    background: #ffffff !important;
    border: 1.5px solid #cbd5e1 !important;
    border-radius: 14px !important;
    padding: 22px 26px 18px 26px !important;
    margin: 24px auto !important;
    box-shadow: none !important;
    color: #0f172a !important;
  }
  .export-chart-card.inc-panel {
    border-top: 4px solid #4d7c0f !important;
  }
  .export-chart-card.rep-panel {
    border-top: 4px solid #a21caf !important;
  }
  .export-chart-card .card-header {
    display: flex !important;
    flex-direction: column !important;
    align-items: flex-start !important;
    gap: 4px !important;
    border-bottom: 1px solid #e2e8f0 !important;
    padding-bottom: 10px !important;
    margin-bottom: 14px !important;
  }
  .export-chart-card .card-title {
    color: #0f172a !important;
    font-size: 17px !important;
    font-weight: 800 !important;
    letter-spacing: -0.2px !important;
  }
  .export-chart-card .card-sub {
    color: #475569 !important;
    font-size: 12.5px !important;
    font-weight: 500 !important;
  }
  .export-chart-card .chart-box {
    height: 350px !important;
    min-height: 350px !important;
    position: relative !important;
  }
  .export-chart-card .chart-box.tall {
    height: 410px !important;
    min-height: 410px !important;
  }
  .export-chart-card .chart-box.short {
    height: 320px !important;
    min-height: 320px !important;
  }
  .export-chart-card #regInabZeroNote {
    color: #475569 !important;
    font-size: 11.5px !important;
    margin-top: 10px !important;
    padding-top: 6px !important;
    border-top: 1px dashed #e2e8f0 !important;
  }
  .export-chart-card .legend-inline {
    background: #f8fafc !important;
    border: 1px solid #e2e8f0 !important;
    border-radius: 8px !important;
    padding: 8px 12px !important;
    margin-top: 12px !important;
    display: flex !important;
    flex-wrap: wrap !important;
    gap: 10px 16px !important;
    justify-content: center !important;
  }
  .export-chart-card .legend-item {
    color: #1e293b !important;
    font-size: 12px !important;
    font-weight: 500 !important;
  }
  .export-chart-card .legend-item strong {
    color: #0f172a !important;
  }
  .export-footer-stamp {
    margin-top: 12px;
    padding-top: 8px;
    border-top: 1px solid #e2e8f0;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 10.5px;
    color: #64748b;
    font-weight: 500;
  }
  .export-footer-stamp strong {
    color: #334155;
    font-weight: 700;
  }
"""

JS_APPLY_LIGHT_CHARTS = """
(periodLabel) => {
  const mapColor = (c) => {
    if (typeof c !== 'string') return c;
    const s = c.trim().toLowerCase();
    if (s === '#b5e65b') return '#65a30d';
    if (s === 'rgba(181, 230, 91, 0.35)' || s === 'rgba(181,230,91,0.35)') return 'rgba(101, 163, 13, 0.28)';
    if (s === '#e879f9') return '#a21caf';
    if (s === 'rgba(232, 121, 249, 0.32)' || s === 'rgba(232,121,249,0.32)') return 'rgba(162, 28, 175, 0.24)';
    if (s === 'rgba(255,255,255,0.22)' || s === 'rgba(255, 255, 255, 0.22)') return 'rgba(71, 85, 105, 0.22)';
    if (s === '#ffffff' || s === '#fff') return '#475569';
    if (s === '#84cc16') return '#65a30d';
    if (s === '#facc15') return '#eab308';
    if (s === '#38bdf8') return '#0284c7';
    if (s === '#22c55e') return '#16a34a';
    return c;
  };
  const mapColorOrArr = (val) => Array.isArray(val) ? val.map(mapColor) : mapColor(val);

  // Marcar cada tarjeta de gráfico y añadir pie institucional
  const canvases = document.querySelectorAll('canvas[id^="chart"]');
  canvases.forEach((cv) => {
    const card = cv.closest('.card');
    if (!card || card.classList.contains('export-chart-card')) return;
    card.classList.add('export-chart-card');
    const stamp = document.createElement('div');
    stamp.className = 'export-footer-stamp';
    stamp.innerHTML = `<span><strong>Instituto Nacional de Bosques (INAB)</strong> · Plataforma AstrOnium · WRF INSIVUMEH 250 m</span><span>${periodLabel}</span>`;
    card.appendChild(stamp);
  });

  // Ajustar todas las instancias vivas de Chart.js para fondo blanco nítido
  const insts = Object.values((window.Chart && window.Chart.instances) || {});
  insts.forEach((ch) => {
    ch.options.animation = false;
    if (ch.options.plugins && ch.options.plugins.legend && ch.options.plugins.legend.labels) {
      ch.options.plugins.legend.labels.color = '#1e293b';
      ch.options.plugins.legend.labels.font = { size: 12.5, weight: '600', family: 'Segoe UI, Arial, sans-serif' };
      ch.options.plugins.legend.labels.padding = 14;
    }
    if (ch.options.scales) {
      Object.values(ch.options.scales).forEach((sc) => {
        if (!sc) return;
        if (sc.ticks) {
          sc.ticks.color = '#1e293b';
          const curSize = (sc.ticks.font && sc.ticks.font.size) ? sc.ticks.font.size : 11;
          sc.ticks.font = { ...(sc.ticks.font || {}), size: Math.max(12, curSize + 1), weight: sc.ticks.font && sc.ticks.font.weight ? sc.ticks.font.weight : '600' };
        }
        if (sc.grid && sc.grid.display !== false) {
          sc.grid.color = 'rgba(15, 23, 42, 0.10)';
        }
        if (sc.border) {
          sc.border.color = 'rgba(15, 23, 42, 0.18)';
        }
      });
    }
    const isDoughnut = ch.config && ch.config.type === 'doughnut';
    (ch.data.datasets || []).forEach((ds) => {
      if (ds.backgroundColor) ds.backgroundColor = mapColorOrArr(ds.backgroundColor);
      if (isDoughnut) {
        ds.borderColor = '#ffffff';
        ds.borderWidth = 3;
      } else if (ds.borderColor) {
        const mappedBorder = mapColorOrArr(ds.borderColor);
        ds.borderColor = mappedBorder === '#65a30d' ? '#4d7c0f' : (mappedBorder === '#a21caf' ? '#86198f' : mappedBorder);
        ds.borderWidth = Math.max(1.5, ds.borderWidth || 1.5);
      }
    });
    ch.resize();
    ch.update('none');
  });
  return insts.length;
}
"""


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_local_server(directory: str):
    handler = functools.partial(_QuietHandler, directory=directory)
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def embed_300dpi_metadata(png_path: str):
    """Guarda el PNG aplanado sobre blanco puro con metadato pHYs de 300 DPI."""
    with Image.open(png_path) as im:
        if im.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            out = bg
        else:
            out = im.convert("RGB")
        out.save(png_path, format="PNG", dpi=(300, 300), optimize=True)


def export_all_boletin_charts(out_dir: str, scale: int = 4) -> tuple:
    """
    Exporta los 15 gráficos actuales de boletin.html en fondo blanco y alta resolución.
    Retorna (period_id, period_label, list_of_png_paths).
    """
    json_path = os.path.join(REPO_ROOT, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    with open(json_path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    meta = doc.get("meta") or {}
    period_id = meta.get("period_id") or "actual"
    period_label = meta.get("period_label") or period_id

    os.makedirs(out_dir, exist_ok=True)
    httpd, port = start_local_server(REPO_ROOT)
    exported = []

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1100, "height": 900},
                device_scale_factor=scale,
            )
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/boletin.html", wait_until="networkidle")
            page.wait_for_function(
                "() => window.Chart && Object.keys(window.Chart.instances || {}).length >= 15",
                timeout=20000,
            )
            page.wait_for_timeout(600)

            # Inyectar tema blanco editorial y re-renderizar todos los gráficos Chart.js
            page.add_style_tag(content=WHITE_THEME_CSS)
            n_charts = page.evaluate(JS_APPLY_LIGHT_CHARTS, period_label)
            page.wait_for_timeout(500)
            print(f"✓ {n_charts} gráficos de boletin.html adaptados a fondo blanco ({scale}x · 300 DPI).", flush=True)

            for canvas_id, filename, _is_tall in CHART_EXPORT_SPECS:
                card_loc = page.locator(f".export-chart-card:has(#{canvas_id})").first
                if card_loc.count() == 0:
                    print(f"  Aviso: no se encontró la tarjeta para #{canvas_id}", flush=True)
                    continue
                card_loc.scroll_into_view_if_needed()
                page.wait_for_timeout(120)
                out_path = os.path.join(out_dir, filename)
                card_loc.screenshot(path=out_path, type="png")
                embed_300dpi_metadata(out_path)
                with Image.open(out_path) as im:
                    w, h = im.size
                kb = os.path.getsize(out_path) / 1024.0
                print(f"  ✓ {filename} ({w}×{h} px · 300 DPI · {kb:.0f} KB)", flush=True)
                exported.append(out_path)

            browser.close()
    finally:
        httpd.shutdown()

    return period_id, period_label, exported


def clean_legacy_v1_charts(remote_dir: str) -> int:
    """Elimina únicamente los gráficos v1 antiguos (grafico_01..05*.png) en 03_GRAFICOS_PNG."""
    if _requests is None:
        return 0
    norm_dir = remote_dir.strip("/")
    if not norm_dir.startswith("PRODUCTOS_BOLETIN/") or not norm_dir.endswith("/03_GRAFICOS_PNG"):
        return 0
    base_url, auth = resolve_clima_connection()
    if not base_url or not auth:
        return 0
    items = list_remote_dir(base_url, norm_dir, auth)
    removed = 0
    for it in items:
        name = it.get("name", "")
        if not it.get("is_dir") and name.startswith("grafico_0") and name.endswith(".png"):
            enc = _encode_remote_path(f"{norm_dir}/{name}")
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=20)
                if resp.status_code in (200, 204, 404):
                    removed += 1
                    print(f"  ✓ Limpieza v1 en ownCloud: eliminado {name}", flush=True)
            except Exception:
                pass
    return removed


CLEAN_MAP_SPECS = [
    ("integrado",      "01_susceptibilidad_integrada_IAF"),
    ("incendios",      "02_susceptibilidad_incendios_SPPIF"),
    ("sequia",         "03_susceptibilidad_sequia_CDI_WRF"),
    ("deslizamientos", "04_susceptibilidad_deslizamientos"),
    ("heladas",        "05_susceptibilidad_heladas"),
    ("perfil_humedad", "06_perfil_humedad_suelo"),
]


def export_clean_white_maps_from_layers(out_dir: str, upscale: int = 3, pad: int = 80) -> tuple:
    """
    Exporta los 12 mapas PNG limpios (6 Diagnóstico + 6 Perspectiva 15d) directamente desde
    layers/susceptibilidad/{diagnostico,perspectiva}/*.png sobre fondo blanco puro (#FFFFFF),
    sin títulos, marcos ni leyendas, con escalado entero NEAREST (sin desenfoque) a 300 DPI.
    """
    json_path = os.path.join(REPO_ROOT, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    with open(json_path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    period_id = (doc.get("meta") or {}).get("period_id") or "actual"

    maps_dir = os.path.join(out_dir, "maps")
    os.makedirs(maps_dir, exist_ok=True)
    exported = []

    for sub_folder, prefix in (("diagnostico", "diag"), ("perspectiva", "persp15d")):
        src_dir = os.path.join(REPO_ROOT, "layers", "susceptibilidad", sub_folder)
        for key, slug in CLEAN_MAP_SPECS:
            src_png = os.path.join(src_dir, f"{key}.png")
            if not os.path.exists(src_png):
                print(f"  Aviso: falta {src_png}", flush=True)
                continue
            with Image.open(src_png) as im:
                rgba = im.convert("RGBA")
                bbox = rgba.getbbox()
                if bbox:
                    rgba = rgba.crop(bbox)
                if upscale > 1:
                    rgba = rgba.resize((rgba.width * upscale, rgba.height * upscale), Image.Resampling.NEAREST)
                canvas = Image.new("RGB", (rgba.width + 2 * pad, rgba.height + 2 * pad), (255, 255, 255))
                canvas.paste(rgba, (pad, pad), mask=rgba.split()[-1])
                out_name = f"{prefix}_{slug}.png"
                out_path = os.path.join(maps_dir, out_name)
                canvas.save(out_path, format="PNG", dpi=(300, 300), optimize=True)
                kb = os.path.getsize(out_path) / 1024.0
                print(f"  ✓ {out_name} ({canvas.width}×{canvas.height} px · 300 DPI · {kb:.0f} KB)", flush=True)
                exported.append(out_path)

    return period_id, exported


def clean_legacy_formatted_maps(remote_dir: str) -> int:
    """Elimina los mapas cartográficos con formato antiguos (mapa_01..07.png/pdf) en 04_MAPAS_BOLETIN."""
    if _requests is None:
        return 0
    norm_dir = remote_dir.strip("/")
    if not norm_dir.startswith("PRODUCTOS_BOLETIN/") or not norm_dir.endswith("/04_MAPAS_BOLETIN"):
        return 0
    base_url, auth = resolve_clima_connection()
    if not base_url or not auth:
        return 0
    items = list_remote_dir(base_url, norm_dir, auth)
    removed = 0
    for it in items:
        name = it.get("name", "")
        if not it.get("is_dir") and name.startswith("mapa_0") and (name.endswith(".png") or name.endswith(".pdf")):
            enc = _encode_remote_path(f"{norm_dir}/{name}")
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=20)
                if resp.status_code in (200, 204, 404):
                    removed += 1
                    print(f"  ✓ Limpieza mapas con formato en ownCloud: eliminado {name}", flush=True)
            except Exception:
                pass
    return removed


PDF_WHITE_CSS = """
  @page { size: letter portrait; margin: 11mm 10mm 13mm 10mm; }
  html, body {
    background: #ffffff !important;
    color: #0f172a !important;
    overflow: visible !important;
    height: auto !important;
    font-family: 'Segoe UI', Arial, sans-serif !important;
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }
  .bulletin-shell, .bulletin-wrap, .bulletin-body {
    background: #ffffff !important;
    overflow: visible !important;
    height: auto !important;
    max-width: 100% !important;
    padding: 0 !important;
    margin: 0 !important;
  }
  .sticky-nav, #loadingBanner, .pill-bar { display: none !important; }
  .boletin-section {
    display: block !important;
    background: #ffffff !important;
    padding: 2px 0 10px 0 !important;
    margin-bottom: 6px !important;
    border-bottom: none !important;
  }
  #sec-amenazas, #sec-inab, #sec-incentivos, #sec-territorio, #sec-suelo {
    break-before: page !important;
    page-break-before: always !important;
  }
  .hero, .hero-header, .hero-banner, .hero-card {
    background: #f8fafc !important;
    background-image: none !important;
    border: 1.5px solid #cbd5e1 !important;
    border-left: 5px solid #4d7c0f !important;
    color: #0f172a !important;
    padding: 14px 16px !important;
    border-radius: 10px !important;
    margin-bottom: 12px !important;
    box-shadow: none !important;
  }
  .hero h1, .hero-header h1, .hero-banner h1, .hero-title, h1, h2.section-title {
    color: #0f172a !important;
  }
  .hero p, .hero-header p, .hero-subtitle, .section-lead, .hero-sub, .card-sub, .kpi-foot, .v-sub {
    color: #475569 !important;
  }
  .section-eyebrow {
    color: #3f6212 !important;
    background: transparent !important;
    border-color: transparent !important;
    font-weight: 700 !important;
  }
  .section-eyebrow span, .hero-period-tag, #heroPeriodTag {
    color: #3f6212 !important;
    background: transparent !important;
    border: none !important;
  }
  .meta-strip {
    display: flex !important;
    flex-wrap: wrap !important;
    gap: 6px !important;
    margin-top: 8px !important;
  }
  .meta-chip {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    color: #334155 !important;
  }
  .meta-chip strong { color: #0f172a !important; }
  .grid-2 {
    display: grid !important;
    grid-template-columns: 1fr 1fr !important;
    gap: 10px !important;
    margin-bottom: 10px !important;
  }
  .grid-2-uneven {
    display: grid !important;
    grid-template-columns: 1.15fr 1fr !important;
    gap: 10px !important;
    margin-bottom: 10px !important;
  }
  .kpi-grid {
    display: grid !important;
    grid-template-columns: repeat(4, 1fr) !important;
    gap: 8px !important;
    margin-bottom: 10px !important;
    break-inside: avoid !important;
  }
  .kpi-grid.cols-3 {
    grid-template-columns: repeat(3, 1fr) !important;
  }
  .narrative-box {
    background: #f8fafc !important;
    border: 1px solid #cbd5e1 !important;
    border-left: 4px solid #4d7c0f !important;
    color: #1e293b !important;
    padding: 10px 14px !important;
    margin-bottom: 10px !important;
    font-size: 11.5px !important;
    line-height: 1.48 !important;
    break-inside: avoid !important;
  }
  .narrative-box.rep-accent { border-left-color: #a21caf !important; }
  .narrative-box strong, .split-banner strong, .mod-chip strong, .tech-note strong, td strong {
    color: #0f172a !important;
  }
  .hl-accent { color: #3f6212 !important; font-weight: 700 !important; }
  .hl-warn { color: #c2410c !important; font-weight: 700 !important; }
  .hl-rep { color: #86198f !important; font-weight: 700 !important; }
  .split-banner {
    background: #f8fafc !important;
    border: 1px solid #cbd5e1 !important;
    color: #1e293b !important;
    padding: 8px 12px !important;
    font-size: 11.5px !important;
    break-inside: avoid !important;
  }
  .split-banner.inc { border-left: 4px solid #4d7c0f !important; }
  .split-banner.rep { border-left: 4px solid #a21caf !important; }
  .kpi-card {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    color: #0f172a !important;
    box-shadow: none !important;
    padding: 9px 11px !important;
    break-inside: avoid !important;
  }
  .kpi-card.accent-border { border-top: 3px solid #4d7c0f !important; }
  .kpi-card.warn-border { border-top: 3px solid #ea580c !important; }
  .kpi-card.rep-border { border-top: 3px solid #a21caf !important; }
  .kpi-label { color: #475569 !important; font-size: 9.5px !important; }
  .kpi-value { color: #0f172a !important; font-size: 18px !important; }
  .kpi-value.accent { color: #3f6212 !important; }
  .kpi-value.warn { color: #c2410c !important; }
  .kpi-value.rep { color: #86198f !important; }
  .kpi-value.info { color: #0369a1 !important; }
  .kpi-foot { font-size: 9.5px !important; }
  .card {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    color: #0f172a !important;
    box-shadow: none !important;
    padding: 10px 12px !important;
    break-inside: avoid !important;
    page-break-inside: avoid !important;
  }
  .card.inc-panel { border-top: 3px solid #4d7c0f !important; }
  .card.rep-panel { border-top: 3px solid #a21caf !important; }
  .card-header { border-bottom: 1px solid #e2e8f0 !important; padding-bottom: 6px !important; margin-bottom: 8px !important; }
  .card-title { color: #0f172a !important; font-size: 12px !important; }
  .card-sub { font-size: 10px !important; }
  .chart-box { height: 225px !important; min-height: 225px !important; width: 100% !important; }
  .chart-box.tall { height: 265px !important; min-height: 265px !important; width: 100% !important; }
  .chart-box.short { height: 195px !important; min-height: 195px !important; width: 100% !important; }
  .map-frame {
    background: #ffffff !important;
    border: 1px solid #e2e8f0 !important;
    height: 250px !important;
    min-height: 250px !important;
  }
  .map-frame img { max-height: 230px !important; filter: none !important; }
  .map-badge {
    background: #f1f5f9 !important;
    color: #0f172a !important;
    border: 1px solid #cbd5e1 !important;
  }
  .map-stat-badge {
    background: rgba(255, 255, 255, 0.94) !important;
    color: #0f172a !important;
    border: 1px solid #cbd5e1 !important;
  }
  .legend-inline {
    background: #f8fafc !important;
    border: 1px solid #e2e8f0 !important;
    color: #1e293b !important;
    padding: 6px 10px !important;
    margin-bottom: 10px !important;
  }
  .legend-inline strong { color: #0f172a !important; }
  .legend-item { color: #1e293b !important; font-size: 10.5px !important; }
  .table-scroll { overflow: visible !important; break-inside: avoid !important; }
  table { background: #ffffff !important; color: #0f172a !important; border-collapse: collapse !important; font-size: 10px !important; }
  thead th {
    background: #f1f5f9 !important;
    color: #0f172a !important;
    border-bottom: 1.5px solid #cbd5e1 !important;
    padding: 5px 6px !important;
  }
  thead th.rep-th { background: #fdf4ff !important; color: #86198f !important; }
  tbody td {
    color: #1e293b !important;
    border-bottom: 1px solid #e2e8f0 !important;
    padding: 5px 6px !important;
  }
  tbody tr:nth-child(even) { background: #f8fafc !important; }
  .mod-chip {
    background: #f1f5f9 !important;
    border: 1px solid #cbd5e1 !important;
    color: #1e293b !important;
    font-size: 9.5px !important;
  }
  .tech-note {
    background: #f8fafc !important;
    border: 1px solid #cbd5e1 !important;
    color: #1e293b !important;
    padding: 10px 12px !important;
    margin-top: 10px !important;
    font-size: 10.5px !important;
    break-inside: avoid !important;
  }
  .val-grid {
    display: grid !important;
    grid-template-columns: repeat(5, 1fr) !important;
    gap: 6px !important;
  }
  .val-item {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    color: #0f172a !important;
    padding: 6px 8px !important;
  }
  .v-name { color: #475569 !important; font-size: 9px !important; }
  .v-stat { color: #0f172a !important; font-size: 10.5px !important; }
  .v-sub { font-size: 9px !important; }
  .bulletin-footer {
    display: block !important;
    background: #f8fafc !important;
    border-top: 1px solid #cbd5e1 !important;
    color: #475569 !important;
    margin-top: 12px !important;
    padding: 8px 10px !important;
    font-size: 9.5px !important;
  }
  .risk-badge { color: #ffffff !important; }
  .trend-pill { border: 1px solid #cbd5e1 !important; }
  .trend-up { background: #ffedd5 !important; color: #9a3412 !important; }
  .trend-down { background: #dcfce7 !important; color: #166534 !important; }
  .trend-flat { background: #f1f5f9 !important; color: #334155 !important; }
  #regInabZeroNote { color: #475569 !important; font-size: 10px !important; }
  .astronium-cover-logo {
    position: relative !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    background: #ffffff !important;
    min-height: 58px !important;
    padding: 0 0 8px 0 !important;
    margin: 0 0 10px 0 !important;
    border-bottom: 1.5px solid #e2e8f0 !important;
    break-inside: avoid !important;
  }
  .astronium-cover-logo img.logo-astronium {
    height: 54px !important;
    width: auto !important;
    object-fit: contain !important;
    display: block !important;
  }
  .astronium-cover-logo img.logo-inab {
    position: absolute !important;
    right: 2px !important;
    top: 50% !important;
    transform: translateY(-56%) !important;
    height: 52px !important;
    width: auto !important;
    object-fit: contain !important;
    display: block !important;
  }
"""

METODOLOGIA_PDF_CSS = """
  :root {
    --bg: #ffffff !important;
    --surface: #ffffff !important;
    --surface-2: #f8fafc !important;
    --surface-3: #f1f5f9 !important;
    --border: #cbd5e1 !important;
    --border-accent: #84cc16 !important;
    --accent: #3f6212 !important;
    --text: #0f172a !important;
    --text-soft: #1e293b !important;
    --muted: #475569 !important;
  }
  html, body {
    background: #ffffff !important;
    color: #0f172a !important;
    overflow: visible !important;
    height: auto !important;
    font-size: 12.2px !important;
    font-family: 'Segoe UI', Arial, sans-serif !important;
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }
  .app-shell, .bulletin-shell, .bulletin-wrap {
    display: block !important;
    height: auto !important;
    max-height: none !important;
    overflow: visible !important;
    background: #ffffff !important;
    max-width: 100% !important;
    padding: 0 !important;
    margin: 0 !important;
  }
  #stickyNav, .sticky-nav, #loadingBanner, .bulletin-footer, .catalog-toolbar, #layerCountBar, .chevron, .pill-bar {
    display: none !important;
  }
  .astronium-cover-logo {
    position: relative !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    background: #ffffff !important;
    min-height: 58px !important;
    padding: 0 0 8px 0 !important;
    margin: 0 0 10px 0 !important;
    border-bottom: 1.5px solid #e2e8f0 !important;
    break-inside: avoid !important;
  }
  .astronium-cover-logo img.logo-astronium {
    height: 54px !important;
    width: auto !important;
    object-fit: contain !important;
    display: block !important;
  }
  .astronium-cover-logo img.logo-inab {
    position: absolute !important;
    right: 2px !important;
    top: 50% !important;
    transform: translateY(-56%) !important;
    height: 52px !important;
    width: auto !important;
    object-fit: contain !important;
    display: block !important;
  }
  .boletin-section {
    display: block !important;
    background: #ffffff !important;
    border: none !important;
    border-radius: 0 !important;
    padding: 0 0 10px 0 !important;
    margin: 0 0 12px 0 !important;
    box-shadow: none !important;
  }
  #sec-validacion, #sec-metadatos, #sec-referencias {
    page-break-before: always !important;
    break-before: page !important;
  }
  .section-eyebrow, .section-eyebrow span {
    color: #3f6212 !important;
    background: transparent !important;
    border: none !important;
    font-size: 9.8px !important;
    font-weight: 700 !important;
  }
  .section-title, h1, h2 {
    color: #0f172a !important;
    font-size: 16.5px !important;
    border-bottom: 2px solid #4d7c0f !important;
    padding-bottom: 4px !important;
    margin-bottom: 7px !important;
  }
  .section-lead { color: #475569 !important; font-size: 11.4px !important; margin-bottom: 10px !important; }
  .hero-header {
    background: #f8fafc !important;
    background-image: none !important;
    border: 1.5px solid #cbd5e1 !important;
    border-left: 5px solid #4d7c0f !important;
    border-radius: 9px !important;
    padding: 12px 15px !important;
    margin-bottom: 10px !important;
    box-shadow: none !important;
    break-inside: avoid !important;
  }
  .hero-title { color: #0f172a !important; font-size: 18px !important; border-bottom: none !important; padding-bottom: 0 !important; }
  .hero-subtitle { color: #475569 !important; font-size: 11.2px !important; }
  .meta-strip { border-top: 1px solid #cbd5e1 !important; margin-top: 8px !important; padding-top: 8px !important; display: flex !important; flex-wrap: wrap !important; gap: 6px !important; }
  .meta-chip { background: #ffffff !important; border: 1px solid #cbd5e1 !important; color: #334155 !important; font-size: 10px !important; padding: 3px 8px !important; }
  .meta-chip strong { color: #3f6212 !important; }
  .narrative-box {
    background: #f8fafc !important;
    border: 1px solid #cbd5e1 !important;
    border-left: 3.5px solid #4d7c0f !important;
    border-radius: 0 7px 7px 0 !important;
    color: #1e293b !important;
    font-size: 11px !important;
    line-height: 1.46 !important;
    padding: 9px 12px !important;
    margin-bottom: 10px !important;
    break-inside: avoid !important;
  }
  .narrative-box strong, td strong, .achievement-card strong, .formula-desc strong, .layer-note strong, .layer-cite strong, .ref-list li strong {
    color: #0f172a !important;
  }
  strong[style*="#b5e65b"], strong[style*="b5e65b"], .hl-accent { color: #3f6212 !important; font-weight: 800 !important; }
  .kpi-grid { display: grid !important; grid-template-columns: repeat(4, minmax(0, 1fr)) !important; gap: 8px !important; margin-bottom: 10px !important; break-inside: avoid !important; }
  .kpi-card { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-radius: 7px !important; padding: 8px 10px !important; break-inside: avoid !important; }
  .kpi-card.accent-border { border-color: #84cc16 !important; background: #f7fee7 !important; }
  .kpi-card.info-border { border-color: #38bdf8 !important; background: #f0f9ff !important; }
  .kpi-card.warn-border { border-color: #fb923c !important; background: #fff7ed !important; }
  .kpi-label { color: #475569 !important; font-size: 8.8px !important; }
  .kpi-value { color: #0f172a !important; font-size: 16px !important; }
  .kpi-value.accent { color: #3f6212 !important; }
  .kpi-value.info { color: #0369a1 !important; }
  .kpi-value.warn { color: #c2410c !important; }
  .kpi-foot { color: #475569 !important; font-size: 9.2px !important; }
  .grid-2 { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)) !important; gap: 10px !important; margin-bottom: 10px !important; }
  #sec-alcances .grid-2, #sec-alcances .grid-2-uneven { grid-template-columns: 1fr !important; }
  .achievements-grid, .formula-grid, .glossary-grid, .meta-kv-grid { display: grid !important; grid-template-columns: repeat(3, minmax(0, 1fr)) !important; gap: 7px !important; margin-bottom: 10px !important; }
  .layer-notes-grid { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)) !important; gap: 6px !important; margin-bottom: 7px !important; }
  .card { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-radius: 8px !important; padding: 9px 11px !important; break-inside: avoid !important; overflow: hidden !important; min-width: 0 !important; }
  .card-header { border-bottom: 1px solid #e2e8f0 !important; padding-bottom: 5px !important; margin-bottom: 7px !important; }
  .card-title { color: #0f172a !important; font-size: 11.2px !important; }
  .card-sub { color: #475569 !important; font-size: 9.2px !important; }
  .chart-box { position: relative !important; width: 100% !important; height: 205px !important; overflow: hidden !important; }
  .chart-box canvas { max-width: 100% !important; }
  .achievement-card { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-top: 3px solid #4d7c0f !important; border-radius: 7px !important; padding: 8px 10px !important; break-inside: avoid !important; }
  .achievement-card h4 { color: #3f6212 !important; font-size: 10.8px !important; margin-bottom: 3px !important; }
  .achievement-card p { color: #334155 !important; font-size: 9.8px !important; line-height: 1.38 !important; }
  .formula-card { background: #f8fafc !important; border: 1px solid #cbd5e1 !important; border-left: 3px solid #4d7c0f !important; border-radius: 7px !important; padding: 7px 9px !important; break-inside: avoid !important; }
  .formula-name { color: #3f6212 !important; font-size: 9.4px !important; font-weight: 800 !important; margin-bottom: 3px !important; }
  .formula-expr { background: #ffffff !important; border: 1px solid #e2e8f0 !important; border-radius: 5px !important; padding: 4px 6px !important; color: #0f172a !important; font-size: 9.5px !important; white-space: normal !important; word-break: break-word !important; margin-bottom: 4px !important; }
  .formula-desc { color: #475569 !important; font-size: 9.3px !important; line-height: 1.35 !important; }
  .gloss-item { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-radius: 6px !important; padding: 5px 7px !important; break-inside: avoid !important; }
  .gloss-term { color: #3f6212 !important; font-size: 9.6px !important; }
  .gloss-def { color: #334155 !important; font-size: 9px !important; line-height: 1.3 !important; }
  .badge { font-size: 8.8px !important; padding: 2px 6px !important; font-weight: 700 !important; }
  .badge-accent, .badge-ok { background: #ecfccb !important; color: #365314 !important; border: 1px solid #a3e635 !important; }
  .badge-info { background: #e0f2fe !important; color: #075985 !important; border: 1px solid #7dd3fc !important; }
  .badge-warn { background: #ffedd5 !important; color: #9a3412 !important; border: 1px solid #fdba74 !important; }
  .badge-rep { background: #f3e8ff !important; color: #6b21a8 !important; border: 1px solid #d8b4fe !important; }
  .badge-muted { background: #f1f5f9 !important; color: #334155 !important; border: 1px solid #cbd5e1 !important; }
  .table-scroll { overflow: visible !important; border: 1px solid #cbd5e1 !important; border-radius: 6px !important; background: #ffffff !important; }
  table { width: 100% !important; border-collapse: collapse !important; font-size: 9.2px !important; }
  th { background: #f1f5f9 !important; color: #0f172a !important; border-bottom: 1.5px solid #cbd5e1 !important; padding: 5px !important; font-size: 8.4px !important; white-space: normal !important; }
  td { color: #1e293b !important; border-bottom: 1px solid #e2e8f0 !important; padding: 4.5px 5px !important; white-space: normal !important; }
  td.num { white-space: nowrap !important; }
  tbody tr:nth-child(even) { background: #f8fafc !important; }
  tr { break-inside: avoid !important; }
  .pdf-cat-banner { background: #fff7ed; border: 1px solid #fdba74; border-left: 4px solid #ea580c; border-radius: 6px; padding: 6px 10px; margin-bottom: 10px; font-size: 10.2px; color: #7c2d12; font-weight: 600; }
  details.layer-card { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-radius: 8px !important; margin-bottom: 10px !important; break-inside: avoid !important; }
  details.layer-card > summary { background: #f8fafc !important; border-bottom: 1px solid #e2e8f0 !important; padding: 7px 11px !important; list-style: none !important; }
  .layer-name { color: #0f172a !important; font-size: 11.8px !important; font-weight: 800 !important; }
  .layer-brief { color: #475569 !important; font-size: 9.8px !important; }
  .layer-body { background: #ffffff !important; padding: 8px 11px !important; }
  .layer-formula-box { background: #f7fee7 !important; border: 1px solid #a3e635 !important; border-left: 3.5px solid #4d7c0f !important; border-radius: 6px !important; padding: 6px 9px !important; margin-bottom: 7px !important; }
  .layer-formula-label { color: #3f6212 !important; font-size: 9px !important; font-weight: 800 !important; }
  .layer-formula-code { color: #0f172a !important; background: #ffffff !important; border: 1px solid #d9f99d !important; padding: 4px 7px !important; border-radius: 5px !important; font-size: 10px !important; margin: 3px 0 !important; white-space: normal !important; word-break: break-word !important; }
  .layer-formula-vars { color: #334155 !important; font-size: 9.6px !important; }
  .meta-kv { background: #f8fafc !important; border: 1px solid #e2e8f0 !important; border-radius: 5px !important; padding: 5px 7px !important; }
  .meta-kv .k { color: #475569 !important; font-size: 8.4px !important; }
  .meta-kv .v { color: #0f172a !important; font-size: 9.6px !important; }
  .layer-note { background: #f8fafc !important; border: 1px solid #e2e8f0 !important; border-radius: 5px !important; padding: 6px 8px !important; color: #1e293b !important; font-size: 9.5px !important; line-height: 1.4 !important; }
  .layer-notes-grid > .layer-note:first-child { grid-column: 1 / -1 !important; }
  .layer-note.limit { background: #fff7ed !important; border-color: #fed7aa !important; color: #7c2d12 !important; }
  .layer-note.limit strong { color: #9a3412 !important; }
  .layer-cite { background: #f1f5f9 !important; border: 1px solid #cbd5e1 !important; border-radius: 5px !important; padding: 5px 8px !important; color: #334155 !important; font-size: 9.2px !important; }
  .ref-list { gap: 3px !important; }
  .ref-list li { background: #f8fafc !important; border: 1px solid #e2e8f0 !important; color: #1e293b !important; font-size: 9px !important; line-height: 1.3 !important; padding: 3.5px 7px !important; break-inside: avoid !important; }
  .ref-list li em { color: #334155 !important; font-style: italic !important; }
  .formula-pill, code { background: #f1f5f9 !important; color: #0f172a !important; border: 1px solid #cbd5e1 !important; }
  .notice-panel { background: #f7fee7 !important; border: 1.5px solid #84cc16 !important; border-radius: 8px !important; padding: 7px 10px !important; margin-top: 7px !important; break-inside: avoid !important; }
  .notice-panel-title { color: #3f6212 !important; font-size: 10.8px !important; }
  .notice-panel-sub { color: #475569 !important; font-size: 9px !important; }
  .notice-panel-body { color: #1e293b !important; font-size: 9.4px !important; }
"""

CHART_LIGHT_INIT_JS = r"""
(() => {
  const MAP_COLORS = (c) => {
    if (typeof c !== 'string') return c;
    const low = c.toLowerCase().trim();
    if (low === '#b5e65b') return '#4d7c0f';
    if (low === 'rgba(181, 230, 91, 0.35)' || low === 'rgba(181,230,91,0.35)') return 'rgba(77, 124, 15, 0.28)';
    if (low === 'rgba(181, 230, 91, 0.16)' || low === 'rgba(181,230,91,0.16)') return 'rgba(77, 124, 15, 0.14)';
    if (low === '#e879f9') return '#9333ea';
    if (low === 'rgba(232, 121, 249, 0.32)' || low === 'rgba(232,121,249,0.32)') return 'rgba(147, 51, 234, 0.24)';
    if (low === 'rgba(255,255,255,0.22)' || low === 'rgba(255, 255, 255, 0.22)') return 'rgba(37, 99, 235, 0.22)';
    if (low === '#ffffff' || low === '#fff') return '#1d4ed8';
    if (low === '#38bdf8') return '#0284c7';
    if (low === '#facc15') return '#d97706';
    if (low === '#000000' || low === '#000') return '#ffffff';
    return c;
  };
  function patchChartConfig(cfg) {
    if (!cfg) return cfg;
    cfg.options = cfg.options || {};
    cfg.options.animation = false;
    cfg.options.responsive = true;
    cfg.options.maintainAspectRatio = false;
    cfg.options.devicePixelRatio = 2;
    if (cfg.data && Array.isArray(cfg.data.datasets)) {
      for (const ds of cfg.data.datasets) {
        if (Array.isArray(ds.backgroundColor)) ds.backgroundColor = ds.backgroundColor.map(MAP_COLORS);
        else if (typeof ds.backgroundColor === 'string') ds.backgroundColor = MAP_COLORS(ds.backgroundColor);
        if (Array.isArray(ds.borderColor)) ds.borderColor = ds.borderColor.map(MAP_COLORS);
        else if (typeof ds.borderColor === 'string') ds.borderColor = (cfg.type === 'doughnut' || cfg.type === 'pie') ? '#ffffff' : MAP_COLORS(ds.borderColor);
        if (typeof ds.pointBackgroundColor === 'string') ds.pointBackgroundColor = MAP_COLORS(ds.pointBackgroundColor);
        if (typeof ds.pointBorderColor === 'string') ds.pointBorderColor = '#ffffff';
      }
    }
    const p = cfg.options.plugins = cfg.options.plugins || {};
    if (p.legend) {
      p.legend.labels = p.legend.labels || {};
      p.legend.labels.color = '#1e293b';
      p.legend.labels.font = Object.assign({}, p.legend.labels.font || {}, { size: 10.5, weight: '600' });
    }
    if (cfg.options.scales) {
      for (const sk of Object.keys(cfg.options.scales)) {
        const sc = cfg.options.scales[sk];
        if (!sc) continue;
        sc.ticks = sc.ticks || {};
        sc.ticks.color = '#1e293b';
        if (sc.title) sc.title.color = '#334155';
        if (sc.grid && sc.grid.display !== false) sc.grid.color = 'rgba(15, 23, 42, 0.12)';
      }
    }
    return cfg;
  }
  let _origChart = null;
  Object.defineProperty(window, 'Chart', {
    configurable: true, enumerable: true,
    get() { return _origChart; },
    set(RealChart) {
      if (!RealChart || RealChart.__inabPatched) { _origChart = RealChart; return; }
      function PatchedChart(ctx, cfg) { return new RealChart(ctx, patchChartConfig(cfg)); }
      Object.setPrototypeOf(PatchedChart, RealChart);
      PatchedChart.prototype = RealChart.prototype;
      PatchedChart.__inabPatched = true;
      RealChart.defaults.color = '#1e293b';
      RealChart.defaults.borderColor = 'rgba(15, 23, 42, 0.12)';
      _origChart = PatchedChart;
    }
  });
})();
"""


def _inject_astronium_logo_js(target_section_id: str) -> str:
    return f"""() => {{
        const sec = document.getElementById('{target_section_id}');
        if (!sec || document.getElementById('astroniumCoverLogo')) return;
        const wrap = document.createElement('div');
        wrap.id = 'astroniumCoverLogo';
        wrap.className = 'astronium-cover-logo';
        wrap.innerHTML = '<img class="logo-astronium" src="assets/logos/astronium.png" alt="AstrOnium · Monitoreo Climático Forestal" /><img class="logo-inab" src="assets/logos/inab_oficial.png" alt="Instituto Nacional de Bosques (INAB)" />';
        sec.insertBefore(wrap, sec.firstChild);
    }}"""


def export_boletin_pdf(out_dir: str) -> tuple:
    """
    Genera el PDF editorial en fondo blanco del Boletín Climático Forestal completo
    con logo AstrOnium centrado en la parte superior de la primera página, siguiendo
    el orden oficial: resumen, amenazas, inab, incentivos, territorio, suelo.
    """
    from playwright.sync_api import sync_playwright

    json_path = os.path.join(REPO_ROOT, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    with open(json_path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    meta = doc.get("meta") or {}
    period_id = meta.get("period_id") or "actual"
    period_label = meta.get("period_label") or period_id

    os.makedirs(out_dir, exist_ok=True)
    pdf_path = os.path.join(out_dir, f"Boletin_Climatico_Forestal_INAB_{period_id}.pdf")
    httpd, port = start_local_server(REPO_ROOT)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 980, "height": 900}, device_scale_factor=2)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/boletin.html", wait_until="networkidle")
            page.wait_for_function(
                "() => window.Chart && Object.keys(window.Chart.instances || {}).length >= 15",
                timeout=20000,
            )
            page.wait_for_timeout(400)

            # Reordenar secciones al orden editorial oficial del boletín PDF
            page.evaluate("""() => {
                const first = document.getElementById('sec-resumen');
                const parent = first && first.parentNode;
                const footer = document.getElementById('bulletinFooter');
                if (!parent) return;
                const order = ['sec-resumen', 'sec-amenazas', 'sec-inab', 'sec-incentivos', 'sec-territorio', 'sec-suelo'];
                for (const id of order) {
                    const el = document.getElementById(id);
                    if (el && el.parentNode === parent) parent.insertBefore(el, footer || null);
                }
            }""")
            page.evaluate(_inject_astronium_logo_js("sec-resumen"))
            page.add_style_tag(content=PDF_WHITE_CSS)
            page.evaluate(JS_APPLY_LIGHT_CHARTS.replace(
                "card.classList.add('export-chart-card');\n    const stamp = document.createElement('div');\n    stamp.className = 'export-footer-stamp';\n    stamp.innerHTML = `<span><strong>Instituto Nacional de Bosques (INAB)</strong> · Plataforma AstrOnium · WRF INSIVUMEH 250 m</span><span>${periodLabel}</span>`;\n    card.appendChild(stamp);",
                "// PDF mode: sin pie repetido en cada tarjeta"
            ).replace(
                "rgba(71, 85, 105, 0.22)",
                "rgba(71, 85, 105, 0.30)"
            ), period_label)
            page.evaluate("""() => {
                window.dispatchEvent(new Event('resize'));
                Object.values((window.Chart && window.Chart.instances) || {}).forEach((ch) => {
                    if (ch.options.plugins && ch.options.plugins.legend && ch.options.plugins.legend.labels) {
                        ch.options.plugins.legend.labels.font = { size: 10.5, weight: '600', family: 'Segoe UI, Arial, sans-serif' };
                        ch.options.plugins.legend.labels.padding = 8;
                    }
                    if (ch.options.scales) {
                        Object.values(ch.options.scales).forEach((sc) => {
                            if (sc && sc.ticks) {
                                sc.ticks.font = { ...(sc.ticks.font || {}), size: 9.5, weight: '600' };
                            }
                        });
                    }
                    ch.resize();
                    ch.update('none');
                });
            }""")
            page.wait_for_function(
                "() => Array.from(document.images).every(img => img.complete && img.naturalWidth > 0)",
                timeout=15000,
            )
            page.wait_for_timeout(400)

            footer_tpl = (
                "<div style='width:100%;font-size:8px;color:#64748b;padding:0 10mm;"
                "display:flex;justify-content:space-between;font-family:Segoe UI,Arial,sans-serif;'>"
                f"<span>Boletín Climático Forestal · Instituto Nacional de Bosques (INAB) · {period_label}</span>"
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

    kb = os.path.getsize(pdf_path) / 1024.0
    print(f"✓ PDF Boletín en fondo blanco generado: {os.path.basename(pdf_path)} ({kb:.0f} KB)", flush=True)
    return period_id, pdf_path


def export_metodologia_pdf(out_dir: str) -> str:
    """
    Genera el PDF editorial en fondo blanco de la Metodología de Susceptibilidad
    (acerca.html: alcances, validación, 6 fichas técnicas de susceptibilidad y riesgo
    incluyendo Incendios SPPIF/WRF, y referencias + aviso de uso) con logo AstrOnium
    centrado en la parte superior de la primera página.
    """
    from playwright.sync_api import sync_playwright

    os.makedirs(out_dir, exist_ok=True)
    pdf_path = os.path.join(out_dir, "Metodologia_Susceptibilidad_AstrOnium_INAB.pdf")
    httpd, port = start_local_server(REPO_ROOT)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 840, "height": 1120}, device_scale_factor=2)
            page = ctx.new_page()
            page.add_init_script(CHART_LIGHT_INIT_JS)
            page.goto(f"http://127.0.0.1:{port}/acerca.html", wait_until="networkidle", timeout=45000)
            page.wait_for_function(
                "() => document.querySelectorAll('#layersList details.layer-card').length >= 30 && document.querySelectorAll('#tblValWrf tr').length >= 3",
                timeout=25000,
            )
            page.add_style_tag(content=METODOLOGIA_PDF_CSS)
            page.evaluate("""() => {
                const secRef = document.getElementById('sec-referencias');
                const noticeOrig = document.querySelector('#sec-arquitectura .notice-panel');
                if (secRef && noticeOrig && !secRef.querySelector('.notice-panel')) {
                    const clone = noticeOrig.cloneNode(true);
                    clone.style.marginTop = '7px';
                    secRef.appendChild(clone);
                }

                const shell = document.getElementById('bulletinShell');
                const keep = ['sec-alcances', 'sec-validacion', 'sec-metadatos', 'sec-referencias'];
                document.querySelectorAll('.boletin-section').forEach(sec => {
                    if (!keep.includes(sec.id)) {
                        sec.remove();
                    } else {
                        sec.classList.remove('hidden-section');
                    }
                });
                for (const id of keep) {
                    const sec = document.getElementById(id);
                    if (sec && shell) shell.appendChild(sec);
                }

                const wantedKeys = [
                    'estres',
                    'suscIncendiosSppif',
                    'suscSequia',
                    'suscHelada',
                    'suscDeslizamiento',
                    'calidadAire'
                ];
                const listEl = document.getElementById('layersList');
                const byKey = new Map();
                document.querySelectorAll('#layersList details.layer-card').forEach(d => {
                    const k = d.getAttribute('data-layer-key');
                    if (wantedKeys.includes(k)) byKey.set(k, d);
                    else d.remove();
                });
                for (const k of wantedKeys) {
                    const card = byKey.get(k);
                    if (card) {
                        card.setAttribute('open', 'open');
                        card.open = true;
                        listEl.appendChild(card);
                    }
                }
                if (listEl && !document.getElementById('pdfCatBanner')) {
                    const b = document.createElement('div');
                    b.id = 'pdfCatBanner';
                    b.className = 'pdf-cat-banner';
                    b.textContent = 'Fichas técnicas seleccionadas (6 capas): Estrés Hídrico Foliar, Susceptibilidad a Incendios Forestales (SPPIF / WRF INSIVUMEH), Susceptibilidad a Sequía Forestal (CDI), Susceptibilidad a Heladas, Susceptibilidad a Deslizamientos Forestales y Calidad del Aire (PM2.5).';
                    listEl.parentNode.insertBefore(b, listEl);
                }
            }""")
            page.evaluate(_inject_astronium_logo_js("sec-alcances"))
            page.evaluate("""() => {
                window.dispatchEvent(new Event('resize'));
                document.querySelectorAll('canvas').forEach(cv => {
                    try {
                        const ch = window.Chart && window.Chart.getChart ? window.Chart.getChart(cv) : null;
                        if (ch) { ch.resize(); ch.update('none'); }
                    } catch (e) {}
                });
            }""")
            page.wait_for_function(
                "() => Array.from(document.images).every(img => img.complete && img.naturalWidth > 0)",
                timeout=15000,
            )
            page.wait_for_timeout(500)

            footer_tpl = (
                "<div style='width:100%;font-size:8px;color:#64748b;padding:0 10mm;"
                "display:flex;justify-content:space-between;font-family:Segoe UI,Arial,sans-serif;'>"
                "<span>Metodología, Validación y Fichas de Susceptibilidad · Instituto Nacional de Bosques (INAB) · AstrOnium</span>"
                "<span>Página <span class='pageNumber'></span> de <span class='totalPages'></span></span>"
                "</div>"
            )
            page.pdf(
                path=pdf_path,
                format="Letter",
                scale=0.94,
                print_background=True,
                margin={"top": "11mm", "bottom": "13mm", "left": "10mm", "right": "10mm"},
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=footer_tpl,
            )
            browser.close()
    finally:
        httpd.shutdown()

    kb = os.path.getsize(pdf_path) / 1024.0
    print(f"✓ PDF Metodología en fondo blanco generado: {os.path.basename(pdf_path)} ({kb:.0f} KB)", flush=True)
    return pdf_path


def clean_legacy_boletin_duplicates(period_id: str) -> int:
    """
    Limpia en PRODUCTOS_BOLETIN/{period_id}/ los duplicados ya retirados:
      - *_250m_WGS84.tif dentro de 01_RASTERS_250M/ (conservando solo GTM + README_BOLETIN.txt)
      - Carpeta obsoleta 05_RESUMEN_CLIMATICO/ (reemplazada por 05_BOLETIN_PDF/)
    """
    if _requests is None or not period_id:
        return 0
    base_url, auth = resolve_clima_connection()
    if not base_url or not auth:
        return 0

    removed = 0
    rasters_dir = f"PRODUCTOS_BOLETIN/{period_id}/01_RASTERS_250M"
    for it in list_remote_dir(base_url, rasters_dir, auth):
        name = it.get("name", "")
        if not it.get("is_dir") and name.endswith("_WGS84.tif"):
            enc = _encode_remote_path(f"{rasters_dir}/{name}")
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=20)
                if resp.status_code in (200, 204, 404):
                    removed += 1
                    print(f"  ✓ Limpieza WGS84 duplicado en ownCloud: eliminado {name}", flush=True)
            except Exception:
                pass

    old_resumen_dir = f"PRODUCTOS_BOLETIN/{period_id}/05_RESUMEN_CLIMATICO"
    items_res = list_remote_dir(base_url, old_resumen_dir, auth)
    if items_res:
        for it in items_res:
            name = it.get("name", "")
            enc = _encode_remote_path(f"{old_resumen_dir}/{name}")
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=20)
                if resp.status_code in (200, 204, 404):
                    removed += 1
                    print(f"  ✓ Limpieza 05_RESUMEN_CLIMATICO: eliminado {name}", flush=True)
            except Exception:
                pass
        try:
            enc_dir = _encode_remote_path(old_resumen_dir)
            _requests.delete(f"{base_url}/{enc_dir}", auth=auth, timeout=20)
        except Exception:
            pass

    return removed


def _delete_remote_tree(base_url: str, remote_dir: str, auth: tuple) -> int:
    """Elimina recursivamente archivos y subcarpetas bajo remote_dir y luego la carpeta misma."""
    removed = 0
    items = list_remote_dir(base_url, remote_dir, auth)
    for it in items:
        sub_path = it.get("path", "")
        if not sub_path:
            continue
        if it.get("is_dir"):
            removed += _delete_remote_tree(base_url, sub_path, auth)
        else:
            enc = _encode_remote_path(sub_path)
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=25)
                if resp.status_code in (200, 204, 404):
                    removed += 1
                    print(f"  ✓ Eliminado: {sub_path}", flush=True)
            except Exception as exc:
                print(f"  Aviso al eliminar {sub_path}: {type(exc).__name__}", flush=True)
    enc_dir = _encode_remote_path(remote_dir)
    try:
        resp = _requests.delete(f"{base_url}/{enc_dir}", auth=auth, timeout=25)
        if resp.status_code in (200, 204):
            print(f"  ✓ Carpeta eliminada: {remote_dir}/", flush=True)
    except Exception:
        pass
    return removed


def _migrate_folder_30m_to_250m(base_url: str, auth: tuple, src_dir: str, dst_dir: str, rename_fn, tmp_dir: str) -> tuple:
    """Migra GeoTIFFs existentes de *_30M hacia *_250M antes de borrar la carpeta heredada *_30M."""
    src_items = list_remote_dir(base_url, src_dir, auth)
    if not src_items:
        return 0, 0
    existing_dst = {it["name"] for it in list_remote_dir(base_url, dst_dir, auth) if not it.get("is_dir")}
    created_cache = set()
    ensure_remote_dirs(base_url, dst_dir, auth, created_cache)
    enc_dst = _encode_remote_path(dst_dir)

    migrated = 0
    deleted = 0
    all_ok = True
    for it in src_items:
        if it.get("is_dir"):
            continue
        name = it.get("name", "")
        src_path = it.get("path", "")
        if not name.lower().endswith(".tif"):
            continue
        new_name = rename_fn(name)
        confirmed = new_name in existing_dst
        if not confirmed:
            local_tmp = os.path.join(tmp_dir, name)
            if download_remote_file(base_url, src_path, local_tmp, auth, timeout=60):
                target_url = f"{base_url}/{enc_dst}/{urllib.parse.quote(new_name)}"
                try:
                    with open(local_tmp, "rb") as fh:
                        resp = _requests.put(target_url, data=fh, auth=auth, timeout=60)
                    if resp.status_code in (200, 201, 204):
                        confirmed = True
                        migrated += 1
                        print(f"  ✓ Migrado 250 m: {src_dir}/{name} → {dst_dir}/{new_name}", flush=True)
                except Exception as exc:
                    print(f"  Aviso migrando {name}: {type(exc).__name__}", flush=True)
                finally:
                    if os.path.exists(local_tmp):
                        os.remove(local_tmp)
        if confirmed:
            enc_src = _encode_remote_path(src_path)
            try:
                resp = _requests.delete(f"{base_url}/{enc_src}", auth=auth, timeout=25)
                if resp.status_code in (200, 204, 404):
                    deleted += 1
            except Exception:
                all_ok = False
        else:
            all_ok = False

    if all_ok:
        rem = list_remote_dir(base_url, src_dir, auth)
        if not rem:
            enc_src_dir = _encode_remote_path(src_dir)
            try:
                resp = _requests.delete(f"{base_url}/{enc_src_dir}", auth=auth, timeout=25)
                if resp.status_code in (200, 204):
                    print(f"  ✓ Carpeta heredada eliminada: {src_dir}/", flush=True)
            except Exception:
                pass
    return migrated, deleted


def cleanup_legacy_github_owncloud(tmp_dir: str) -> dict:
    """
    Limpia y migra en ownCloud CLIMA/GITHUB (OWNCLOUD_CONFIG):
      1) 01_MONITOREO_DIARIO/02_CALIBRADO_30M -> 02_CALIBRADO_250M (y elimina 01_CRUDO y 02_CALIBRADO_30M)
      2) 02_CLIMATOLOGIA/02_DESPLIEGUE_30M   -> 02_DESPLIEGUE_250M (y elimina 01_NATIVO_5KM y 02_DESPLIEGUE_30M)
      3) 04_ANACAFE/01_HISTORICO             -> conserva solo .csv y elimina .geojson/.gpkg/.json antiguos
    """
    if _requests is None:
        return {"ok": False}
    base_url, auth = resolve_owncloud_connection()
    if not base_url or not auth:
        print("✗ No hay credenciales OWNCLOUD_CONFIG disponibles para limpiar GITHUB/.", flush=True)
        return {"ok": False}

    stats = {"migrated": 0, "deleted": 0}

    print("=== 1) Migrando 01_MONITOREO_DIARIO/02_CALIBRADO_30M → 02_CALIBRADO_250M ===", flush=True)
    m1, d1 = _migrate_folder_30m_to_250m(
        base_url, auth,
        "01_MONITOREO_DIARIO/02_CALIBRADO_30M",
        "01_MONITOREO_DIARIO/02_CALIBRADO_250M",
        lambda n: n.replace("_calibrado_30m.tif", "_calibrado_250m.tif").replace("_30m.tif", "_250m.tif"),
        tmp_dir,
    )
    stats["migrated"] += m1
    stats["deleted"] += d1

    print("=== 2) Eliminando 01_MONITOREO_DIARIO/01_CRUDO/ ===", flush=True)
    stats["deleted"] += _delete_remote_tree(base_url, "01_MONITOREO_DIARIO/01_CRUDO", auth)

    print("=== 3) Migrando 02_CLIMATOLOGIA/02_DESPLIEGUE_30M → 02_DESPLIEGUE_250M ===", flush=True)
    m2, d2 = _migrate_folder_30m_to_250m(
        base_url, auth,
        "02_CLIMATOLOGIA/02_DESPLIEGUE_30M",
        "02_CLIMATOLOGIA/02_DESPLIEGUE_250M",
        lambda n: n.replace("_despliegue_30m.tif", "_250m.tif").replace("_30m.tif", "_250m.tif"),
        tmp_dir,
    )
    stats["migrated"] += m2
    stats["deleted"] += d2

    print("=== 4) Eliminando 02_CLIMATOLOGIA/01_NATIVO_5KM/ ===", flush=True)
    stats["deleted"] += _delete_remote_tree(base_url, "02_CLIMATOLOGIA/01_NATIVO_5KM", auth)

    print("=== 5) Limpiando archivos no-CSV en 04_ANACAFE/01_HISTORICO/ ===", flush=True)
    for it in list_remote_dir(base_url, "04_ANACAFE/01_HISTORICO", auth):
        if it.get("is_dir"):
            continue
        name = it.get("name", "")
        if name.lower().endswith(".csv"):
            print(f"  • Conservado (CSV): 04_ANACAFE/01_HISTORICO/{name}", flush=True)
            continue
        if any(name.lower().endswith(ext) for ext in (".geojson", ".gpkg", ".json")):
            sub_path = it.get("path", "")
            enc = _encode_remote_path(sub_path)
            try:
                resp = _requests.delete(f"{base_url}/{enc}", auth=auth, timeout=25)
                if resp.status_code in (200, 204, 404):
                    stats["deleted"] += 1
                    print(f"  ✓ Eliminado: {sub_path}", flush=True)
            except Exception as exc:
                print(f"  Aviso al eliminar {sub_path}: {type(exc).__name__}", flush=True)

    print("=== Verificación final en CLIMA/GITHUB ===", flush=True)
    for chk in ("01_MONITOREO_DIARIO", "02_CLIMATOLOGIA", "04_ANACAFE/01_HISTORICO"):
        entries = [f"{x['name']}{'/' if x['is_dir'] else ''}" for x in list_remote_dir(base_url, chk, auth)]
        print(f"  {chk}/ → {entries}", flush=True)

    stats["ok"] = True
    return stats


def main():
    parser = argparse.ArgumentParser(description="Exporta gráficos, PDF y mapas limpios en fondo blanco (300 DPI) para ownCloud")
    parser.add_argument("--out-dir", default="", help="Carpeta local de salida (si se omite, usa temporal)")
    parser.add_argument("--scale", type=int, default=4, help="Factor de escala retina para gráficos (por defecto 4x ≈ 3,440 px)")
    parser.add_argument("--upload", action="store_true", help="Subir archivos generados a ownCloud PRODUCTOS_BOLETIN/{period_id}/")
    parser.add_argument("--clean-legacy", action="store_true", help="Eliminar gráficos v1 antiguos (grafico_01..05*.png) en 03_GRAFICOS_PNG")
    parser.add_argument("--export-clean-maps", action="store_true", help="Exportar también los 12 mapas PNG limpios sobre fondo blanco a 04_MAPAS_BOLETIN")
    parser.add_argument("--maps-only", action="store_true", help="Exportar únicamente los 12 mapas PNG limpios sobre fondo blanco (sin abrir Chromium)")
    parser.add_argument("--clean-legacy-maps", action="store_true", help="Eliminar mapas con formato antiguos (mapa_01..07.png/pdf) en 04_MAPAS_BOLETIN")
    parser.add_argument("--export-pdf", action="store_true", help="Generar y subir el PDF del boletín en fondo blanco a 05_BOLETIN_PDF")
    parser.add_argument("--pdf-only", action="store_true", help="Generar y subir únicamente el PDF del boletín en fondo blanco")
    parser.add_argument("--cleanup-duplicates", action="store_true", help="Eliminar *_WGS84.tif y 05_RESUMEN_CLIMATICO en ownCloud PRODUCTOS_BOLETIN/{period_id}/")
    parser.add_argument("--cleanup-github-only", action="store_true", help="Migrar *_30M → *_250M y eliminar carpetas heredadas (01_CRUDO, 01_NATIVO_5KM, ANACAFE no-CSV) en ownCloud GITHUB/")
    args = parser.parse_args()

    tmp_dir = None
    out_dir = args.out_dir
    if not out_dir:
        tmp_dir = tempfile.mkdtemp(prefix="inab_boletin_exports_")
        out_dir = tmp_dir

    try:
        if args.cleanup_github_only:
            res = cleanup_legacy_github_owncloud(out_dir)
            if not res.get("ok"):
                sys.exit(1)
            print(f"✓ Limpieza y migración en ownCloud GITHUB/ completada: {res['migrated']} archivos migrados a 250 m, {res['deleted']} obsoletos eliminados.", flush=True)
            return

        period_id = None

        if not args.maps_only and not args.pdf_only:
            period_id, _period_label, png_files = export_all_boletin_charts(out_dir, scale=max(2, min(5, args.scale)))
            print(f"✓ Total gráficos exportados ({period_id}): {len(png_files)} PNG.", flush=True)

            if args.upload and png_files:
                remote_dir = f"PRODUCTOS_BOLETIN/{period_id}/03_GRAFICOS_PNG"
                if args.clean_legacy:
                    clean_legacy_v1_charts(remote_dir)
                uploads = [{"local_path": p, "remote_dir": remote_dir} for p in png_files]
                ok_n = upload_files_to_clima(uploads, max_total_seconds=240)
                print(f"✓ ownCloud [{remote_dir}] sincronizado: {ok_n}/{len(uploads)} gráficos.", flush=True)
                if ok_n < len(uploads):
                    sys.exit(1)

        if args.export_pdf or args.pdf_only:
            p_period_id, pdf_path = export_boletin_pdf(out_dir)
            met_pdf_path = export_metodologia_pdf(out_dir)
            period_id = period_id or p_period_id
            pdf_files = [p for p in (pdf_path, met_pdf_path) if p and os.path.exists(p)]
            if args.upload and pdf_files:
                remote_pdf_dir = f"PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF"
                uploads_pdf = [{"local_path": p, "remote_dir": remote_pdf_dir} for p in pdf_files]
                ok_p = upload_files_to_clima(uploads_pdf, max_total_seconds=180)
                print(f"✓ ownCloud [{remote_pdf_dir}] sincronizado: {ok_p}/{len(uploads_pdf)} PDFs.", flush=True)
                if ok_p < len(uploads_pdf):
                    sys.exit(1)

        if args.export_clean_maps or args.maps_only:
            m_period_id, map_files = export_clean_white_maps_from_layers(out_dir, upscale=3, pad=80)
            period_id = period_id or m_period_id
            print(f"✓ Total mapas PNG limpios exportados ({period_id}): {len(map_files)} PNG.", flush=True)

            if args.upload and map_files:
                remote_maps_dir = f"PRODUCTOS_BOLETIN/{period_id}/04_MAPAS_BOLETIN"
                if args.clean_legacy_maps:
                    clean_legacy_formatted_maps(remote_maps_dir)
                uploads = [{"local_path": p, "remote_dir": remote_maps_dir} for p in map_files]
                ok_m = upload_files_to_clima(uploads, max_total_seconds=240)
                print(f"✓ ownCloud [{remote_maps_dir}] sincronizado: {ok_m}/{len(uploads)} mapas limpios.", flush=True)
                if ok_m < len(uploads):
                    sys.exit(1)

        if args.cleanup_duplicates and args.upload and period_id:
            n_del = clean_legacy_boletin_duplicates(period_id)
            print(f"✓ Limpieza de duplicados en PRODUCTOS_BOLETIN/{period_id}: {n_del} elementos eliminados.", flush=True)
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
