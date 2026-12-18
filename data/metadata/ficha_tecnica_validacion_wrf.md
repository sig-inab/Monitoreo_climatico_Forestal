# Ficha Técnica de Validación y Calibración — Modelo WRF INSIVUMEH + Red ANACAFE + Red Privada REDMET ICC + CHIRPS v3.0

**Plataforma:** AstrOnium — Sistema de Monitoreo Climático Forestal (SIG-INAB)  
**Ámbito:** Boletines Climáticos Forestales Quincenales y Visor de Susceptibilidad en ArcGIS Experience Builder (`250 m/píxel`, agregación por subregiones, regiones INAB, municipios, departamentos y regiones REDD+)  
**Línea base documentada:** Quincena `2026-12_Q1` (`2026-11-27` al `2026-12-11`, 15 días completos, corrida WRF `20261211_00Z`)

---

## 1. Justificación Científica de la Calibración Multi-Fuente

El modelo numérico regional **WRF de INSIVUMEH** (`ecmwf_bmj_4km`, `regional`, `gfsd1`) ofrece una resolución espacial (4 km) y física orográfica muy superior a los modelos globales (9–25 km) sobre el relieve complejo de Guatemala. Sin embargo, al ser un modelo numérico dinámico de pronóstico ejecutado en tiempo real (`00Z`), **no asimila observaciones pluviométricas ni térmicas locales en tierra** y presenta sesgos sistemáticos propios de la parametrización convectiva (*Betts-Miller-Janjić*).

Para conservar el insumo oficial de INSIVUMEH y garantizar exactitud cuantitativa en campo, el pipeline quincenal aplica un esquema auditable en tres capas:

1. **Desagregación topográfica a 250 m (`DEM_Guatemala_20m`):** corrige la temperatura mediante el gradiente adiabático ambiental ($-0.0065\text{ °C/m}$) respecto a la elevación media de la celda WRF de 4 km y aplica modulación orográfica conservativa en precipitación.
2. **Calibración diaria *in situ* con la Red ANACAFE (~128 estaciones automáticas):** cada día $d$ de la quincena se compara contra los registros medidos en tierra de esa misma fecha, interpolando el campo residual ($r_i = \text{Observado}_i - \text{WRF+DEM}_i$) con decaimiento gaussiano por distancia ($\sigma = 0.35^\circ \approx 38\text{ km}$).
3. **Fusión multiplicativa con CHIRPS v3.0 (OMM-1090 / Funk et al., 2015) en zonas sin cobertura ANACAFE:** en territorios alejados de la red cafetalera (Petén, Izabal, Franja Transversal del Norte), donde el peso de ANACAFE decae a cero, se aplica un factor acotado de corrección de sesgo precipitación WRF vs. **CHIRPS v3.0** (`0.55–1.85`) ponderado por $(1 - w_{\text{ANACAFE}})$. Además, CHIRPS v3.0 aporta la **Normal Climatológica Estándar 1991–2020** y la memoria de sequía multimes (**SPI-3 / SPEI-3**).

---

## 2. Validación Estadística LOOCV (*Leave-One-Out Cross-Validation*)

La validación se ejecuta contra la **verdad en tierra (*in situ*)** de la Red ANACAFE (~1,545 pares diarios estación–píxel en 15 días). Mediante **LOOCV**, cada estación se oculta temporalmente del ajuste, se predice su valor usando solo las estaciones restantes y se compara contra su registro real para medir el desempeño genuino en áreas forestales sin instrumentos.

### Resultados de Referencia — Quincena `2026-12_Q1` (15 días completos)

