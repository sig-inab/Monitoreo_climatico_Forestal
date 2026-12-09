---
name: insivumeh-wrf-etl
description: >
  Ingesta, procesamiento y validación geoespacial de los insumos meteorológicos e hidrológicos
  del INSIVUMEH para Guatemala (ownCloud CLIMA/INSIVUMEH/WRF). Contiene la estructura verificada
  de carpetas (ecmwf_bmj_4km, regional/translated, gfsd1/translated, saturación de suelo ASMU/ASML),
  nomenclatura real de GeoTIFF (.tif), downscaling DEM 20 m a 250 m, calibración conjunta
  ANACAFE + ICC (QA/QC OMM-488 + Buddy Check), fusión multiplicativa CHIRPS v3.0 y publicación
  quincenal en CLIMA/PRODUCTOS_BOLETIN. Usar cuando se trabaje con datos de INSIVUMEH.
---

# Ingesta y Procesamiento de Productos INSIVUMEH (WRF y Boletines INAB)

Este skill define el protocolo oficial y verificado en producción para la ingesta, calibración, validación y publicación de los datos del **Instituto Nacional de Sismología, Vulcanología, Meteorología e Hidrología (INSIVUMEH)** para el Sistema de Monitoreo Climático Forestal (**AstrOnium**) del **INAB**.

---

## 1. Estructura Real Verificada en ownCloud (`Spaces > SIG > CLIMA > INSIVUMEH`)

> [!CRITICAL]
> **ACCESO ESTRICTAMENTE DE SOLO LECTURA:** El conector `scripts/owncloud_client.py` (vía `OWNCLOUD_CLIMA_CONFIG`) tiene un bloqueo explícito que impide escribir, modificar o eliminar cualquier archivo dentro de `CLIMA/INSIVUMEH/`. Todas las salidas se escriben únicamente en `CLIMA/PRODUCTOS_BOLETIN/`.

### 1.1. Corridas Activas del Modelo Numérico WRF (4 km · `EPSG:4326` · `NoData = -9999.0`)
1. **Diagnóstico Quincenal (Últimos 15 días — corridas diarias 00Z):**
   * **Ruta:** `INSIVUMEH/WRF/ecmwf_bmj_4km/YYYYMMDD_00Z/geotiffs/` (`206 × 183` px, ~4 km)
   * **Variables clave verificadas:** `ppd1..3.tif` (mm), `pp72h.tif` (mm), `t_tmax1..3.tif` (°C), `t_tmed1..3.tif` (°C), `t_tmin1..3.tif` (°C), `rh1..3.tif` (%), `s_frio1..3.tif` (°C), `s_termica1..3.tif` (°C), **`soilw40_100cm_1..3.tif` / `_3d.tif`** (m³/m³), **`soilw100_200cm_1..3.tif` / `_3d.tif`** (m³/m³), **`p_incendios1..3.tif`**, **`p_incendios_exp1..3.tif`** y `veldmax1..3.tif` (km/h).
2. **Perspectiva Quincenal (Próximos 15 días — pronóstico oficial):**
   * **Ruta lluvia/incendios/viento/frío:** `INSIVUMEH/WRF/regional/translated/` (`ppd1..15.tif`, `p_incendios_exp1..15.tif`, `rh1..15.tif`, `s_frio1..15.tif`, `veldmax1..15.tif`).
   * **Ruta térmica:** `INSIVUMEH/WRF/gfsd1/translated/` (`tmax1..15.tif`, `tmin1..15.tif`, `ppd1..15.tif`). *(Nota: `gfsd1/translated/` no incluye `tmed1..15.tif`; se calcula como $T_{\text{med}} = 0.5\cdot(T_{\max} + T_{\min})$).*
3. **Carpetas legadas congeladas (NO UTILIZAR):**
   * `WRF/bmj/` y `WRF/kainfritsch/` dejaron de actualizarse desde noviembre de 2026; no deben consumirse en producción.

---

## 2. Saturación de Suelo (`ASMU` / `ASML` vs. `WRF soilw`)

* La carpeta `INSIVUMEH/Porcentaje_Saturacion_del_Suelo/` (`ASMU`, `ASML`) se verifica automáticamente en cada corrida quincenal.
* Mientras permanezca vacía, el pipeline utiliza directamente las capas oficiales de humedad volumétrica del suelo Noah LSM dentro de `ecmwf_bmj_4km`:
  * **`soilw40_100cm`** (zona radicular intermedia, $0.06\text{–}1.00\text{ m}^3/\text{m}^3$)
  * **`soilw100_200cm`** (reserva profunda)
