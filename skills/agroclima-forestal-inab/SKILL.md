---
name: agroclima-forestal-inab
description: >
  Fórmulas agroclimáticas, índices biofísicos, modelos topoclimáticos, calibración física
  (gradientes adiabáticos, factor orográfico), validación estadística espacial (R², RMSE, MAE,
  PBIAS, NSE, Índice de Moran, semivariogramas) y umbrales de alerta temprana diseñados para el
  sector forestal de Guatemala (INAB). Incluye Balance Hídrico de Gaussen, Aridez de De Martonne,
  Estrés Hídrico Foliar (ASMU/ASML), Susceptibilidad a Heladas, Susceptibilidad Forestal a Deslizamientos,
  Calidad del Aire y Material Particulado (PM2.5 calibrado con DEM), Pronóstico Puntual Multitemporal
  (Mañana, Tarde, Noche), Conversión Cartográfica a GTM y directrices de arquitectura de alta
  concurrencia y protección de datos para PINPEP y PROBOSQUE.
---

# Fórmulas e Índices Agroclimáticos para el Sector Forestal (INAB)

Este skill compila las metodologías matemáticas, algoritmos de cálculo, calibraciones topoclimáticas y directrices de arquitectura aplicadas sobre los insumos climáticos para la toma de decisiones en plantaciones forestales, áreas de conservación y programas de incentivos del **Instituto Nacional de Bosques (INAB)**.

---

## 1. Fórmulas Matemáticas de Índices Agroclimáticos

### 1.1. Balance y Déficit Hídrico · Índice Ombrotérmico de Gaussen
Determina si la vegetación se encuentra bajo balance hídrico negativo o positivo:

$$\text{Índice Gaussen} = P - (2 \times T)$$

* $P$: Precipitación acumulada del periodo (mm).
* $T$: Temperatura media del aire (°C).

**Interpretación Biológica:**
* **$\text{Índice} < 0$ (Negativo):** **Déficit Hídrico.** La evapotranspiración potencial supera el aporte de las lluvias. Se suspenden labores de siembra en campo y se recomienda monitoreo estricto de humedad en viveros.
* **$\text{Índice} \ge 0$ (Positivo):** **Superávit / Equilibrio Hídrico.** Disponibilidad hídrica adecuada para desarrollo radicular.

---

### 1.2. Estrés Hídrico Foliar Forestal
Evalúa la tensión fisiológica y desecación en la masa vegetal a partir del promedio ponderado de la saturación del suelo superficial (`ASMU`) y profunda (`ASML`):

$$\text{Suelo}_{\text{prom}} = \frac{\text{ASMU} + \text{ASML}}{2}$$

$$\text{Estrés Foliar} = \min\left(8.0, \; \max\left(0.0, \; (36 - \text{Suelo}_{\text{prom}}) \times 0.45\right)\right)$$

| Rango de Estrés | Condición Fisiológica | Impacto en Plantaciones Forestales |
| :--- | :--- | :--- |
| **0.0 a 2.5** | **Saludable** | Turgencia foliar óptima, crecimiento vegetativo vigoroso. |
| **2.5 a 5.5** | **Estrés Moderado** | Reducción de transpiración, cierre estomático parcial, marchitez diurna transitoria. |
| **> 5.5 a 8.0** | **Estrés Severo** | Cierre estomático total, marchitez permanente, alta vulnerabilidad a plagas forestales (*Dendroctonus spp.*). |

---

### 1.3. Índice de Aridez de De Martonne
Clasifica el grado de aridez climática para la zonificación de especies forestales:

$$I_{\text{Martonne}} = \frac{12 \times P}{T + 10}$$

* **$I < 10$:** Árido (Corredor seco crítico; especies xerofíticas únicamente).
* **$10 \le I < 20$:** Semiárido.
* **$20 \le I < 30$:** Subhúmedo.
* **$I \ge 30$:** Húmedo / Muy húmedo (Apto para especies de alta demanda hídrica).

---

### 1.4. Susceptibilidad Forestal a Heladas
Evaluación térmica para pisos altitudinales del Altiplano Central y Occidental ($> 2,000$ m s.n.m.):

* **$T_{\min} < 0^\circ\text{C}$:** **Helada Severa.** Destrucción celular en yemas apicales y brotes tiernos.
* **$0^\circ\text{C} \le T_{\min} < 4^\circ\text{C}$:** **Helada Moderada / Alerta Alta.** Requiere cubiertas térmicas en viveros forestales y riego preventivo al atardecer.
* **$4^\circ\text{C} \le T_{\min} < 12^\circ\text{C}$:** **Acondicionamiento / Riesgo Bajo.**
* **$T_{\min} \ge 12^\circ\text{C}$:** **Sin Riesgo de Helada.**

---

### 1.5. Susceptibilidad Forestal a Deslizamientos en Cuencas
Modelo físico multicriterio que integra el terreno, la saturación hídrica y la cobertura boscosa:

$$\text{SuscDesliz} = \left(0.45 \times S_{\text{pend}} + 0.30 \times S_{\text{suelo}} + 0.25 \times S_{\text{lluvia}}\right) \times F_{\text{veg}}$$