#### A. Calibración con Red ANACAFE (~128 estaciones, $n \approx 1{,}545$)
| Variable | Muestras ($n$) | WRF INSIVUMEH Crudo | WRF + DEM 20 m + ANACAFE Calibrado | Mejora Verificada |
| :--- | ---: | :--- | :--- | :--- |
| **$T_{\max}$ (°C)** | 1,541 | $R^2 = 0.458$ · RMSE $2.90\text{ °C}$ · MAE $2.35\text{ °C}$ · PBIAS $-5.71\%$ | **$R^2 = 0.679$ · RMSE $2.23\text{ °C}$ · MAE $1.69\text{ °C}$ · PBIAS $-0.31\%$** | Sesgo prácticamente eliminado; $+0.221$ en $R^2$ |
| **$T_{\text{med}}$ (°C)** | 1,549 | $R^2 = 0.619$ · RMSE $1.78\text{ °C}$ · MAE $1.35\text{ °C}$ · PBIAS $-2.94\%$ | **$R^2 = 0.700$ · RMSE $1.58\text{ °C}$ · MAE $1.18\text{ °C}$ · PBIAS $-0.42\%$** | Error RMSE reducido en $0.20\text{ °C}$ |
| **$T_{\min}$ (°C)** | 1,542 | $R^2 = 0.266$ · RMSE $2.37\text{ °C}$ · MAE $1.83\text{ °C}$ · PBIAS $-3.85\%$ | **$R^2 = 0.474$ · RMSE $2.01\text{ °C}$ · MAE $1.52\text{ °C}$ · PBIAS $-0.59\%$** | Mayor precisión para alertas de heladas |
| **Precipitación (mm)** | 1,549 | PBIAS **$-45.15\%$** *(subestima lluvia real)* | **PBIAS $+1.27\%$** *(sesgo eliminado)* | De *Insatisfactorio* a ***Muy Bueno*** |

#### B. Calibración Conjunta ANACAFE + REDMET ICC (~189 estaciones limpias OMM-488, $n \approx 2{,}067\text{–}2{,}169$, Run #6)
| Variable | Muestras ($n$) | WRF INSIVUMEH Crudo | **WRF + DEM 20 m + ANACAFE + ICC** | Mejora Verificada |
| :--- | ---: | :--- | :--- | :--- |
| **$T_{\max}$ (°C)** | 2,067 | $R^2 = 0.767$ · RMSE $2.52\text{ °C}$ · PBIAS $-5.08\%$ | **$R^2 = 0.871$ · RMSE $1.88\text{ °C}$ · MAE $1.37\text{ °C}$ · PBIAS $-0.24\%$** | $+0.104$ en $R^2$; sesgo eliminado |
| **$T_{\text{med}}$ (°C)** | 2,076 | $R^2 = 0.875$ · RMSE $1.55\text{ °C}$ · PBIAS $-1.43\%$ | **$R^2 = 0.902$ · RMSE $1.37\text{ °C}$ · MAE $1.03\text{ °C}$ · PBIAS $-0.26\%$** | Precisión térmica de referencia ($R^2 > 0.90$) |
| **$T_{\min}$ (°C)** | 2,073 | $R^2 = 0.691$ · RMSE $2.22\text{ °C}$ · PBIAS $+0.82\%$ | **$R^2 = 0.790$ · RMSE $1.83\text{ °C}$ · MAE $1.37\text{ °C}$ · PBIAS $-0.49\%$** | Mayor precisión para alertas de heladas |
| **Precipitación (mm)** | 2,169 | PBIAS **$-49.79\%$** · RMSE $2.91\text{ mm}$ | **PBIAS $+2.31\%$ · RMSE $2.69\text{ mm}$** | De *Insatisfactorio* a ***Muy Bueno*** ($|\text{PBIAS}| < 10\%$) |

---

## 3. Control de Calidad Automático de Estaciones (QA/QC OMM-488 + *Buddy Check*)

Previo a cualquier calibración espacial, las observaciones diarias de ANACAFE e ICC pasan por una arquitectura **Medallion** en tres capas (*Bronce*: crudos intactos en archivo privado; *Plata*: base integrada limpia y etiquetada `estaciones_integradas_limpias.csv`; *Oro*: calibración directa de capas 250 m), implementada en `scripts/qc_estaciones_omm.py`.

