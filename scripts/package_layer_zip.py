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
    """Crea un ZIP con el GeoTIFF de la capa y su Ficha Técnica de Metadatos ISO 19115 en PDF."""
    os.makedirs(os.path.dirname(out_zip_path), exist_ok=True)
    base_key = layer_key.split("_")[0] if "_" in layer_key else layer_key
    fichas_dir = os.path.join(repo_root, "data", "metadata", "fichas_pdf")
    pdf_candidates = [
        os.path.join(fichas_dir, f"Ficha_Metadatos_{layer_key}_INAB.pdf"),
        os.path.join(fichas_dir, f"Ficha_Metadatos_{base_key}_INAB.pdf"),
    ]
    pdf_src = next((p for p in pdf_candidates if os.path.exists(p) and os.path.getsize(p) > 1024), None)

    tif_arcname = f"{layer_key}_250m.tif"

    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(tif_path, arcname=tif_arcname)
        if pdf_src:
            zf.write(pdf_src, arcname=f"Ficha_Metadatos_{layer_key}_INAB.pdf")
        else:
            docs = load_layer_docs(repo_root)
            readme_txt = build_layer_readme_text(layer_key, docs, updated_iso, horizon_tag=horizon_tag)
            zf.writestr(f"README_{layer_key}.txt", readme_txt.encode("utf-8"))
    return out_zip_path


LAYER_METADATA_PDF_CSS = """
  @page { size: letter portrait; margin: 34mm 0mm 21mm 0mm; }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 9.2px;
    line-height: 1.34;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  .page-body {
    padding: 0mm 11mm 0mm 11mm;
  }
  .hero {
    background: #f8fafc;
    border: 1.2px solid #cbd5e1;
    border-left: 5px solid #06aa15;
    border-radius: 7px;
    padding: 7px 11px;
    margin-bottom: 6px;
    break-inside: avoid;
  }
  .eyebrow {
    font-size: 7.7px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #047857;
    margin-bottom: 1.5px;
  }
  .hero h1 { margin: 0 0 2px 0; font-size: 14.5px; line-height: 1.18; color: #0f172a; }
  .hero p.sub { margin: 0; font-size: 9px; color: #334155; }
  .meta-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-top: 5px;
    padding-top: 4.5px;
    border-top: 1px solid #cbd5e1;
  }
  .meta-chip {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 999px;
    padding: 1px 7px;
    font-size: 8px;
    color: #334155;
  }
  .meta-chip strong { color: #047857; }

  .sec-head {
    font-size: 8.8px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #1e3a5f;
    border-bottom: 1.5px solid #06aa15;
    padding-bottom: 1.5px;
    margin: 6px 0 4.5px 0;
    break-after: avoid;
  }

  .kv-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 4px;
    margin-bottom: 5.5px;
    break-inside: avoid;
  }
  .kv-grid.cols-3 {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .kv-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 3.5px 6.5px;
  }
  .kv-box.full { grid-column: 1 / -1; }
  .kv-k {
    font-size: 7.2px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.035em;
    color: #475569;
    margin-bottom: 1px;
  }
  .kv-v { font-size: 8.4px; color: #0f172a; line-height: 1.28; }

  .formula-box {
    background: #f7fee7;
    border: 1px solid #a3e635;
    border-left: 4px solid #4d7c0f;
    border-radius: 6px;
    padding: 5px 8px;
    margin-bottom: 5.5px;
    break-inside: avoid;
  }
  .formula-lbl {
    font-size: 7.4px;
    font-weight: 800;
    text-transform: uppercase;
    color: #3f6212;
    letter-spacing: 0.04em;
    margin-bottom: 2.5px;
  }
  .formula-code {
    background: #ffffff;
    border: 1px solid #bef264;
    border-radius: 4px;
    padding: 3.5px 6.5px;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 8.9px;
    font-weight: 700;
    color: #0f172a;
    margin-bottom: 3px;
    word-break: break-word;
  }
  .formula-vars { font-size: 8.3px; color: #334155; line-height: 1.3; }
  .formula-vars strong { color: #0f172a; }

  .method-card {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5.5px 8px;
    margin-bottom: 5.5px;
    font-size: 8.5px;
    color: #1e293b;
    line-height: 1.34;
    break-inside: avoid;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px;
    margin-bottom: 5.5px;
    break-inside: avoid;
  }
  .note-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-top: 2.5px solid #06aa15;
    border-radius: 6px;
    padding: 5px 7.5px;
    font-size: 8.3px;
    color: #1e293b;
    line-height: 1.32;
  }
  .note-box.limit {
    background: #fff7ed;
    border-color: #fed7aa;
    border-top-color: #ea580c;
    color: #7c2d12;
  }
  .note-title {
    font-size: 7.7px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: #047857;
    margin-bottom: 2px;
  }
  .note-box.limit .note-title { color: #9a3412; }

  .cite-box {
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-left: 3.5px solid #0182c4;
    border-radius: 0 5px 5px 0;
    padding: 4.5px 7.5px;
    margin-bottom: 5px;
    font-size: 8.2px;
    color: #1e293b;
    line-height: 1.3;
    break-inside: avoid;
  }
  .cite-box strong { color: #0f172a; }

  .notice {
    background: #f7fee7;
    border: 1.2px solid #84cc16;
    border-radius: 5px;
    padding: 4.5px 7.5px;
    font-size: 8.1px;
    color: #1e293b;
    line-height: 1.3;
    break-inside: avoid;
  }
  .notice strong { color: #3f6212; }

  .sig-bar {
    margin-top: 5px;
    padding: 4px 7.5px;
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 7.9px;
    color: #334155;
    break-inside: avoid;
  }
"""


