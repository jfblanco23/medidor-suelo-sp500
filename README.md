# Medidor de suelo y semáforo del S&P 500

Página que muestra, de 0 a 10, la probabilidad de que el mínimo más reciente del S&P 500 sea el suelo de la caída en curso. Se actualiza sola cada día laborable.

- `docs/index.html`: la página (GitHub Pages, carpeta `docs/` de la rama `main`).
- `docs/datos.json`: la lectura del día, que escribe el cálculo.
- `medidor/medidor.py`: descarga los cierres nuevos (Yahoo Finance; FRED si falla), calcula la lectura y escribe `datos.json`.
- `medidor/semaforo.py`: descarga VIX, VIX a 3 meses (Yahoo; FRED si falla), BAA10Y e IPC (FRED), calcula el semáforo y escribe `docs/semaforo.json`.
- `medidor/zbt.py`: descarga los avances y descensos de Nueva York (hoja gratuita de McClellan Financial Publications), sigue la media del ZBT y escribe `docs/zbt.json`. Solo informa: no cambia la aguja.
- `datos/`: cierres diarios del S&P 500 desde 1927, VIX, VIX3M, BAA10Y, IPC y la media del ZBT.
- `.github/workflows/actualizar.yml`: ejecuta el cálculo de lunes a viernes a las 22:30 UTC y guarda el resultado.

## Método

1. Se enciende cuando la caída desde el máximo histórico supera el 10 %.
2. Toma el mínimo de esa caída y mide el rebote del último cierre desde él.
3. En las caídas de más del 10 % ya terminadas desde 1950, cuenta en cuántas, la primera vez que el índice rebotó eso desde un mínimo, ese mínimo fue el suelo definitivo.
4. La aguja es esa proporción ×10, interpolada, sin bajar al pedir más rebote y con tope de 9,5.

Es una frecuencia histórica, no una predicción ni una recomendación de inversión.

## Uso local

```
pip install pandas numpy xlrd
python3 medidor/medidor.py            # descarga y calcula
python3 medidor/medidor.py --sin-red  # solo calcula con el CSV
python3 medidor/zbt.py                # la línea del ZBT (--sin-red igual)
python3 medidor/semaforo.py           # el semáforo (--sin-red igual)
python3 -m http.server -d docs        # y abrir http://localhost:8000
```

Para forzar una actualización: pestaña Actions → «Actualizar medidor» → Run workflow.
