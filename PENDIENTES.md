# Lista de Pendientes — AstrOnium · Sistema de Monitoreo Climático Forestal (SIG-INAB)

Actualizado: 2026-12-22

---

## 0. Mejoras de Experiencia de Usuario y Validación en Campo (Pendientes Activos)
- [ ] **Encuesta rápida de validación en campo en el visor de Monitoreo Diario (`index.html`):**
  - **Objetivo:** recoger retroalimentación georreferenciada del usuario justo después de consultar un punto en el mapa (sin interrumpir la navegación ni solicitar datos personales / cero PII), guardando automáticamente coordenadas (`lat`, `lon`), fecha/hora GT, capa consultada, horizonte y valor del modelo para contrastar la coincidencia con la realidad observada en campo.
  - **Opciones seleccionadas por evaluar:**
    - **Opción A (Integrada en `index.html` → FeatureLayer "Solo agregar" en Portal SIG-INAB):** tarjeta discreta en la esquina del visor tras la primera consulta (10 s después o al cerrar el popup, máximo 1 vez por sesión) con 3 botones rápidos (`Sí coincide` / `Parcial` / `No coincide`) + observación breve opcional, enviando directamente vía `POST .../FeatureServer/0/addFeatures` a una capa alojada en `sig.inab.gob.gt/portal` con permiso *Solo agregar entidades*.
    - **Opción B (Híbrida con ArcGIS Survey123 prellenado por URL):** botón/aviso dentro de `index.html` que abre una encuesta de Survey123 en Portal SIG-INAB con coordenadas, capa, valor del modelo y corrida ya prellenados (`?center=lat,lon&field:...`), permitiendo además adjuntar fotografía opcional desde campo y aprovechar el tablero nativo de Survey123.

---

## 1. Nuevos Índices por Evaluar e Integrar (Prioridad Técnica Forestal)

### A. Índices Satelitales Ópticos (vía Copernicus CDSE — sin depender de GEE)
- [ ] **`NDMI` (*Normalized Difference Moisture Index*)** — `(NIR − SWIR1) / (NIR + SWIR1)`
  - **Prioridad:** Alta (★★★★★).
  - **Valor INAB:** Mide humedad real del dosel y estrés hídrico foliar; detecta sequedad de combustible pre-incendio y predisposición a gorgojo del pino (*Dendroctonus spp.*) semanas antes de que caiga el NDVI.
  - **Fuente sugerida:** Sentinel-2 L2A / Sentinel-3 SYNERGY 300 m vía Copernicus CDSE.
- [ ] **`EVI` (*Enhanced Vegetation Index*)** — `2.5 × (NIR − Red) / (NIR + 6·Red − 7.5·Blue + 1)`
  - **Prioridad:** Alta (★★★★☆).
  - **Valor INAB:** Complemento del NDVI para bosques muy densos (Petén, Alta Verapaz, bosques nubosos) donde el NDVI se satura (> 0.80).
- [ ] **`NBR / dNBR`** (opcional para evaluación de severidad y cicatrices de incendio forestal) — `(NIR − SWIR2) / (NIR + SWIR2)` (preferible sobre NDTI en ámbito forestal).
- [ ] **`MNDWI`** (opcional, prioridad media) — `(Green − SWIR1) / (Green + SWIR1)` únicamente si se incorpora monitoreo de manglares, humedales y zonas anegadas.

### B. Índices Climáticos Nuevos (módulos adicionales de `monocongo/climate_indices`)
- [ ] **`EDDI` (*Evaporative Demand Drought Index*)** (`climate_indices.eddi`)
  - **Valor INAB:** Detección temprana de sequías súbitas (*flash droughts*) semanas antes que SPI/SPEI usando anomalías de demanda evaporativa (`ET0`), ideal para viveros y plantaciones recién establecidas en el Corredor Seco.
- [ ] **`KBDI` (*Keetch-Byram Drought Index*) y `CFFWIS` / `FWI` canadiense** (`climate_indices.fire`)
  - **Valor INAB:** Estándar internacional en peligro de incendios forestales (FAO / Copernicus EFFIS) para medir sequedad acumulada de mantillo y combustible profundo usando las variables ya disponibles de WRF/ECMWF; complementa el modelo SPPIF.
- [ ] **Eventos Compuestos Calor + Sequía** (`climate_indices.compound`)
  - **Valor INAB:** Identificación de simultaneidad de olas de calor y déficit hídrico, útil para bosques de coníferas y alertas fitosanitarias.

---

## 2. Seguridad, Gobernanza y Conformidad (Pendientes Previos)
- [ ] **Revisión general de seguridad post-incidente GitHub (10/12/2026):** auditar tokens, secretos en GitHub Actions, acciones fijadas por SHA completo y accesos WebDAV/ownCloud/ICC.
- [ ] **Certificado de conformidad Esri / Metadatos ISO en ArcGIS Enterprise (`sig.inab.gob.gt`):** verificar cumplimiento de campos de metadatos exigidos por Esri en capas alojadas y homologación con las fichas técnicas (`data/metadata/layer_docs.json`) y archivos `README_{capa}.txt`.
- [ ] **Estabilidad y rendimiento de los visores Leaflet en GitHub Pages / Experience Builder:** resolver congelamiento de etiquetas, carga lenta y renderizado de capas vectoriales institucionales (incentivos, obligaciones de repoblación y ecosistemas) y descargas desde iframe en Experience Builder.

---

## 3. Completado Recientemente (2026-12-15)
- [x] Migración de **SPEI-3 / SPEI-6 / SPEI-12** en `scripts/update_monthly_climatology.py` a `climate_indices.spei` (Log-Logística Generalizada GLO por L-momentos, validada contra SPEIbase v2.11 y R `SPEI`) + respaldo GLO exacto en NumPy.
- [x] Migración de **SPI-3 / SPI-12** en `scripts/update_monthly_climatology.py` a `climate_indices.spi` (Pearson Tipo III por L-momentos con respaldo automático Gamma OMM-1090 y manejo de ceros `center_of_mass` de Stagge et al., 2015).
- [x] Actualización de **ET₀** en `scripts/update_insivumeh_susceptibilidad.py` de Hargreaves-Samani a **FAO-56 Penman-Monteith** (`climate_indices.pet_penman_monteith` + respaldo NumPy FAO-56 exacto usando `Tmax`, `Tmin`, `RH`, `veldmax` 10 m y `DEM_Guatemala_20m`).
- [x] Actualización de workflows (`.github/workflows/monthly_climatology.yml`, `.github/workflows/biweekly_susceptibilidad.yml`), catálogo `data/metadata/layer_docs.json` y skill `agroclima-forestal-inab`.