* Si INSIVUMEH activa archivos `.tif` en `ASMU/ASML`, el pipeline los detecta automáticamente.
* **Perfil de Humedad del Suelo para Plantaciones:** contrasta `soilw40_100cm` frente a `pp72h` en 4 clases (*Déficit profundo*, *Solo superficie húmeda*, *Reserva radicular adecuada* y *Suelo saturado*).

---

## 3. Pipeline Quincenal de Calibración, Validación y Publicación (`scripts/update_insivumeh_susceptibilidad.py`)

Programado en `.github/workflows/biweekly_susceptibilidad.yml` (días **1 y 16** a las 05:00 h GT + `workflow_dispatch`):

1. **Downscaling Topoclimático (4 km → 250 m):** sobre la malla maestra `data/dem/dem_guatemala_20m_grid.npz` (`1840 × 1840`), aplicando gradiente adiabático $-0.0065\text{ °C/m}$ en temperatura y modulación orográfica conservativa (`0.78–1.32`) en precipitación.
2. **Calibración Diaria con Base Limpia OMM-488 (ANACAFE + ICC privado):**
   * Consume en memoria temporal (sin dejar copia local) `GITHUB/05_ICC/02_INTEGRADO_ANACAFE_ICC/estaciones_integradas_limpias.csv` (~189 estaciones depuradas por `scripts/qc_estaciones_omm.py` con *Buddy Check* espacial).
   * Calibra cada día $d$ contra el raster WRF de su fecha con decaimiento gaussiano ($\sigma = 0.35^\circ \approx 38\text{ km}$) y registra validación **LOOCV** ($R^2$, RMSE, MAE, PBIAS bajo umbrales Moriasi et al., 2007).
3. **Fusión Multiplicativa CHIRPS v3.0 (zonas sin cobertura de estaciones):**
   * Consulta `https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily/prelim/sat/{YYYY}/` (recorte ventana Guatemala vía `rasterio`) y aplica factor acotado `0.55–1.85` ponderado por $(1 - w_{\text{estaciones}})$ para corregir la subestimación convectiva de WRF en Petén, Izabal y norte del país.
4. **Cruce Patrimonial Seguro (CERO PII):**
   * Cruza las 5 amenazas (IAF, Incendios CONAFOR SPPIF, Sequía CDI-WRF, Deslizamientos y Heladas) con `gt_muni_eco_masks_250m.npz` (340 municipios, 22 deptos, regiones/subregiones INAB, 5 Regiones REDD+, ecosistemas estratégicos) y centroides sin PII de `Incentivos_Forestales_INAB_Vista` (`APROBADO`/`APROBADO PARCIAL`, `maxRecordCount` paginado dinámicamente) y `Obligaciones_de_Repoblación_Forestal` (`VIGENTE`/`COBRO`).
5. **Entregables Automáticos en `CLIMA/PRODUCTOS_BOLETIN/YYYY-MM_Q1|Q2/`:**
   * `01_RASTERS_250M/`: GeoTIFFs LZW en `EPSG:4326` y **`GTM` oficial IGN** + `README_BOLETIN.txt`.
   * `02_TABLAS_ESTADISTICAS/`: 6 CSVs UTF-8 BOM + JSON maestro listos para Excel y ArcGIS Portal.
   * `03_GRAFICOS_PNG/`: 5 gráficas a 300 DPI.
   * `04_MAPAS_BOLETIN/`: 7 mapas cartográficos automáticos a 300 DPI (PNG + PDF).
   * `05_RESUMEN_CLIMATICO/`: `ficha_climatica_quincenal.md/.html` (solo diagnóstico climático, sin prescripciones silviculturales) + `ficha_tecnica_validacion_wrf.md`.

---

## 4. Protocolo de Conmutación (Failover) sin Google Earth Engine

Si ownCloud `CLIMA/INSIVUMEH/WRF/` o UCSB CHC presentan indisponibilidad temporal:
1. El sistema **no** depende de Google Earth Engine ni de rutas locales de disco.
2. En Monitoreo Diario (`daily_monitoring.yml`), la operación continúa con fuentes abiertas directas: **ECMWF IFS Open Data**, **CHIRPS v3.0 HTTP**, **Copernicus ERA5-Land**, **Copernicus Sentinel-3 OLCI 300 m** (S3 CDSE) y **Copernicus CAMS PM2.5**.
3. En el Boletín Quincenal (`biweekly_susceptibilidad.yml`), si CHIRPS v3.0 no responde momentáneamente, el flujo degrada con elegancia conservando WRF + DEM 20 m + base limpia ANACAFE + ICC y registra `chirps_audit.habilitado = false` en el informe de trazabilidad.
