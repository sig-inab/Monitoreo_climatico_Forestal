---
name: insivumeh-wrf-etl
description: >
  Ingesta, procesamiento y validación geoespacial de los insumos meteorológicos e hidrológicos
  del INSIVUMEH para Guatemala. Contiene la estructura de carpetas (WRF regional/translated,
  saturación de suelo ASMU/ASML), nomenclatura de archivos GeoTIFF (.tif), estándares de
  proyección (WGS84 EPSG:4326), validación de calidad y protocolos de conmutación (failover)
  a fuentes satelitales globales (CHIRPS/ERA5). Usar cuando se trabaje con datos de INSIVUMEH.
---

# Ingesta y Procesamiento de Productos INSIVUMEH (WRF y FFGS)

Este skill define el protocolo oficial para la ingesta, validación y estructuración de los datos del **Instituto Nacional de Sismología, Vulcanología, Meteorología e Hidrología (INSIVUMEH)** para el Sistema de Monitoreo Climático Forestal del **INAB**.

---

## 1. Estructura de Directorios del Repositorio INSIVUMEH

### 1.1. Modelo Numérico WRF (Weather Research and Forecasting)
INSIVUMEH genera múltiples parametrizaciones del modelo WRF. Para aplicaciones SIG y Geoportales del INAB, **únicamente deben consumirse los archivos reproyectados**:

* **Ruta de Extracción Primaria:**
  `WRF / regional / translated /`
* **Ruta de Respaldo Convectivo (Montaña):**
  `WRF / kainfritsch / translated /`

> [!CRITICAL]
> **NO UTILIZAR** las carpetas raíz `bmj`, `kainfritsch` o `hourly` fuera de `translated`, ya que contienen matrices crudas NetCDF (`.nc`) en proyección cónica de simulación sin georreferenciación estándar para ArcGIS/Leaflet.

### 1.2. Nomenclatura Oficial de Rásteres WRF Diarios
| Archivo | Variable | Unidad | Temporalidad | Aplicación en INAB |
| :--- | :--- | :--- | :--- | :--- |
| `ppd1.tif` | Precipitación Acumulada Día 1 | mm | 24 horas | Lluvia inmediata / Alerta por inundación |
| `ppd2.tif` | Precipitación Acumulada Día 2 | mm | 48 horas | Monitoreo de frentes y saturación |
| `ppd3.tif` | Precipitación Acumulada Día 3 | mm | 72 horas | Planificación de actividades forestales |
| `t_tmax1.tif` | Temperatura Máxima Día 1 | °C | Diaria | Estrés térmico y evaporación |
| `t_tmin1.tif` | Temperatura Mínima Día 1 | °C | Diaria | Riesgo de heladas en altiplano |
| `t_tmed1.tif` | Temperatura Media Día 1 | °C | Diaria | Cálculo de Gaussen y evapotranspiración |
| `rh1.tif` | Humedad Relativa Día 1 | % | Diaria | Alerta de desecación de combustible |
| `veldmed1.tif` | Velocidad Media del Viento | km/h | Diaria | Riesgo estructural en plantaciones |
| `s_frio1.tif` | Sensación de Frío / Heladas | Índice / °C | Diaria | Vulnerabilidad en pisos > 2,000 m |
| `s_termica1.tif` | Sensación Térmica | °C | Diaria | Confort bioclimático |

---

## 2. Productos de Saturación de Suelo (Sistema Guía CAFFG / FFGS)

La carpeta **`Porcentaje Saturación del Suelo`** contiene dos estratos hídricos esenciales:

* **`ASMU` (*Available Soil Moisture - Upper*, 0 a 30 cm):**
  * **Uso Forestal:** Plántulas recién establecidas en campo bajo incentivos PINPEP y PROBOSQUE, y viveros forestales.
  * **Umbral Crítico Seco:** $< 25\%$ (Estrés severo de establecimiento).
  * **Umbral Crítico Húmedo:** $> 85\%$ (Riesgo de pudrición de raíz y escorrentía superficial).
* **`ASML` (*Available Soil Moisture - Lower*, 30 cm a 100+ cm):**
  * **Uso Forestal:** Bosques maduros, plantaciones consolidadas y recarga hídrica.
  * **Umbral Crítico Húmedo:** $> 85\%$ combinado con laderas pronunciadas indica **alto riesgo de deslizamientos y deslaves**.

---

## 3. Estándares Técnicos Requeridos para Geodatabases INAB

1. **Formato:** GeoTIFF de banda única con compresión LZW o DEFLATE.
2. **Sistema de Coordenadas:** WGS 1984 (`EPSG:4326`). Si se realiza análisis vectorial de áreas en ArcGIS Pro, proyectar a GTM (Guatemala Transversa de Mercator, `EPSG:32615` o proyección local INAB).
3. **NoData Value:** Debe estandarizarse a `-9999.0` o `None` antes de ejecutar estadísticas zonales.

---

## 4. Protocolo de Conmutación (Failover) a Fuentes Globales

Si el script de sincronización detecta que el FTP de INSIVUMEH no ha cargado los archivos antes de las **04:30 horas local**:
1. El sistema no interrumpe el servicio.
2. Conmuta automáticamente a las colecciones satelitales de **Google Earth Engine**:
   * Precipitación: `UCSB-CHG/CHIRPS/DAILY`
   * Temperatura y Suelo: `ECMWF/ERA5_LAND/HOURLY`
   * Viento y Pronóstico: `NOAA/GFS0P25`
3. Registra en el log de auditoría: `[FAILOVER_ACTIVO] Insumos generados vía GEE por ausencia temporal de FTP INSIVUMEH`.
