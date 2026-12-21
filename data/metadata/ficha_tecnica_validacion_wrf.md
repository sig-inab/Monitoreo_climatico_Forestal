# Ficha Técnica de Validación y Calibración — Modelo WRF INSIVUMEH + Red ANACAFE + Red Privada REDMET ICC + CHIRPS v3.0

**Plataforma:** AstrOnium — Sistema de Monitoreo Climático Forestal (SIG-INAB)  
**Ámbito:** Boletines Climáticos Forestales Quincenales y Visor de Susceptibilidad en ArcGIS Experience Builder (`250 m/píxel`, agregación por subregiones, regiones INAB, municipios, departamentos y regiones REDD+)  
**Línea base documentada:** Quincena `2026-12_Q2` (`2026-12-07` al `2026-12-21`, 15 días completos, corrida WRF `20261221_00Z`)

---

## 1. Justificación Científica de la Calibración Multi-Fuente

El modelo numérico regional **WRF de INSIVUMEH** (`ecmwf_bmj_4km`, `regional`, `gfsd1`) ofrece una resolución espacial (4 km) y física orográfica muy superior a los modelos globales (9–25 km) sobre el relieve complejo de Guatemala. Sin embargo, al ser un modelo numérico dinámico de pronóstico ejecutado en tiempo real (`00Z`), **no asimila observaciones pluviométricas ni térmicas locales en tierra** y presenta sesgos sistemáticos propios de la parametrización convectiva (*Betts-Miller-Janjić*).

Para conservar el insumo oficial de INSIVUMEH y garantizar exactitud cuantitativa en campo, el pipeline quincenal aplica un esquema auditable en tres capas:

1. **Desagregación topográfica a 250 m (`DEM_Guatemala_20m`):** corrige la temperatura mediante el gradiente adiabático ambiental ($-0.0065\text{ °C/m}$) respecto a la elevación media de la celda WRF de 4 km y aplica modulación orográfica conservativa en precipitación.
2. **Calibración diaria *in situ* diferenciada por variable (~189 estaciones limpias OMM-488 de ANACAFE + REDMET ICC):**
   - **Temperatura ($T_{\max}, T_{\text{med}}, T_{\min}$):** interpolación del campo residual ($r_i = \text{Observado}_i - \text{WRF+DEM}_i$) con decaimiento gaussiano por distancia ($\sigma = 0.35^\circ \approx 38\text{ km}$).
   - **Precipitación:** **Regresión-Kriging adaptativa** (Hengl et al., 2007; Goudenhoofdt & Delobbe, 2009) con radio espacial corto específico para lluvia ($\sigma = 0.18^\circ \approx 20\text{ km}$; Goovaerts, 2000; Grimes & Pardo-Igúzquiza, 2010), ganancia diaria adaptativa $\beta \in [0, 1]$ estimada sin fuga en LOOCV y control suave de intermitencia seco/húmedo ($p_{\text{wet}} < 0.08$ y $\text{WRF} < 0.2\text{ mm} \rightarrow 0\text{ mm}$; Chappell et al., 2013), retornando suavemente al WRF oficial en regiones sin cobertura instrumental.
3. **Fusión multiplicativa con CHIRPS v3.0 (OMM-1090 / Funk et al., 2015) en zonas sin cobertura de estaciones:** en territorios alejados de la red en tierra (Petén, Izabal, Franja Transversal del Norte), donde el peso instrumental decae a cero, se aplica un factor acotado de corrección de sesgo precipitación WRF vs. **CHIRPS v3.0** (`0.55–1.85`) ponderado por $(1 - w_{\text{estaciones}})$. Además, CHIRPS v3.0 aporta la **Normal Climatológica Estándar 1991–2020** y la memoria de sequía multimes (**SPI-3 / SPEI-3**).

---

## 2. Validación Estadística LOOCV (*Leave-One-Out Cross-Validation*)