* $S_{\text{pend}} = \min(1.0, \; \text{Pendiente} / 35^\circ)$ (Derivada del DEM SRTM 30m).
* $S_{\text{suelo}} = \min(1.0, \; \max(0.0, \; (\text{HumedadSuelo} - 0.20) / 0.28))$ (ERA5-Land capa 1).
* $S_{\text{lluvia}} = \min(1.0, \; \text{LluviaMensual} / 300\text{ mm})$ (CHIRPS acumulada 30 días).
* $F_{\text{veg}} = 1.2 - (0.4 \times \text{NDVI})$: Factor de amortiguamiento radical por cobertura forestal (Copernicus Sentinel-3 OLCI 300 m reesampleado a 250 m; MODIS descontinuado en producción).

| Índice Deslizamiento | Nivel de Riesgo | Acción en Proyectos Forestales |
| :--- | :--- | :--- |
| **0.05 a 0.25** | **Bajo** | Terrenos estables aptos para manejo convencional. |
| **0.25 a 0.50** | **Medio** | Obras básicas de conservación de suelos (terrazas, curvas a nivel). |
| **0.50 a 0.70** | **Alto** | Prioridad para proyectos de Protección de Bosques y Restauración. |
| **> 0.70 a 0.95** | **Muy Alto / Crítico** | Restricción total de aprovechamiento; monitoreo de agrietamientos y cárcavas. |

---

### 1.6. Calidad del Aire y Estimación de Material Particulado PM2.5 ($\mu\text{g/m}^3$)
Estimación de $PM_{2.5}$ en superficie a partir del índice de absorción de aerosoles UV de Copernicus Sentinel-5P TROPOMI (`COPERNICUS/S5P/OFFL/L3_AER_AI` y `NRTI`), remuestreado bilinealmente y calibrado topográficamente con el modelo de elevación:

$$\text{EscalaElev} = \exp\left(-\frac{\text{Elevación}}{3000} \times 0.5\right) \quad [\text{Rango: } 0.60 \text{ a } 1.25]$$

$$\text{PM}_{2.5} = \left(\max(0, \; \text{AAI} + 1.3) \times 20.0 + 5.0\right) \times \text{EscalaElev} \quad [\text{Rango: } 4.0 \text{ a } 75.0\text{ }\mu\text{g/m}^3]$$

* **Excelente ($< 12\text{ }\mu\text{g/m}^3$):** Aire puro en macizos boscosos y cumbres montañosas.
* **Buena ($12 - 35\text{ }\mu\text{g/m}^3$):** Condiciones forestales normales; quemas controladas permitidas bajo supervisión.
* **Moderada ($35 - 55\text{ }\mu\text{g/m}^3$):** Presencia de bruma o calima; precaución para cuadrillas de campo con afecciones respiratorias.
* **Insalubre ($> 55\text{ }\mu\text{g/m}^3$):** Alerta por incendios forestales activos o quemas agrícolas masivas; suspensión de faenas extenuantes.

---

## 2. Pronóstico Puntual Multitemporal y Cartografía Nacional

### 2.1. Desagregación en 3 Horarios de Trabajo Forestal
El pronóstico diario se desagrega en 3 turnos clave:
* **Mañana (08:00):** Planificación de salida a campo, establecimiento y trasplante en vivero.
* **Tarde (14:00):** Pico de radiación solar y evaporación; condiciones térmicas máximas.
* **Noche (20:00):** Enfriamiento radiativo y riesgo nocturno de heladas en zonas altas.

Ajuste térmico por altitud (Gradiente vertical adiabático):
$$\Delta T = -0.0065^\circ\text{C/m} \times (\text{Elevación}_{\text{DEM}} - \text{Elevación}_{\text{base}})$$