def _img_to_data_uri(path: str, mime: str) -> str:
    import base64
    with open(path, "rb") as fh:
        return f"data:{mime};base64,{base64.b64encode(fh.read()).decode('ascii')}"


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
    proy = info.get("sistema_referencia", meta.get("proyeccion_geotiff", "WGS 84 (EPSG:4326)"))

    # Campos formales ISO 19115-1:2014 / ISO 19115-2:2019
    idioma_recurso = info.get("idioma_recurso", meta.get("idioma_recurso", "Español (es / spa) · Codificación UTF-8"))
    escala_umm = info.get(
        "escala_umm",
        "Escala de referencia 1:500,000 (análisis nacional/regional) · UMM: 6.25 ha (1 píxel = 250 m × 250 m)",
    )
    metodo_ref = info.get(
        "metodo_referencia_espacial",
        "Ráster / Malla regular (Grid — MD_GridSpatialRepresentation, 1840 × 1840 celdas)",
    )
    tipo_geom = info.get("tipo_geometria", "Celdas regulares (píxel cuadrado continuo de 250 m × 250 m)")
    entidad_atrib = info.get(
        "entidad_atributos",
        f"Banda 1 (Float32, DEFLATE): valor continuo de {nombre} en {unidad}; NoData = −9999.0.",
    )
    estandar_meta = info.get(
        "estandar_metadato",
        meta.get("estandar_metadato", "ISO 19115-1:2014 / ISO 19115-2:2019 (Perfil Institucional SIG-INAB)"),
    )

    archivo_label = (
        "Servicio WMTS (NASA GIBS)"
        if layer_key == "ensoGlobal"
        else ("CSV / JSON (Series REDD+)" if layer_key == "pulsoRedd" else f"{layer_key}_250m.tif")
    )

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
  <div class="page-body">
    <div class="hero">
      <div class="eyebrow">Instituto Nacional de Bosques (INAB) · Coordinación de Sistemas de Información Geográfica · Ficha Técnica de Metadatos (ISO 19115)</div>
      <h1>{_html.escape(nombre)}</h1>
      <p class="sub">{_html.escape(descripcion)}</p>
      <div class="meta-strip">
        <span class="meta-chip"><strong>Recurso:</strong> {_html.escape(archivo_label)}</span>
        <span class="meta-chip"><strong>Módulo:</strong> {_html.escape(dashboard)}</span>
        <span class="meta-chip"><strong>Unidad:</strong> {_html.escape(unidad)}</span>
        <span class="meta-chip"><strong>Versión metodológica:</strong> {_html.escape(year_str)} (actualización automatizada)</span>
      </div>
    </div>

    <div class="sec-head">1. Identificación, Referencia Espacial y Perfil ISO 19115</div>
    <div class="kv-grid cols-3">
      <div class="kv-box">
        <div class="kv-k">Idioma del Recurso</div>
        <div class="kv-v">{_html.escape(idioma_recurso)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Tipo de Geometría</div>
        <div class="kv-v">{_html.escape(tipo_geom)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Estándar del Metadato</div>
        <div class="kv-v">{_html.escape(estandar_meta)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Sistema de Referencia Espacial</div>
        <div class="kv-v">{_html.escape(proy)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Método de Referencia Espacial</div>
        <div class="kv-v">{_html.escape(metodo_ref)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Escala y Unidad Mínima de Mapeo</div>
        <div class="kv-v">{_html.escape(escala_umm)}</div>
      </div>
    </div>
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
        <div class="kv-k">Temporalidad y Frecuencia</div>
        <div class="kv-v">{_html.escape(temporalidad)}</div>
      </div>
      <div class="kv-box">
        <div class="kv-k">Período de Referencia</div>
        <div class="kv-v">{_html.escape(periodo)}</div>
      </div>
      <div class="kv-box full">
        <div class="kv-k">Entidad y Atributos (Estructura de Datos / Bandas)</div>
        <div class="kv-v">{_html.escape(entidad_atrib)}</div>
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

    <div class="sec-head">2. Linaje y Metodología de Procesamiento y Calibración</div>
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
      <div><strong style="color:#047857;">Instituto Nacional de Bosques (INAB) · Guatemala</strong></div>
    </div>
  </div>
</body>
</html>"""


def build_inab_pdf_templates(repo_root: str) -> tuple:
    """
    Construye el encabezado y pie de página institucional oficial INAB + AstrOnium
    de borde a borde para cualquier PDF generado con Playwright Chromium.
    Retorna (header_template, footer_template, margin_dict).
    """
    hdr_jpg = os.path.join(repo_root, "assets", "membrete", "encabezado_inab_astronium.jpg")
    ftr_png = os.path.join(repo_root, "assets", "membrete", "pie_inab.png")
    hdr_uri = _img_to_data_uri(hdr_jpg, "image/jpeg")
    ftr_uri = _img_to_data_uri(ftr_png, "image/png")

    header_tpl = (
        "<div style='width:100%;margin:-10mm 0 0 0;padding:0;-webkit-print-color-adjust:exact;print-color-adjust:exact;'>"
        f"<img src='{hdr_uri}' style='width:100%;height:auto;display:block;' />"
        "</div>"
    )
    footer_tpl = (
        "<div style='width:100%;margin:0 0 -8.5mm 0;padding:0;-webkit-print-color-adjust:exact;print-color-adjust:exact;'>"
        "<div style='width:100%;text-align:center;font-size:8.2px;color:#334155;"
        "font-family:Segoe UI,Arial,sans-serif;margin:0 0 1px 0;'>"
        "Página <span class='pageNumber'></span> de <span class='totalPages'></span>"
        "</div>"
        f"<img src='{ftr_uri}' style='width:100%;height:auto;display:block;' />"
        "</div>"
    )
    margins = {"top": "34mm", "bottom": "21mm", "left": "0mm", "right": "0mm"}
    return header_tpl, footer_tpl, margins


def export_layer_metadata_pdf(
    layer_key: str,
    out_pdf_path: str,
    repo_root: str,
    updated_iso: str = None,
    horizon_tag: str = None,
) -> str:
    """Genera una ficha técnica de metadatos PDF ISO 19115 con membrete oficial INAB + AstrOnium."""
    from playwright.sync_api import sync_playwright

    docs = load_layer_docs(repo_root)
    if not updated_iso:
        updated_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    html_str = build_layer_metadata_html(layer_key, docs, updated_iso, horizon_tag=horizon_tag)
    header_tpl, footer_tpl, margins = build_inab_pdf_templates(repo_root)

    os.makedirs(os.path.dirname(os.path.abspath(out_pdf_path)), exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 840, "height": 1120}, device_scale_factor=2)
        page = ctx.new_page()
        page.set_content(html_str, wait_until="load")
        page.wait_for_timeout(120)
        page.pdf(
            path=out_pdf_path,
            format="Letter",
            print_background=True,
            margin=margins,
            display_header_footer=True,
            header_template=header_tpl,
            footer_template=footer_tpl,
        )
        browser.close()
    return out_pdf_path


def export_all_layer_metadata_pdfs(
    repo_root: str,
    out_dir: str = None,
    updated_iso: str = None,
) -> list:
    """
    Genera en lote todas las fichas técnicas PDF ISO 19115 de data/metadata/layer_docs.json
    reutilizando una sola instancia de Chromium (~10–15 s en total para las 34 capas).
    """
    from playwright.sync_api import sync_playwright

    docs = load_layer_docs(repo_root)
    layers_map = docs.get("layers", {})
    if not updated_iso:
        updated_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out_dir = out_dir or os.path.join(repo_root, "data", "metadata", "fichas_pdf")
    os.makedirs(out_dir, exist_ok=True)

    header_tpl, footer_tpl, margins = build_inab_pdf_templates(repo_root)
    generated = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 840, "height": 1120}, device_scale_factor=2)
        page = ctx.new_page()
        for idx, layer_key in enumerate(layers_map.keys(), start=1):
            html_str = build_layer_metadata_html(layer_key, docs, updated_iso)
            out_pdf = os.path.join(out_dir, f"Ficha_Metadatos_{layer_key}_INAB.pdf")
            page.set_content(html_str, wait_until="load")
            page.pdf(
                path=out_pdf,
                format="Letter",
                print_background=True,
                margin=margins,
                display_header_footer=True,
                header_template=header_tpl,
                footer_template=footer_tpl,
            )
            generated.append(out_pdf)
            print(f"  [{idx:02d}/{len(layers_map)}] {os.path.basename(out_pdf)} ({os.path.getsize(out_pdf)/1024:.0f} KB)", flush=True)
        browser.close()
    return generated


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Genera fichas técnicas de metadatos PDF ISO 19115 para capas AstrOnium")
    parser.add_argument("--sample-pdf", default="", help="Genera una sola ficha de ejemplo (ej. temp, precip, spei3)")
    parser.add_argument("--all-pdfs", action="store_true", help="Genera las 34 fichas PDF ISO 19115 en data/metadata/fichas_pdf/")
    parser.add_argument("--out-dir", default="", help="Directorio local de salida")
    parser.add_argument("--upload", action="store_true", help="Subir ficha de ejemplo a PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF/")
    parser.add_argument("--upload-fichas", action="store_true", help="Subir todas las fichas generadas a ownCloud GITHUB/06_FICHAS_METADATOS/")
    args = parser.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    susc_path = os.path.join(repo_root, "data", "susceptibilidad", "susceptibilidad_quincenal.json")
    period_id = "2026-12_Q2"
    if os.path.exists(susc_path):
        try:
            period_id = (json.load(open(susc_path, "r", encoding="utf-8")).get("meta") or {}).get("period_id") or period_id
        except Exception:
            pass

    if args.all_pdfs:
        out_dir = args.out_dir or os.path.join(repo_root, "data", "metadata", "fichas_pdf")
        pdfs = export_all_layer_metadata_pdfs(repo_root, out_dir=out_dir)
        print(f"✓ {len(pdfs)} fichas técnicas PDF ISO 19115 generadas en {out_dir}.", flush=True)
        if args.upload_fichas and pdfs:
            sys.path.insert(0, os.path.join(repo_root, "scripts"))
            from owncloud_client import OC_FOLDERS, upload_files_to_owncloud
            remote_dir = OC_FOLDERS["fichas_metadatos"]
            items = [{"local_path": p, "remote_dir": remote_dir} for p in pdfs]
            ok = upload_files_to_owncloud(items, max_total_seconds=240)
            print(f"✓ ownCloud [GITHUB/{remote_dir}] sincronizado: {ok}/{len(items)} fichas PDF ISO 19115.", flush=True)
            if ok < len(items):
                sys.exit(1)
    else:
        layer_k = args.sample_pdf or "temp"
        out_dir = args.out_dir or os.path.join(repo_root, "tmp_meta_pdf")
        os.makedirs(out_dir, exist_ok=True)
        out_pdf = os.path.join(out_dir, f"Ejemplo_Ficha_Metadatos_{layer_k}_250m_INAB.pdf")
        export_layer_metadata_pdf(layer_k, out_pdf, repo_root)
        print(f"✓ PDF de metadatos generado: {os.path.basename(out_pdf)} ({os.path.getsize(out_pdf)/1024:.0f} KB)", flush=True)
        if args.upload:
            sys.path.insert(0, os.path.join(repo_root, "scripts"))
            from owncloud_client import upload_files_to_clima
            remote_dir = f"PRODUCTOS_BOLETIN/{period_id}/05_BOLETIN_PDF"
            ok = upload_files_to_clima([{"local_path": out_pdf, "remote_dir": remote_dir}], max_total_seconds=90)
            print(f"✓ ownCloud [{remote_dir}] sincronizado: {ok}/1 ficha ejemplo.", flush=True)
            if ok < 1:
                sys.exit(1)