La validación se ejecuta contra la **verdad en tierra (*in situ*)** de las redes **ANACAFE + REDMET ICC** (~189 estaciones depuradas OMM-488). Mediante **LOOCV**, cada estación se oculta temporalmente del ajuste, se predice su valor usando solo las estaciones restantes (incluyendo la estimación de $\beta_{-i}$ fuera de muestra en precipitación) y se compara contra su registro real. En precipitación se evalúan **dos escalas complementarias** (Ebert, 2008; Roberts & Lean, 2008): la escala **diaria puntual** (afectada por el *double penalty* convectivo) y el **acumulado quincenal de 15 días**, que es el insumo real que alimenta los mapas de susceptibilidad (SPPIF, CDI-WRF y Deslizamientos).

### Resultados Verificados en Producción — Quincena `2026-12_Q2` (`2026-12-07` al `2026-12-21`, ANACAFE + ICC OMM-488)
| Variable | Muestras ($n$) | WRF INSIVUMEH Crudo | **WRF + DEM 20 m + ANACAFE + ICC (Calibrado 250 m)** | Mejora Verificada |
| :--- | ---: | :--- | :--- | :--- |
| **$T_{\max}$ (°C)** | 2,044 | $R^2 = 0.729$ · RMSE $2.85\text{ °C}$ · PBIAS $-3.74\%$ | **$R^2 = 0.887$ · RMSE $1.84\text{ °C}$ · MAE $1.37\text{ °C}$ · PBIAS $-0.20\%$** | $+0.158$ en $R^2$; RMSE $-1.01\text{ °C}$ |
| **$T_{\text{med}}$ (°C)** | 2,065 | $R^2 = 0.847$ · RMSE $1.70\text{ °C}$ · PBIAS $-0.67\%$ | **$R^2 = 0.902$ · RMSE $1.36\text{ °C}$ · MAE $1.02\text{ °C}$ · PBIAS $-0.19\%$** | Precisión térmica de referencia ($R^2 > 0.90$) |
| **$T_{\min}$ (°C)** | 2,061 | $R^2 = 0.709$ · RMSE $2.08\text{ °C}$ · PBIAS $+0.35\%$ | **$R^2 = 0.800$ · RMSE $1.72\text{ °C}$ · MAE $1.29\text{ °C}$ · PBIAS $-0.41\%$** | Mayor precisión para alertas de heladas |
| **Precipitación diaria (mm/d)** | 2,135 | $R^2 = 0.099$ · RMSE $3.91\text{ mm/d}$ · PBIAS **$-65.60\%$** | **$R^2 = 0.276$ · RMSE $3.51\text{ mm/d}$ · MAE $0.81\text{ mm/d}$ · PBIAS $-4.79\%$** | $+0.177$ en $R^2$; PBIAS de *Insatisfactorio* a ***Muy Bueno*** |
| **Precipitación acumulada 15d (mm)** | 151 | $R^2 = 0.356$ · RMSE $25.73\text{ mm}$ · PBIAS **$-64.91\%$** | **$R^2 = 0.556$ · RMSE $21.35\text{ mm}$ · MAE $7.55\text{ mm}$ · PBIAS $-2.88\%$** | $+0.200$ en $R^2$; escala operativa real de mapas |

---

## 3. Control de Calidad Automático de Estaciones (QA/QC OMM-488 + *Buddy Check*)

Previo a cualquier calibración espacial, las observaciones diarias de ANACAFE e ICC pasan por una depuración automatizada implementada en `scripts/qc_estaciones_omm.py` (`estaciones_integradas_limpias.csv` en memoria privada).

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

- **Valor óptimo:** **`0.0%`** (cero error sistemático). Lo determinante no es si el signo es positivo o negativo, sino la magnitud absoluta $|\text{PBIAS}|$ respecto a cero.
- **Signo negativo severo (ej. `-65.6%` en WRF crudo):** indica que el modelo **subestima** fuertemente la realidad en campo.
- **Cercano a cero (ej. `-2.88%` en acumulado 15d y `-4.79%` en lluvia diaria):** clasifica como **Muy Bueno** según Moriasi et al. (2007).