### Protección de Eventos Climáticos Extremos (Sin Exclusiones Ciegas)
Para eliminar fallas reales de sensores sin descartar jamás huracanes, frentes fríos severos, olas de calor o sequías prolongadas, el control de calidad separa estrictamente dos niveles:

1. **Nivel 1 — Fallas determinísticas de hardware (imposibles físicamente):**
   - **Consistencia interna y topes térmicos:** $T_{\min} > T_{\max}$, $T_{\text{med}}$ fuera del intervalo $[T_{\min}, T_{\max}]$, topes físicos superiores de Guatemala ($T_{\max} > 45\text{ °C}$ o $T_{\text{med}} > 44\text{ °C}$, preservando heladas reales $< 0\text{ °C}$ en el Altiplano), y amplitud diurna $< 0.4\text{ °C}$ (sensor congelado o lectura parcial) o $> 28\text{ °C}$.
   - **Persistencia plana ("sensor pegado"):** repetición idéntica de temperatura ($|\Delta T| < 0.01\text{ °C}$) durante $\ge 3$ días consecutivos.
   - **Humedad relativa fuera de rango físico:** $\text{HR} < 10\%$ o $> 100\%$ en condiciones tropicales de Guatemala (umbral mínimo homologado con el protocolo del ICC).
   - **Desvío altitudinal físicamente imposible:** desviación $> \pm 8.5\text{ °C}$ respecto al gradiente altitudinal verificado de Guatemala ($T_{\text{esp}}(z) = 27.5 - 0.0058 \cdot z$), lo cual neutraliza automáticamente estaciones hidrológicas o costeras con termómetros averiados.
2. **Nivel 2 — Consenso Espacial (*Buddy Check* OMM-488) para preservar extremos reales:**
   - **Lluvia extrema ($> 200\text{ mm/día}$, ej. tormentas tropicales o huracanes):** se **conserva** como `EXTREMO_VALIDADO` si al menos 1 estación vecina ($< 55\text{ km}$) registró $\ge 45\text{ mm/día}$ en ventana $\pm 1$ día; solo se excluye (`EXCL_LLUVIA_AISLADA`) si es un pico aislado sin respaldo espacial (rebote de balancín).
   - **Saltos térmicos fuertes ($> 7.5\text{ °C/día}$) o anomalías térmicas ($5.5\text{–}8.5\text{ °C}$):** se **conservan** como `EXTREMO_VALIDADO` cuando las estaciones vecinas ($< 60\text{ km}$, ajustadas por altitud) muestran una señal coherente.
   - **Pluviómetro obstruido (`0.0 mm` continuos $\ge 30$ días):** solo se excluye (`EXCL_PLUVIO_TAPADO`) si las vecinas ($< 45\text{ km}$) acumularon $\ge 40\text{ mm}$ en las mismas fechas, evitando confundir una sequía real (p. ej. Corredor Seco) con una falla instrumental.

> **Evidencia verificada en producción (diciembre 2026 — `reporte_qc_estaciones.json`):** Sobre **23,560 registros diarios evaluados** (ANACAFE + ICC), el motor OMM-488 aprobó **22,766 registros limpios** para calibración:
> - **Red ANACAFE (`4,584` filas):** **`97.4%`** de temperatura válida (`4,454 OK` + `13 EXTREMO_VALIDADO`; solo `117` fallas filtradas tras completar altitudes faltantes con el DEM 20 m) y **`100%`** de precipitación y humedad relativa válidas.
> - **Red Privada ICC (`18,976` filas):** **`16,772`** registros térmicos válidos (`88.4%`), filtrando con precisión **2,124** lecturas de sensores averiados o congelados (`1,599` amplitud `< 0.4 °C`, `511` desvíos de estaciones hidrológicas/costeras y `14` pegados) y **556** ceros falsos de humedad relativa. En lluvia, el *Buddy Check* **preservó 15 tormentas extremas reales (`> 200 mm/día`, `EXTREMO_VALIDADO`)** confirmadas por vecinas y descartó únicamente **1** pico aislado de balancín. Todas las exclusiones se aplican por variable individual, conservando válidas las demás variables de la misma estación.

