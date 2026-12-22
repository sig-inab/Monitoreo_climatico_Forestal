#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Empaquetador de descargas GeoTIFF + README individual (SIG-INAB).
Lee el catálogo maestro data/metadata/layer_docs.json (Fuente Única de Verdad)
y genera un .zip por capa que contiene ÚNICAMENTE:
  1. {layer_key}_250m.tif
  2. README_{layer_key}.txt (ficha técnica completa, fórmula, umbrales, limitaciones y cita)
"""
import datetime
import json
import os
import zipfile


def load_layer_docs(repo_root: str) -> dict:
    docs_path = os.path.join(repo_root, "data", "metadata", "layer_docs.json")
    if os.path.exists(docs_path):
        with open(docs_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {"_meta": {}, "layers": {}}


def build_layer_readme_text(
    layer_key: str,
    docs_catalog: dict,
    updated_iso: str,
    horizon_tag: str = None,
) -> str:
    meta = docs_catalog.get("_meta", {})
    base_key = layer_key.split("_")[0] if "_" in layer_key else layer_key
    layers_map = docs_catalog.get("layers", {})
    aux_map = docs_catalog.get("auxiliary_layers", {})
    info = (
        layers_map.get(layer_key)
        or layers_map.get(base_key)
        or aux_map.get(layer_key)
        or aux_map.get(base_key)
        or {}
    )

    year_str = (updated_iso or datetime.datetime.now(datetime.timezone.utc).strftime("%Y"))[:4]
    nombre = info.get("nombre", layer_key)
    if horizon_tag:
        nombre = f"{nombre} (Pronóstico {horizon_tag})"
    unidad = info.get("unidad", "N/A")
    dashboard = info.get("dashboard", "Sistema de Monitoreo Climático Forestal — INAB")
    fuentes = info.get("fuentes", "SIG-INAB")
    sensor = info.get("sensor_reanalisis", "")
    res_nat = info.get("resolucion_nativa", "Variable según insumo primario")
    res_desp = info.get("resolucion_despliegue", meta.get("resolucion_salida", "250 m/pix"))
    temporalidad = info.get("temporalidad", "Actualización automatizada SIG-INAB")
    periodo = info.get("periodo_referencia", "Operativo continuo")
    descripcion = info.get("descripcion", "Capa climática georreferenciada generada por el SIG-INAB.")
    formula = info.get("formula", "")
    variables = info.get("variables_formula", "")
    metodologia = info.get("metodologia", "Procesamiento automatizado SIG-INAB.")
    umbrales = info.get("uso_forestal_umbrales", "")
    limitaciones = info.get("limitaciones", "")
    cita = info.get(
        "cita",
        f"Instituto Nacional de Bosques (INAB). ({year_str}). {nombre} (250 m/pix). Sistema de Monitoreo Climático Forestal de Guatemala.",
    ).replace("{anio}", year_str)

    lines = [
        "==============================================================================",
        f"  {meta.get('sistema', 'SISTEMA DE MONITOREO CLIMÁTICO FORESTAL — INAB')}",
        "==============================================================================",
        f"Capa:                  {nombre}",
        f"Identificador archivo: {layer_key}_250m.tif",
        f"Módulo / Visor:        {dashboard}",
        f"Dimensional / Unidad:  {unidad}",
        f"Resolución nativa:     {res_nat}",
        f"Resolución despliegue: {res_desp}",
        f"Temporalidad:          {temporalidad}",
        f"Período de referencia: {periodo}",
        f"Sistema de referencia: {meta.get('proyeccion_geotiff', 'WGS 84 (EPSG:4326)')}",
        f"Formato / Tipo dato:   GeoTIFF Float32 comprimido DEFLATE (NoData = -9999.0)",
        f"Fecha de corte (UTC):  {updated_iso}",
        f"Fuentes primarias:     {fuentes}",
    ]
    if sensor:
        lines.append(f"Sensor / Reanálisis:   {sensor}")

    lines.extend([
        "",
        "1. DESCRIPCIÓN",
        "--------------",
        descripcion,
    ])

    if formula:
        lines.extend([
            "",
            "2. FÓRMULA Y VARIABLES",
            "----------------------",
            f"Fórmula:   {formula}",
        ])
        if variables:
            lines.append(f"Variables: {variables}")

    lines.extend([
        "",
        "3. METODOLOGÍA DE PROCESAMIENTO Y CALIBRACIÓN",
        "---------------------------------------------",
        metodologia,
    ])

    if umbrales:
        lines.extend([
            "",
            "4. INTERPRETACIÓN Y UMBRALES DE USO FORESTAL",
            "--------------------------------------------",
            umbrales,
        ])

    if limitaciones:
        lines.extend([
            "",
            "5. LIMITACIONES TÉCNICAS",
            "------------------------",
            limitaciones,
        ])

    lines.extend([
        "",
        "6. CÓMO CITAR ESTA CAPA",
        "-----------------------",
        cita,
        "",
        "7. CONDICIONES DE USO Y ALCANCE",
        "-------------------------------",
        meta.get("licencia_uso", "Uso técnico, académico e institucional con atribución obligatoria al INAB."),
        "==============================================================================",
        "",
    ])
    return "\n".join(lines)


def package_layer_zip(
    tif_path: str,
    layer_key: str,
    out_zip_path: str,
    repo_root: str,
    updated_iso: str,
    horizon_tag: str = None,
) -> str:
    """Crea un ZIP con el GeoTIFF de la capa y su README individual exclusivo."""
    os.makedirs(os.path.dirname(out_zip_path), exist_ok=True)
    docs = load_layer_docs(repo_root)
    readme_txt = build_layer_readme_text(layer_key, docs, updated_iso, horizon_tag=horizon_tag)

    tif_arcname = f"{layer_key}_250m.tif"
    readme_arcname = f"README_{layer_key}.txt"

    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(tif_path, arcname=tif_arcname)
        zf.writestr(readme_arcname, readme_txt.encode("utf-8"))
    return out_zip_path


LAYER_METADATA_PDF_CSS = """
  @page { size: letter portrait; margin: 10mm 10mm 12mm 10mm; }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 10.2px;
    line-height: 1.42;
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
    margin: 0 0 9px 0;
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
    padding: 11px 14px;
    margin-bottom: 9px;
    break-inside: avoid;
  }
  .eyebrow {
    font-size: 8.4px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.055em;
    color: #3f6212;
    margin-bottom: 3px;
  }
  .hero h1 { margin: 0 0 4px 0; font-size: 16px; line-height: 1.22; color: #0f172a; }
  .hero p.sub { margin: 0; font-size: 9.9px; color: #334155; }
  .meta-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 8px;
    padding-top: 7px;
    border-top: 1px solid #cbd5e1;
  }
  .meta-chip {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 999px;
    padding: 2px 8px;
    font-size: 8.7px;
    color: #334155;
  }
  .meta-chip strong { color: #3f6212; }

  .sec-head {
    font-size: 9.8px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #3f6212;
    border-bottom: 1.5px solid #4d7c0f;
    padding-bottom: 2px;
    margin: 9px 0 6px 0;
    break-after: avoid;
  }

  .kv-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
    margin-bottom: 8px;
    break-inside: avoid;
  }
  .kv-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5.5px 8px;
  }
  .kv-box.full { grid-column: 1 / -1; }
  .kv-k {
    font-size: 8px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #475569;
    margin-bottom: 2px;
  }
  .kv-v { font-size: 9.3px; color: #0f172a; line-height: 1.35; }

  .formula-box {
    background: #f7fee7;
    border: 1px solid #a3e635;
    border-left: 4px solid #4d7c0f;
    border-radius: 7px;
    padding: 7px 10px;
    margin-bottom: 8px;
    break-inside: avoid;
  }
  .formula-lbl {
    font-size: 8.2px;
    font-weight: 800;
    text-transform: uppercase;
    color: #3f6212;
    letter-spacing: 0.04em;
    margin-bottom: 4px;
  }
  .formula-code {
    background: #ffffff;
    border: 1px solid #bef264;
    border-radius: 5px;
    padding: 5px 8px;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 9.8px;
    font-weight: 700;
    color: #0f172a;
    margin-bottom: 5px;
    word-break: break-word;
  }
  .formula-vars { font-size: 9.1px; color: #334155; line-height: 1.38; }
  .formula-vars strong { color: #0f172a; }

  .method-card {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 7px;
    padding: 8px 10px;
    margin-bottom: 8px;
    font-size: 9.4px;
    color: #1e293b;
    line-height: 1.42;
    break-inside: avoid;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-bottom: 8px;
    break-inside: avoid;
  }
  .note-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-top: 3px solid #4d7c0f;
    border-radius: 7px;
    padding: 7px 9px;
    font-size: 9.2px;
    color: #1e293b;
    line-height: 1.38;
  }
  .note-box.limit {
    background: #fff7ed;
    border-color: #fed7aa;
    border-top-color: #ea580c;
    color: #7c2d12;
  }
  .note-title {
    font-size: 8.6px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: #3f6212;
    margin-bottom: 3px;
  }
  .note-box.limit .note-title { color: #9a3412; }

  .cite-box {
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-left: 3.5px solid #0284c7;
    border-radius: 0 6px 6px 0;
    padding: 6.5px 9px;
    margin-bottom: 7px;
    font-size: 9px;
    color: #1e293b;
    line-height: 1.38;
    break-inside: avoid;
  }
  .cite-box strong { color: #0f172a; }

  .notice {
    background: #f7fee7;
    border: 1.5px solid #84cc16;
    border-radius: 7px;
    padding: 6.5px 9px;
    font-size: 8.8px;
    color: #1e293b;
    line-height: 1.36;
    break-inside: avoid;
  }
  .notice strong { color: #3f6212; }

  .sig-bar {
    margin-top: 7px;
    padding: 5px 9px;
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 8.5px;
    color: #334155;
    break-inside: avoid;
  }
"""


def build_layer_metadata_html(
    layer_key: str,
    docs_catalog: dict,
    updated_iso: str,
    horizon_tag: str = None,
) -> str:
    import html as _html

    meta = docs_catalog.get("_meta", {})
    base_key = layer_key.split("_")[0] if "_" in layer_key else layer_key
    layers_map = docs_catalog.get("layers", {})
    aux_map = docs_catalog.get("auxiliary_layers", {})
    info = (
        layers_map.get(layer_key)
        or layers_map.get(base_key)
        or aux_map.get(layer_key)
        or aux_map.get(base_key)
        or {}
    )

    year_str = (updated_iso or datetime.datetime.now(datetime.timezone.utc).strftime("%Y"))[:4]
    nombre = info.get("nombre", layer_key)
    if horizon_tag:
        nombre = f"{nombre} (Pronóstico {horizon_tag})"
    unidad = info.get("unidad", "N/A")
    dashboard = info.get("dashboard", "Sistema de Monitoreo Climático Forestal — INAB")
    fuentes = info.get("fuentes", "SIG-INAB")
    sensor = info.get("sensor_reanalisis", "—")
    res_nat = info.get("resolucion_nativa", "Variable según insumo primario")
    res_desp = info.get("resolucion_despliegue", meta.get("resolucion_salida", "250 m/pix"))
    temporalidad = info.get("temporalidad", "Actualización automatizada SIG-INAB")
    periodo = info.get("periodo_referencia", "Operativo continuo")
    descripcion = info.get("descripcion", "Capa climática georreferenciada generada por el SIG-INAB.")
    formula = info.get("formula", "")
    variables = info.get("variables_formula", "")
    metodologia = info.get("metodologia", "Procesamiento automatizado SIG-INAB.")
    umbrales = info.get("uso_forestal_umbrales", "Referencia técnica forestal SIG-INAB.")
    limitaciones = info.get("limitaciones", "Producto técnico-referencial para apoyo a la gestión forestal.")
    cita = info.get(
        "cita",
        f"Instituto Nacional de Bosques (INAB). ({year_str}). {nombre} (250 m/pix). Sistema de Monitoreo Climático Forestal de Guatemala.",
    ).replace("{anio}", year_str)
    licencia = meta.get(
        "licencia_uso",
        "Uso institucional, técnico y académico con atribución obligatoria al INAB y fuentes primarias.",
    )
    proy = meta.get("proyeccion_geotiff", "WGS 84 (EPSG:4326)")

    formula_html = ""
    if formula:
        vars_block = f'<div class="formula-vars"><strong>Variables:</strong> {_html.escape(variables)}</div>' if variables else ""
        formula_html = f"""
          <div class="formula-box">
            <div class="formula-lbl">Fórmula / Modelo Matemático</div>
            <div class="formula-code">{_html.escape(formula)}</div>
            {vars_block}
          </div>
        """

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <title>Ficha Técnica de Metadatos — {_html.escape(nombre)} · AstrOnium INAB</title>
  <style>{LAYER_METADATA_PDF_CSS}</style>
</head>
<body>
  <div class="astronium-cover-logo">
    <img class="logo-astronium" src="assets/logos/astronium.png" alt="AstrOnium · Monitoreo Climático Forestal" />
    <img class="logo-inab" src="assets/logos/inab_oficial.png" alt="Instituto Nacional de Bosques (INAB)" />
  </div>

  <div class="hero">
    <div class="eyebrow">Instituto Nacional de Bosques (INAB) · Coordinación de Sistemas de Información Geográfica · Ficha Técnica de Metadatos</div>
    <h1>{_html.escape(nombre)}</h1>
    <p class="sub">{_html.escape(descripcion)}</p>
    <div class="meta-strip">
      <span class="meta-chip"><strong>Archivo GeoTIFF:</strong> {_html.escape(layer_key)}_250m.tif</span>
      <span class="meta-chip"><strong>Módulo:</strong> {_html.escape(dashboard)}</span>
      <span class="meta-chip"><strong>Unidad:</strong> {_html.escape(unidad)}</span>
      <span class="meta-chip"><strong>Corte (UTC):</strong> {_html.escape(updated_iso)}</span>
    </div>
  </div>

  <div class="sec-head">1. Especificaciones Técnicas y Cartográficas</div>
  <div class="kv-grid">
    <div class="kv-box">
      <div class="kv-k">Resolución Nativa del Insumo</div>
      <div class="kv-v">{_html.escape(res_nat)}</div>
    </div>
    <div class="kv-box">
      <div class="kv-k">Despliegue Cartográfico</div>
      <div class="kv-v">{_html.escape(res_desp)}</div>
    </div>
    <div class="kv-box">
      <div class="kv-k">Sistema de Referencia Espacial</div>
      <div class="kv-v">{_html.escape(proy)}</div>
    </div>
    <div class="kv-box">
      <div class="kv-k">Formato y Codificación</div>
      <div class="kv-v">GeoTIFF Float32 comprimido DEFLATE (NoData = −9999.0)</div>
    </div>
    <div class="kv-box">
      <div class="kv-k">Temporalidad y Frecuencia</div>
      <div class="kv-v">{_html.escape(temporalidad)}</div>
    </div>
    <div class="kv-box">
      <div class="kv-k">Período de Referencia</div>
      <div class="kv-v">{_html.escape(periodo)}</div>
    </div>
    <div class="kv-box full">
      <div class="kv-k">Fuentes Primarias</div>
      <div class="kv-v">{_html.escape(fuentes)}</div>
    </div>
    <div class="kv-box full">
      <div class="kv-k">Sensor / Modelo / Reanálisis</div>
      <div class="kv-v">{_html.escape(sensor)}</div>
    </div>
  </div>

  {formula_html}

  <div class="sec-head">2. Metodología de Procesamiento y Calibración</div>
  <div class="method-card">{_html.escape(metodologia)}</div>

  <div class="grid-2">
    <div class="note-box">
      <div class="note-title">3. Interpretación y Umbrales de Uso Forestal</div>
      <div>{_html.escape(umbrales)}</div>
    </div>
    <div class="note-box limit">
      <div class="note-title">4. Limitaciones Técnicas Conocidas</div>
      <div>{_html.escape(limitaciones)}</div>
    </div>
  </div>

  <div class="cite-box">
    <strong>Cita sugerida:</strong> {_html.escape(cita)}
  </div>

  <div class="notice">
    <strong>Alcance Técnico y Aviso de Uso:</strong> {_html.escape(licencia)}
  </div>

  <div class="sig-bar">
    <div><strong style="color:#0f172a;">Elaborado por:</strong> Coordinación de Sistemas de Información Geográfica (SIG-INAB) · Plataforma AstrOnium</div>
    <div><strong style="color:#3f6212;">Instituto Nacional de Bosques (INAB) · Guatemala</strong></div>
  </div>
</body>
</html>"""


def export_layer_metadata_pdf(
    layer_key: str,
    out_pdf_path: str,
    repo_root: str,
    updated_iso: str = None,
    horizon_tag: str = None,
) -> str:
    """Genera la ficha técnica de metadatos en PDF (fondo blanco, logos AstrOnium + INAB)."""
    import functools
    import http.server
    import socketserver
    import threading
    from playwright.sync_api import sync_playwright

    docs = load_layer_docs(repo_root)
    if not updated_iso:
        updated_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    html_str = build_layer_metadata_html(layer_key, docs, updated_iso, horizon_tag=horizon_tag)

    os.makedirs(os.path.dirname(os.path.abspath(out_pdf_path)), exist_ok=True)
    tmp_name = f"_tmp_meta_{layer_key}_{os.getpid()}.html"
    tmp_html = os.path.join(repo_root, tmp_name)
    with open(tmp_html, "w", encoding="utf-8") as fh:
        fh.write(html_str)

    class _Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

    handler = functools.partial(_Quiet, directory=repo_root)
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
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
            page.wait_for_timeout(200)
            footer_tpl = (
                "<div style='width:100%;font-size:8px;color:#64748b;padding:0 10mm;"
                "display:flex;justify-content:space-between;font-family:Segoe UI,Arial,sans-serif;'>"
                f"<span>Ficha Técnica de Metadatos ({layer_key}_250m.tif) · Instituto Nacional de Bosques (INAB) · AstrOnium</span>"
                "<span>Página <span class='pageNumber'></span> de <span class='totalPages'></span></span>"
                "</div>"
            )
            page.pdf(
                path=out_pdf_path,
                format="Letter",
                print_background=True,
                margin={"top": "10mm", "bottom": "12mm", "left": "10mm", "right": "10mm"},
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=footer_tpl,
            )
            browser.close()
    finally:
        httpd.shutdown()
        if os.path.exists(tmp_html):
            os.remove(tmp_html)
    return out_pdf_path


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Genera una ficha técnica de metadatos PDF de ejemplo para una capa")
    parser.add_argument("--sample-pdf", default="temp", help="Clave de capa en data/metadata/layer_docs.json (ej. temp, precip, spei3)")
    parser.add_argument("--out-dir", default="", help="Directorio local de salida")
    parser.add_argument("--upload", action="store_true", help="Subir el PDF de ejemplo a PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF/")
    args = parser.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    susc_path = os.path.join(repo_root, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    period_id = "2026-12_Q2"
    if os.path.exists(susc_path):
        try:
            period_id = (json.load(open(susc_path, "r", encoding="utf-8")).get("meta") or {}).get("period_id") or period_id
        except Exception:
            pass

    out_dir = args.out_dir or os.path.join(repo_root, "tmp_meta_pdf")
    os.makedirs(out_dir, exist_ok=True)
    out_pdf = os.path.join(out_dir, f"Ejemplo_Ficha_Metadatos_{args.sample_pdf}_250m_INAB.pdf")
    export_layer_metadata_pdf(args.sample_pdf, out_pdf, repo_root)
    print(f"✓ PDF de metadatos generado: {os.path.basename(out_pdf)} ({os.path.getsize(out_pdf)/1024:.0f} KB)", flush=True)

    if args.upload:
        sys.path.insert(0, os.path.join(repo_root, "scripts"))
        from owncloud_client import upload_files_to_clima
        remote_dir = f"PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF"
        ok = upload_files_to_clima([{"local_path": out_pdf, "remote_dir": remote_dir}], max_total_seconds=90)
        print(f"✓ ownCloud [{remote_dir}] sincronizado: {ok}/1 ficha ejemplo.", flush=True)
        if ok < 1:
            sys.exit(1)
