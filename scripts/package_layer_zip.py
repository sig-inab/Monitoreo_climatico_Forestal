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