---

## 4. Interpretación Técnica del Indicador PBIAS (Porcentaje de Sesgo)

El indicador **PBIAS** (*Percent Bias*) cuantifica la tendencia sistemática promedio de un modelo a sobreestimar o subestimar las mediciones reales *in situ*:

$$\text{PBIAS} = 100 \times \frac{\sum_{i=1}^{n} (M_i - O_i)}{\sum_{i=1}^{n} O_i}$$

donde $M_i$ es el valor del modelo (WRF crudo o calibrado) y $O_i$ es el valor observado en estación meteorológica.

- **Valor óptimo:** **`0.0%`** (cero error sistemático). Lo determinante no es si el signo es positivo o negativo, sino la magnitud absoluta $| \text{PBIAS} |$ respecto a cero.
- **Signo negativo (ej. `-45.15%` en los 15 días completos / `-33.3%` en prueba de 5 días):** indica que el modelo **subestima** la realidad. En términos concretos, por cada **100 mm** de lluvia medidos en estaciones reales, el WRF crudo estimó únicamente **~55 mm**.
- **Signo positivo cercano a cero (ej. `+1.27%` en los 15 días completos / `+3.5%` en prueba de 5 días):** representa una mejora sustancial; por cada **100 mm** reales medidos en campo, el producto calibrado estima **101.3 mm**.

### Umbrales Oficiales de Desempeño Hidrometeorológico (Moriasi et al., 2007)

| Rango de $\|\text{PBIAS}\|$ | Categoría de Desempeño | Estado del Producto |
| :--- | :--- | :--- |
| $|\text{PBIAS}| < 10\%$ | **Muy Bueno** | **WRF + DEM + ANACAFE Calibrado (`+1.27%` lluvia; `-0.31%` $T_{\max}$)** |
| $10\% \le |\text{PBIAS}| < 15\%$ | Bueno | — |
| $15\% \le |\text{PBIAS}| < 25\%$ | Satisfactorio | — |
| $|\text{PBIAS}| \ge 25\%$ | Insatisfactorio | WRF INSIVUMEH Crudo sin calibración (`-45.15%` lluvia) |

---

## 5. Referencias Metodológicas

- Funk, C., Peterson, P., Landsfeld, M., Pedreros, D., Verdin, J., Shukla, S., Husak, G., Rowland, J., Harrison, L., Hoell, A., & Michaelsen, J. (2015). *The climate hazards infrared precipitation with stations—a new environmental record for monitoring extremes*. Scientific Data, 2, 150066. https://doi.org/10.1038/sdata.2015.66
- Moriasi, D. N., Arnold, J. G., Van Liew, M. W., Bingner, R. L., Harmel, R. D., & Veith, T. L. (2007). *Model evaluation guidelines for systematic quantification of accuracy in watershed simulations*. Transactions of the ASABE, 50(3), 885–900.
- Organización Meteorológica Mundial (OMM). (2012). *Índice normalizado de precipitación: Guía del usuario* (OMM-N° 1090). Ginebra, Suiza.
- Organización Meteorológica Mundial (OMM). (2017). *Directrices de la OMM sobre el cálculo de las normales climáticas* (OMM-N° 1203). Ginebra, Suiza.
- Vega-Nieva, D. J., Briseño-Reyes, J., Nava-Miranda, M. G., Calleros-Flores, E., López-Serrano, P. M., Corral-Rivas, J. J., Montiel-Antuna, E., Cruz-López, M. I., Cuahutle, M., Ressl, R., Alvarado, E., González-Cabán, A., Jiménez, E., & Álvarez-González, J. G. (2018). *Developing models to predict the number of fire hotspots from an accumulated fuel dryness index by vegetation type and region in Mexico*. Forests, 9(4), 190.
