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
from playwright.sync_api import sync_playwright

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

try:
    import requests as _requests
except ImportError:
    _requests = None

from owncloud_client import (
    _encode_remote_path,
    list_remote_dir,
    resolve_clima_connection,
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


def main():
    parser = argparse.ArgumentParser(description="Exporta los 15 gráficos actuales de boletin.html en fondo blanco (300 DPI)")
    parser.add_argument("--out-dir", default="", help="Carpeta local de salida (si se omite, usa temporal)")
    parser.add_argument("--scale", type=int, default=4, help="Factor de escala retina (por defecto 4x ≈ 3,440 px de ancho)")
    parser.add_argument("--upload", action="store_true", help="Subir los 15 PNG a ownCloud CLIMA/PRODUCTOS_BOLETIN/{period_id}/03_GRAFICOS_PNG")
    parser.add_argument("--clean-legacy", action="store_true", help="Eliminar gráficos v1 antiguos (grafico_01..05*.png) al subir")
    args = parser.parse_args()

    tmp_dir = None
    out_dir = args.out_dir
    if not out_dir:
        tmp_dir = tempfile.mkdtemp(prefix="inab_boletin_charts_")
        out_dir = tmp_dir

    try:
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
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