### 2.2. Proyección Cartográfica Oficial de Guatemala (GTM)
Transformación de coordenadas geográficas (WGS84) al sistema oficial nacional:
* **Proyección:** Transversa de Mercator (GTM).
* **Elipsoide:** WGS84 ($a = 6378137.0$ m, $f = 1 / 298.257223563$).
* **Meridiano Central ($\lambda_0$):** $-90.5^\circ$ ($-90^\circ 30' 00''\text{ W}$).
* **Latitud de Origen ($\phi_0$):** $0.0^\circ$ (Ecuador).
* **Falso Este:** $500,000.0$ metros.
* **Falso Norte:** $0.0$ metros.
* **Factor de Escala Central ($k_0$):** $0.9998$.

---

## 3. Matriz de Umbrales Críticos de Alerta Temprana

| Variable | Umbral de Alerta | Afectación Directa | Medida Operativa INAB |
| :--- | :--- | :--- | :--- |
| **Precipitación Intensa** | $\ge 50$ mm en 48 horas | Inundación de viveros, deslizamientos en laderas pronunciadas de cuencas altas. | Suspensión de labores en campo; inspección de caminos de acceso y gaviones. |
| **Humedad Relativa Mínima** | $\le 35\%$ | Desecación acelerada de acículas y sotobosque. | Alerta a comités locales de incendios y brigadas municipales. |
| **Saturación Atmosférica** | $\ge 95\%$ persistente (>48h) | Proliferación de patógenos fúngicos (moho gris, roya) en plántulas. | Aplicación de tratamientos preventivos en viveros forestales. |
| **Vientos Fuertes** | $\ge 25$ kt ($\approx 46$ km/h) | Fractura de copas, desrame y volcamiento de árboles en plantaciones adultas. | Restricción de ingreso a áreas boscosas densas; inspección de cortinas rompevientos. |
| **Saturación Suelo Superficial** | $\text{ASMU} < 20\%$ | Pérdida de plántulas de reciente establecimiento en PINPEP/PROBOSQUE. | Aplazar siembras a campo definitivo; aplicar riegos de auxilio si hay fuente hídrica. |

---

## 4. Arquitectura de Alta Concurrencia y Protección de Datos

### 4.1. Protección de Datos Sensibles (PINPEP y PROBOSQUE)
* **Lista Blanca Obligatoria de Campos (`fields`):**
  La capa oficial de incentivos (`Incentivos_Forestales_INAB_Vista/FeatureServer/0`) contiene 58 atributos, incluyendo información personal y confidencial protegida por ley: `dpi`, `propietario`, `montototal`, `jornales`, etc.
  Queda estrictamente establecido que el cliente web (dashboard) **solo debe solicitar los campos técnicos mínimos necesarios**:
  ```javascript
  fields: ['objectid', 'programa', 'expediente', 'modalidad', 'tipoproyec', 'estado_proyecto', 'especies_concat']
  ```
  Esto garantiza que el servidor de ArcGIS filtre en origen y **nunca transmita información personal o bancaria** a la red del cliente.
* **Obligaciones de Repoblación Forestal:**
  Aplicar idéntico filtrado técnico:
  ```javascript
  fields: ['objectid', 'codigo_expediente', 'estado', 'tipo_obligacion', 'area_obligacion']
  ```

### 4.2. Prevención de Saturación y Error 500 en ArcGIS Server (SIG-INAB)
* **Eliminación de `resultType=tile` y Forzado de Formato Esri JSON (`f=json`):**
  ArcGIS Server colapsa (HTTP 500) cuando la librería Esri-Leaflet intenta pedir teselas vectoriales con conversión dinámica a GeoJSON (`resultType=tile&f=geojson`) sobre capas masivas (>105,000 polígonos).
* **Parámetros Obligatorios en el Cliente:**
  ```javascript
  isModern: false,
  requestParams: { resultType: 'none', f: 'json' }
  ```
  Esto reduce el tiempo de respuesta del servidor de 3,200 ms a <80 ms y previene el error 500.
* **Persistencia de Ventana Emergente:**
  Configurar `autoClose: false` y `closeOnClick: false` en las opciones de popups para evitar que la adición simultánea del marcador del pronóstico puntual cierre la caja de atributos institucionales.

### 4.3. Prevención de Saturación en Google Earth Engine (Errores 429 y 503)
* **Materialización en Assets Fijos:**
  La ingesta diaria (`update_daily_gee.py`) debe materializar los rásteres procesados en **Assets fijos** de Earth Engine (`projects/monitoreoclimaticoforestal/assets/clima_inab_diario`) en lugar de expresiones analíticas al vuelo (`getMapId()`).
* **Optimización de Solicitudes Leaflet:**
  Para evitar ráfagas de teselas que activen el *Rate Limiting* de Google Cloud:
  1. `Semáforo de Concurrencia (GeeRequestQueue)`: Cola de peticiones en el cliente con un límite estricto de máximo 6 peticiones activas simultáneas (`maxConcurrent: 6`), eliminando las ráfagas que provocan el código 429.
  2. `updateWhenIdle: true` y `updateWhenZooming: false`: Solo solicitar teselas definitivas cuando el mapa está en reposo.
  3. `maxNativeZoom: 13`: Previene la multiplicación exponencial de micro-teselas a escalas de finca (zoom 14-18), escalando la imagen nativa suavemente.
  4. `Debounce (180 ms)`: Espera a que el usuario termine de seleccionar la variable climática antes de despachar la petición a la API y limpia la cola anterior (`GeeRequestQueue.clear()`).
  5. `Exponential Backoff (Subclase GeeTileLayer)`: Reintento automático silencioso (800 ms, 1,600 ms, 3,200 ms) en caso de respuesta 429 o 503 aislada.

---

## 5. Directriz Obligatoria: Cero Dependencias de Rutas Locales en Pipelines

> [!CRITICAL]
> **PROHIBICIÓN ESTRICTA DE RUTAS LOCALES:**
> Ningún script ni flujo automatizado (GitHub Actions, GEE, cron jobs) debe consultar archivos físicos o rutas locales de disco (`C:\...`, `D:\...`).
> - Las credenciales deben consumirse en memoria desde variables de entorno (`GEE_SERVICE_ACCOUNT_KEY`).
> - Geometrías fijas (como el Buffer 1 km) deben ir embebidas en el código o cargadas desde assets de GEE.
> - Si se requiere un insumo nuevo, debe subirse a Google Earth Engine Assets (`projects/monitoreoclimaticoforestal/assets/...`) o ArcGIS Online.

---

## 6. Métodos Físicos de Calibración Topoclimática (Downscaling)

Para corregir la resolución gruesa de los satélites y modelos globales (ERA5-Land a ~9 km y CHIRPS a ~5 km) y llevarlos a resolución de finca (30 m / 20 m), se aplican las siguientes leyes de la física atmosférica y geomorfometría:

### 6.1. Gradiente Vertical Adiabático de Temperatura ($\Gamma$)
$$T_{\text{calibrada}} = T_{\text{base}} + \left(\Delta\text{Elev} \times -0.0065^\circ\text{C/m}\right)$$
* $\Delta\text{Elev} = \text{DEM}_{30\text{m}} - \text{DEM}_{\text{base}}$: Diferencia entre la cota real del terreno y el modelo digital de elevación de la malla climática gruesa.
* Lapso térmico troposférico estándar OMM: $-6.5^\circ\text{C}$ por cada 1,000 metros de ascenso.

### 6.2. Gradiente Adiabático de Punto de Rocío
$$T_{\text{rocío}} = T_{\text{rocío\_base}} + \left(\Delta\text{Elev} \times -0.0045^\circ\text{C/m}\right)$$
* Modela la pérdida de presión de vapor de saturación con la altitud.

### 6.3. Calibración Orográfica de Precipitación (CHIRPS)
$$P_{\text{calibrada}} = P_{\text{CHIRPS}} \times F_{\text{oro}}$$
$$F_{\text{oro}} = \text{clamp}\left(1.0 + (0.00025 \times \Delta\text{Elev}) + (0.004 \times \text{Pendiente}), \; 0.72, \; 1.48\right)$$
* Modela el forzamiento orográfico por ascenso de masas de aire húmedo en barlovento y el efecto de sombra pluviométrica (desecación Föhn) en cuencas intermontanas y sotavento.

### 6.4. Calibración Barométrica Exponencial de Calidad del Aire (PM2.5)
$$\text{EscalaElev} = \exp\left(-\frac{\text{Elev}}{3000} \times 0.5\right) \quad [\text{Rango: } 0.60 \text{ a } 1.25]$$
$$\text{PM}_{2.5} = \left(\max(0, \; \text{AAI} + 1.3) \times 20.0 + 5.0\right) \times \text{EscalaElev} \quad [\mu\text{g/m}^3]$$
* Sentinel-5P TROPOMI mide el índice de absorción de aerosoles (AAI) integrado en toda la columna atmosférica. La función exponencial corrige la concentración en superficie: valles y planicies costeras retienen mayor densidad de material particulado que las cumbres montañosas.

---

## 7. Protocolo Científico de Validación y Precisión General del Modelo

Permite evaluar la exactitud cuantitativa de las capas continuas (Lluvia, Temperatura, Humedad, Viento) contrastando los valores modelados contra datos observados en tierra (red de estaciones de ANACAFE e INSIVUMEH).

### 7.1. Métricas de Error y Rendimiento Estadístico

$$\begin{aligned}
R^2 &= 1 - \frac{\sum (y_i - \hat{y}_i)^2}{\sum (y_i - \bar{y})^2} & \quad &\text{[Coeficiente de Determinación; rango } 0 \text{ a } 1\text{]} \\
\text{RMSE} &= \sqrt{\frac{1}{n} \sum_{i=1}^n (y_i - \hat{y}_i)^2} & \quad &\text{[Error Cuadrático Medio en unidades de la variable]} \\
\text{MAE} &= \frac{1}{n} \sum_{i=1}^n |y_i - \hat{y}_i| & \quad &\text{[Error Medio Absoluto]} \\
\text{PBIAS} &= \frac{\sum (y_i - \hat{y}_i)}{\sum y_i} \times 100\% & \quad &\text{[Sesgo Porcentual; } < \pm 10\% \text{ es Muy Bueno]} \\
\text{NSE} &= 1 - \frac{\sum (y_i - \hat{y}_i)^2}{\sum (y_i - \bar{y})^2} & \quad &\text{[Eficiencia Nash-Sutcliffe; } > 0.65 \text{ es Satisfactorio]}
\end{aligned}$$

* $y_i$: Valor medido en la estación meteorológica en tierra.
* $\hat{y}_i$: Valor del píxel estimado por el modelo en las coordenadas $(X, Y)$ de la estación.
* $\bar{y}$: Media observada de las estaciones.

### 7.2. Estadística Espacial y Estructura de Residuales

1. **Índice de Autocorrelación Espacial de Moran ($I$ de Moran sobre los Residuales $e_i = y_i - \hat{y}_i$):**
   $$I = \frac{n}{\sum_{i} \sum_{j} w_{ij}} \frac{\sum_{i} \sum_{j} w_{ij} (e_i - \bar{e})(e_j - \bar{e})}{\sum_{i} (e_i - \bar{e})^2}$$
   * **Interpretación:** Si $I \approx 0$ (p-valor $> 0.05$), los errores del modelo están espacialmente dispersos al azar, confirmando que la calibración topoclimática eliminó los sesgos regionales o de cuenca.
2. **Semivariogramas Empíricos:**
   $$\gamma(h) = \frac{1}{2 N(h)} \sum_{i=1}^{N(h)} (Z(x_i) - Z(x_i + h))^2$$
   * Permite evaluar la meseta (*sill*), pepita (*nugget*) y rango (*range*) de autocorrelación espacial de la precipitación y temperatura en el relieve guatemalteco.

---

## 8. Script Oficial de Validación Automatizada (`validate_layers_accuracy.py`)

Este script ejecuta la validación científica en un solo comando (100% Python estándar, sin requerir `numpy` u otras librerías externas): extrae las coordenadas de las estaciones en tierra (ANACAFE / INSIVUMEH), muestrea los valores de los rásteres, calcula las 5 métricas de rendimiento hidrometeorológico y la estadística espacial, generando el reporte técnico institucional:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VALIDACIÓN CIENTÍFICA Y ESTADÍSTICA ESPACIAL DE CAPAS CLIMÁTICAS (SIG-INAB)
Calcula: R², RMSE, MAE, PBIAS, NSE, Índice de Moran y Semivariograma.
Implementado en Python puro (librería estándar, sin dependencias externas).
"""

import math
import sys

def calculate_statistical_metrics(observed, modeled):
    """Calcula las 5 métricas oficiales de rendimiento hidrometeorológico."""
    valid_pairs = [(float(o), float(m)) for o, m in zip(observed, modeled) 
                   if not (math.isnan(o) or math.isnan(m))]
    n = len(valid_pairs)
    if n < 3:
        return None
    
    obs = [p[0] for p in valid_pairs]
    mod = [p[1] for p in valid_pairs]
    residuals = [o - m for o, m in zip(obs, mod)]
    
    mean_obs = sum(obs) / n
    mean_mod = sum(mod) / n
    
    # R² (Pearson r al cuadrado)
    num_r = sum((o - mean_obs) * (m - mean_mod) for o, m in zip(obs, mod))
    den_r = math.sqrt(sum((o - mean_obs) ** 2 for o in obs) * sum((m - mean_mod) ** 2 for m in mod))
    r = (num_r / den_r) if den_r != 0 else 0.0
    r2 = r ** 2
    
    # RMSE y MAE
    rmse = math.sqrt(sum(r ** 2 for r in residuals) / n)
    mae = sum(abs(r) for r in residuals) / n
    
    # PBIAS (%)
    sum_obs = sum(obs)
    pbias = (sum(residuals) / sum_obs) * 100.0 if sum_obs != 0 else 0.0
    
    # Nash-Sutcliffe Efficiency (NSE)
    ss_res = sum(r ** 2 for r in residuals)
    ss_tot = sum((o - mean_obs) ** 2 for o in obs)
    nse = 1.0 - (ss_res / ss_tot) if ss_tot != 0 else 0.0
    
    return {
        'n': n,
        'r2': round(r2, 4),
        'rmse': round(rmse, 3),
        'mae': round(mae, 3),
        'pbias': round(pbias, 2),
        'nse': round(nse, 4),
        'residuals': residuals
    }

def morans_i(coords, residuals):
    """Calcula el Índice de Moran sobre los residuales del modelo."""
    n = len(residuals)
    if n < 5:
        return 0.0
    
    mean_e = sum(residuals) / n
    z = [e - mean_e for e in residuals]
    
    num = 0.0
    s0 = 0.0
    for i in range(n):
        lat_i, lon_i = coords[i]
        for j in range(n):
            if i != j:
                lat_j, lon_j = coords[j]
                d = math.hypot(lat_i - lat_j, lon_i - lon_j)
                w_ij = 1.0 / max(d, 1e-4)
                num += w_ij * z[i] * z[j]
                s0 += w_ij
                
    num = n * num
    den = s0 * sum(zi ** 2 for zi in z)
    return round(num / den, 4) if den != 0 else 0.0

def empirical_semivariogram(coords, values, num_bins=6):
    """Calcula semivariograma empírico para diagnóstico de alcance espacial."""
    n = len(values)
    dists, sq_diffs = [], []
    for i in range(n):
        lat_i, lon_i = coords[i]
        for j in range(i + 1, n):
            lat_j, lon_j = coords[j]
            d = math.hypot(lat_i - lat_j, lon_i - lon_j)
            gamma_pt = 0.5 * ((values[i] - values[j]) ** 2)
            dists.append(d)
            sq_diffs.append(gamma_pt)
            
    if not dists:
        return []
    max_d = max(dists)
    bin_width = max_d / num_bins
    gamma_bins = []
    for k in range(num_bins):
        low, high = k * bin_width, (k + 1) * bin_width
        bin_pts = [sq_diffs[idx] for idx, d in enumerate(dists) if low <= d < high]
        bin_dists = [dists[idx] for idx, d in enumerate(dists) if low <= d < high]
        if bin_pts:
            gamma_bins.append({
                'dist_km': round((sum(bin_dists) / len(bin_dists)) * 111.0, 1),
                'semivariance': round(sum(bin_pts) / len(bin_pts), 3)
            })
    return gamma_bins
```

---

## 9. Arquitectura v2: Dos Dashboards, Trazabilidad 30 m y Seguridad de Secretos

### 9.1. Separación Operativa en Dos Dashboards y Servicios Independientes
Para consumo diferenciado en GitHub Pages y en **ArcGIS Enterprise (`sig.inab.gob.gt`)**, el sistema se divide en dos módulos independientes dentro del repositorio:

1. **Dashboard 1 — Monitoreo Diario (`index.html` / `daily_monitoring.yml`):**
   * **Fuentes primarias abiertas:** **ECMWF IFS Open Data (~9 km)** (Hoy y pronóstico +24 / +48 / +72 h, incluyendo vectores reales de viento `wind_gt.json`), **CHIRPS HTTP (~5 km)** (precipitación observada preliminar/final), **CDS ERA5-Land (~9 km)** (humedad edáfica en 4 capas), **Copernicus CAMS** ($PM_{2.5}$ físico en $\mu\text{g/m}^3$), **CopernicusLAC Panamá** (Sentinel-2 NDVI/FAPAR 10–20 m, Índice Combinado de Sequía CDI, peligro y cicatrices de incendio) y **Red ANACAFE** (tiempo real + serie histórica diaria acumulativa).
2. **Dashboard 2 — Climatología Forestal (`climatologia.html` / `monthly_climatology.yml`):**
   * **Fuentes y normativa:** **CHIRPS v2/v3 (1981–presente, ~5 km)** + **CDS ERA5-Land / TerraClimate** bajo directrices **OMM-N° 1203** (normal climatológica estándar `1991–2020`, normal de referencia `1961–1990`, regla de integridad `11/5` días faltantes y mínimo `80%` = 24 de 30 años) y **OMM-N° 1090** (guía SPI/mapas híbridos).
   * **Productos:** Evapotranspiración de referencia **$ET_0$ FAO-56 Penman-Monteith**, Balance Hídrico Climático mensual ($BHC = P - ET_0$ en mm), **SPI-3/12** (Pearson Tipo III por L-momentos con respaldo automático Gamma OMM-1090 y manejo de ceros `center_of_mass` de Stagge et al., 2015 vía `climate_indices` NOAA/NIDIS), **SPEI-3, SPEI-6, SPEI-12** (Log-Logística Generalizada GLO por L-momentos vía `climate_indices`, validada contra SPEIbase v2.11 y R `SPEI`, rango `[-3.09, 3.09]`) y **CDD** (días secos consecutivos $< 1\text{ mm}$), conservando Gaussen y De Martonne solo como referencia comparativa secundaria.

### 9.2. Pipeline Medallion (Crudo $\rightarrow$ Calibrado $\rightarrow$ Publicado) y Resampling a 30 m
* **Nivel 1 — Crudo (*Bronze*):** Todo insumo descargado se preserva sin alterar en su resolución nativa (~5–9 km NetCDF/GeoTIFF) para reanálisis y auditoría. En Climatología Forestal, los ajustes probabilísticos (Log-Logístico en SPEI, Gamma en SPI y normales OMM) se calculan **obligatoriamente sobre la malla nativa (~5 km)** antes de cualquier remuestreo visual.
* **Nivel 2 — Calibrado y Validado (*Silver*):** Aplicación del **DEM oficial (20–30 m)** para variables topoclimáticas + corrección de sesgo (*bias correction* / mapa híbrido OMM-1090) contra estaciones **ANACAFE / INSIVUMEH**, registrando métricas $R^2$, RMSE, MAE, PBIAS, NSE e $I$ de Moran.
* **Nivel 3 — Despliegue Cartográfico a 30 m (*Gold*):** Remuestreo/desagregación a **30 m** recortado al buffer oficial de 1 km del INAB, documentando explícitamente en metadatos y leyendas: *"Resolución nativa de fuente vs. Despliegue cartográfico: 30 m"*.

### 9.3. Fuente Única de Verdad (*Single Source of Truth*) en Consulta Puntual
* **Coincidencia exacta Banderita – Mapa – Leyenda:** El valor puntual mostrado en la banderita al hacer clic se extrae **directamente de la misma matriz/ráster calibrado** que renderiza la capa activa y su leyenda (cero discrepancias visuales o numéricas).
* **Pronóstico por turnos (0–72 h) vs. Extendido (7 días):** Los turnos operativos Mañana (08:00), Tarde (14:00) y Noche (20:00) hasta 72 h provienen de **ECMWF IFS Open Data**. **Open-Meteo** se mantiene exclusivamente en una pestaña separada de *"Pronóstico Extendido (7 días)"*, sin modificar jamás el valor puntual de la banderita.

### 9.4. Gobernanza de Almacenamiento en ownCloud (`Spaces > SIG > CLIMA`)
Todos los productos generados por los pipelines se organizan automáticamente vía WebDAV (`scripts/owncloud_client.py`) respetando separación estricta de lectura/escritura y privacidad:
* **`CLIMA/INSIVUMEH/` (SOLO LECTURA — prohibida toda escritura):** insumos oficiales WRF (`ecmwf_bmj_4km`, `regional/translated`, `gfsd1/translated`) y carpetas de saturación de suelo.
* **`CLIMA/GITHUB/` (productos operativos y estaciones):**
  * **`01_MONITOREO_DIARIO/`:** Rásteres crudos (*Bronze*) y calibrados a 250 m (*Silver/Gold*) del visor *Monitoreo Diario*.
  * **`02_CLIMATOLOGIA/`:** Series mensuales, $ET_0$ FAO-56 Penman-Monteith, Balance Hídrico ($P - ET_0$), SPI, SPEI-3/6/12, CDD y normales OMM 1991–2020.
  * **`03_ESCENARIOS/`:** Productos de escenarios climáticos, monitoreo ENSO y series históricas REDD+.
  * **`04_ANACAFE/`:** Respaldos mensuales cerrados (`anacafe_mensual_YYYY-MM.csv`) y `04_ANACAFE/01_HISTORICO/` (`anacafe_historico_diario.csv` + GeoJSON/GPKG).
  * **`05_ICC/` (ESTRICTAMENTE PRIVADO — CERO publicación en GitHub):**
    * `05_ICC/icc_mensual_YYYY-MM.csv`: respaldos mensuales cerrados de la red privada REDMET ICC (61 estaciones activas autorizadas).
    * `05_ICC/01_HISTORICO/`: `icc_historico_diario.csv` (crudo intacto), `icc_metadata.json` y `reporte_qc_estaciones.json`.
    * `05_ICC/02_INTEGRADO_ANACAFE_ICC/`: `estaciones_integradas_diario.csv` (etiquetado con banderas `qc_*`) y `estaciones_integradas_limpias.csv` (capa *Plata* lista para calibración conjunta en memoria temporal).
* **`CLIMA/PRODUCTOS_BOLETIN/YYYY-MM_Q1|Q2/` (entregables quincenales oficiales — días 1 y 16):**
  * `01_RASTERS_250M/` (GeoTIFFs LZW `EPSG:4326` + `GTM` + `README_BOLETIN.txt`)
  * `02_TABLAS_ESTADISTICAS/` (CSVs UTF-8 BOM por municipio, departamento, Región/Subregión INAB, Región REDD+, programas PINPEP/PROBOSQUE/PINFOR/Repoblación y ecosistemas + JSON maestro)
  * `03_GRAFICOS_PNG/` (5 gráficos 300 DPI)
  * `04_MAPAS_BOLETIN/` (7 mapas cartográficos automáticos 300 DPI en PNG y PDF)
  * `05_RESUMEN_CLIMATICO/` (`ficha_climatica_quincenal.md/.html` y `ficha_tecnica_validacion_wrf.md`).

### 9.5. Seguridad de Despliegue y Cero Exposición de Secretos (OWASP A02 / A05)
* **Prohibición absoluta de secretos y datos privados en código cliente o repositorio:** Ningún archivo `.html`, `.js`, `.py` ni `.yml` puede contener API keys, tokens WebDAV, credenciales REDMET ICC (`ICC_API_USER` / `ICC_API_PASSWORD`), llaves JSON de cuentas de servicio ni registros crudos de la red privada ICC.
* **Inyección segura en CI/CD:** Toda credencial se administra exclusivamente en **GitHub Secrets** pasados por bloque `env:`, con permisos mínimos (`permissions: contents: read` a nivel global; `harvest_icc_private.yml` opera 100% en solo lectura sobre GitHub) y acciones fijadas por hash SHA completo verificado.

---

## 10. Control de Calidad OMM-488 (*Buddy Check*), Calibración Conjunta ANACAFE+ICC y Susceptibilidad Quincenal WRF

### 10.1. Arquitectura Medallion de Estaciones y Control de Calidad OMM-488 (`scripts/qc_estaciones_omm.py`)
Antes de calibrar cualquier capa, los registros diarios de **ANACAFE (~128 estaciones)** y **REDMET ICC (61 estaciones privadas)** pasan por un flujo de limpieza en 2 niveles que elimina fallas instrumentales sin descartar eventos climáticos extremos reales:
1. **Nivel 1 — Fallas determinísticas de hardware (imposibles físicamente):**
   * Orden térmico inválido ($T_{\min} > T_{\max}$ o $T_{\text{med}}$ fuera de rango).
   * Amplitud diurna $< 0.4\text{ °C}$ (sensor congelado / lectura parcial) o $> 28\text{ °C}$.
   * Persistencia plana ("sensor pegado"): $|\Delta T| < 0.01\text{ °C}$ durante $\ge 3$ días seguidos.
   * Humedad relativa $\le 2\%$ o $> 100\%$ (sensor desconectado).
   * Desvío $> \pm 8.5\text{ °C}$ respecto al gradiente altitudinal de Guatemala ($T_{\text{esp}}(z) = 27.5 - 0.0058 \cdot z$, usando `DEM_Guatemala_20m` cuando falta `altitud_msnm`), neutralizando automáticamente estaciones costeras/hidrológicas con termómetros averiados.
2. **Nivel 2 — Consenso Espacial (*Buddy Check* OMM-488) para preservar extremos reales (`EXTREMO_VALIDADO`):**
   * **Lluvia $> 200\text{ mm/día}$ (huracanes/tormentas):** se conserva si $\ge 1$ estación vecina ($< 55\text{ km}$) reportó $\ge 45\text{ mm/día}$ en ventana $\pm 1$ día; solo se excluye (`EXCL_LLUVIA_AISLADA`) si es un pico aislado de balancín.
   * **Saltos térmicos $> 7.5\text{ °C/día}$ o anomalías $5.5\text{–}8.5\text{ °C}$:** se conservan con señal coherente en vecinas ($< 60\text{ km}$, ajustadas por altitud).
   * **Pluviómetro en `0.0 mm` ($\ge 30$ días):** solo se marca `EXCL_PLUVIO_TAPADO` si vecinas ($< 45\text{ km}$) acumularon $\ge 40\text{ mm}$ en las mismas fechas (jamás confunde sequías reales con sensor tapado).
   * La exclusión se aplica **por variable individual**, preservando las variables sanas de la misma estación.

### 10.2. Calibración Conjunta WRF + ANACAFE + ICC + CHIRPS v3.0 y Benchmarks LOOCV
* **Temperatura (`Tmax`, `Tmed`, `Tmin`):** WRF 4 km $\rightarrow$ `DEM_Guatemala_20m` ($-0.0065\text{ °C/m}$) $\rightarrow$ calibración diaria residual con decaimiento gaussiano ($\sigma = 0.35^\circ \approx 38\text{ km}$) usando `estaciones_integradas_limpias.csv` (~189 estaciones). Benchmark verificado (`2026-12_Q1`, $n \approx 2{,}293$): $T_{\text{med}}$ $R^2 = 0.890$ (RMSE $1.45\text{ °C}$, PBIAS $-0.22\%$); $T_{\max}$ $R^2 = 0.869$ (RMSE $1.93\text{ °C}$, PBIAS $-0.19\%$); $T_{\min}$ $R^2 = 0.775$ (RMSE $1.85\text{ °C}$, PBIAS $-0.40\%$).
* **Precipitación:** calibración diaria con estaciones limpias donde existe cobertura (`PBIAS` de $-55.0\%$ en WRF crudo a **$-1.19\%$**, categoría *Muy Bueno* según Moriasi et al., 2007: $|\text{PBIAS}| < 10\%$) + **fusión multiplicativa CHIRPS v3.0** (`0.55–1.85`, OMM-1090 / Funk et al., 2015) ponderada por $(1 - w_{\text{estaciones}})$ en regiones sin red (Petén, Izabal, norte).

### 10.3. Las 5 Amenazas Oficiales Quincenales + Perfil de Humedad de Suelo (`update_insivumeh_susceptibilidad.py`)
Todas calculadas sobre la malla maestra 250 m (`1840 × 1840`, con **NDVI Copernicus Sentinel-3 OLCI reesampleado a 250 m**) en doble horizonte (**Diagnóstico últimos 15 días** y **Perspectiva próximos 15 días**):
1. **Incendios Forestales (CONAFOR México SPPIF adaptado):** $\text{ISC} = 100 \cdot (0.68 \cdot \text{CombMuerto}(T_{\max}, 100-\text{HR}, \text{CDD}, P_{15\text{d}}) + 0.32 \cdot \text{CombVivo}(\text{NDVI}_{250\text{m}}))$; $\text{Peligro} = 0.42\cdot\text{ISC} + 0.33\cdot p_{\text{inc\_exp}}(\text{INSIVUMEH}) + 0.15\cdot V_{\max} + 0.10\cdot F_{\text{eco}}$.
2. **Sequía Forestal (`CDI-WRF`):** déficit $P_{15\text{d}}$ + humedad profunda WRF (`soilw40_100cm`, `soilw100_200cm`) + $T_{\max}$ y $\text{ET}_0$ **FAO-56 Penman-Monteith** (`climate_indices.pet_penman_monteith` con $T_{\max}$, $T_{\min}$, HR, viento 10 m y DEM 20 m) + $\text{NDVI}_{250\text{m}}$ + memoria multimes **SPEI-3**.
3. **Deslizamientos Forestales:** pendiente DEM 20 m + lluvia detonante (`pp72h`, `pp15d`) + saturación del perfil 40–200 cm (`soilw3d` o `ASMU/ASML`) + protección vegetal (`1 - NDVI`).
4. **Heladas Forestales:** mínimo absoluto quincenal de $T_{\min}$ calibrada + sensación fría `s_frio`.
5. **Índice Integrado Multi-Amenaza (`IAF`):** $0.55\cdot\max + 0.45\cdot\text{promedio}(\text{top }2)$ + capa de amenaza dominante.
6. **Perfil de Humedad del Suelo (Boletín Plantaciones):** 4 clases (*Déficit profundo*, *Solo superficie húmeda*, *Reserva radicular adecuada*, *Suelo saturado*) contrastando `soilw40_100cm` frente a `pp72h`.