### Umbrales Oficiales de Desempeño Hidrometeorológico (Moriasi et al., 2007)

| Rango de $\|\text{PBIAS}\|$ | Categoría de Desempeño | Estado del Producto |
| :--- | :--- | :--- |
| $|\text{PBIAS}| < 10\%$ | **Muy Bueno** | **WRF Calibrado (`-2.88%` lluvia 15d; `-4.79%` lluvia diaria; `-0.20%` $T_{\max}$)** |
| $10\% \le |\text{PBIAS}| < 15\%$ | Bueno | Margen aceptable en eventos convectivos intensos |
| $15\% \le |\text{PBIAS}| < 25\%$ | Satisfactorio | Límite operativo superior recomendado |
| $|\text{PBIAS}| \ge 25\%$ | Insatisfactorio | WRF INSIVUMEH Crudo sin calibración (`-65.60%` lluvia) |

---

## 5. Referencias Metodológicas

- Chappell, A., Renzullo, L. J., Raupach, T. H., & Haylock, M. (2013). *Evaluating geostatistical methods of blending satellite and gauge data to estimate near real-time daily rainfall for Australia*. Journal of Hydrology, 493, 105–114.
- Ebert, E. E. (2008). *Fuzzy verification of high-resolution gridded forecasts: A review and proposed framework*. Meteorological Applications, 15(1), 51–64.
- Funk, C., Peterson, P., Landsfeld, M., Pedreros, D., Verdin, J., Shukla, S., Husak, G., Rowland, J., Harrison, L., Hoell, A., & Michaelsen, J. (2015). *The climate hazards infrared precipitation with stations—a new environmental record for monitoring extremes*. Scientific Data, 2, 150066.
- Goovaerts, P. (2000). *Geostatistical approaches for incorporating elevation into the spatial interpolation of rainfall*. Journal of Hydrology, 228(1–2), 113–129.
- Goudenhoofdt, E., & Delobbe, L. (2009). *Evaluation of radar-gauge merging methods for quantitative precipitation estimates*. Hydrology and Earth System Sciences, 13, 195–203.
- Grimes, D. I. F., & Pardo-Igúzquiza, E. (2010). *Geostatistical analysis of rainfall*. Geographical Analysis, 42(2), 136–160.
- Hengl, T., Heuvelink, G. B. M., & Rossiter, D. G. (2007). *About regression-kriging: From equations to case studies*. Computers & Geosciences, 33(10), 1301–1315.
- Moriasi, D. N., Arnold, J. G., Van Liew, M. W., Bingner, R. L., Harmel, R. D., & Veith, T. L. (2007). *Model evaluation guidelines for systematic quantification of accuracy in watershed simulations*. Transactions of the ASABE, 50(3), 885–900.
- Organización Meteorológica Mundial (OMM). (2012). *Índice normalizado de precipitación: Guía del usuario* (OMM-N° 1090). Ginebra, Suiza.
- Organización Meteorológica Mundial (OMM). (2017). *Directrices de la OMM sobre el cálculo de las normales climáticas* (OMM-N° 1203). Ginebra, Suiza.
- Roberts, N. M., & Lean, H. W. (2008). *Scale-selective verification of rainfall accumulations from high-resolution forecasts of convective events*. Monthly Weather Review, 136(1), 78–97.
- Vega-Nieva, D. J., Briseño-Reyes, J., Nava-Miranda, M. G., Calleros-Flores, E., López-Serrano, P. M., Corral-Rivas, J. J., Montiel-Antuna, E., Cruz-López, M. I., Cuahutle, M., Ressl, R., Alvarado, E., González-Cabán, A., Jiménez, E., & Álvarez-González, J. G. (2018). *Developing models to predict the number of fire hotspots from an accumulated fuel dryness index by vegetation type and region in Mexico*. Forests, 9(4), 190.
