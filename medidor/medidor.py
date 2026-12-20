#!/usr/bin/env python3
"""Medidor de suelo del S&P 500 (0 a 10): cálculo para la página web.

1. Descarga los cierres que falten (Yahoo Finance; si falla, FRED) y los añade a
   datos/sp500_diario.csv.
2. Calcula la lectura del día con el mismo método que la herramienta del libro.
3. Escribe docs/datos.json, que lee la página (docs/index.html).

Uso:
    python3 medidor/medidor.py              # descarga, calcula y escribe
    python3 medidor/medidor.py --sin-red    # solo calcula con el CSV que hay
"""
import argparse, csv, io, json, os, sys, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(RAIZ, 'datos', 'sp500_diario.csv')
JSON = os.path.join(RAIZ, 'docs', 'datos.json')
UMBRAL, DESDE = 0.10, '1950'
REBOTES = np.array([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 25]) / 100
UA = {'User-Agent': 'Mozilla/5.0 (medidor-suelo)'}


# ---------------------------------------------------------------- datos
def cargar(ruta=CSV):
    s = pd.read_csv(ruta, parse_dates=['Date']).set_index('Date')['Close'].sort_index()
    return s[~s.index.duplicated(keep='last')].dropna()


def de_yahoo():
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=1mo&interval=1d'
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        j = json.load(r)['chart']['result'][0]
    t = pd.to_datetime(j['timestamp'], unit='s', utc=True).tz_convert('America/New_York').normalize().tz_localize(None)
    c = j['indicators']['quote'][0]['close']
    s = pd.Series(c, index=t, dtype=float).dropna()
    # la última vela puede ser la sesión en curso: solo se guarda si el mercado ya cerró
    ny = pd.Timestamp.now(tz='America/New_York')
    if len(s) and s.index[-1] == ny.normalize().tz_localize(None) and ny.hour < 17:
        s = s.iloc[:-1]
    return s


def de_fred():
    url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500'
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        d = pd.read_csv(io.StringIO(r.read().decode()))
    d.columns = ['Date', 'Close']
    d['Close'] = pd.to_numeric(d.Close, errors='coerce')
    return d.dropna().set_index(pd.to_datetime(d.dropna().Date))['Close']


def actualizar(s):
    nuevos = None
    for fuente in (de_yahoo, de_fred):
        try:
            x = fuente()
            x = x[x.index > s.index[-1]]
            print(f'{fuente.__name__}: {len(x)} cierres nuevos')
            nuevos = x
            break
        except Exception as e:  # noqa: BLE001
            print(f'{fuente.__name__} falló: {e}', file=sys.stderr)
    if nuevos is None or nuevos.empty:
        return s
    previo, buenos = s.iloc[-1], []
    for t, c in nuevos.items():
        if abs(c / previo - 1) > 0.15:  # dato raro: mejor no guardarlo
            print(f'descarto {t:%Y-%m-%d} {c}: salto de {c / previo - 1:+.1%}', file=sys.stderr)
            continue
        buenos.append((t, round(float(c), 2))); previo = c
    if buenos:
        with open(CSV, 'a', newline='') as fh:
            w = csv.writer(fh)
            for t, c in buenos: w.writerow([f'{t:%Y-%m-%d}', c])
    return cargar()


# ---------------------------------------------------------------- método (igual que la herramienta del libro)
def episodios(s, umbral):
    pk = s.cummax(); dd = s / pk - 1
    eps, en = [], False
    for t, x in dd.items():
        if not en and x < 0:
            en, ini, low, lt = True, t, x, t
        if en:
            if x < low: low, lt = x, t
            if x >= 0:
                en = False
                if low <= -umbral: eps.append((ini, lt, t, low))
    if en and low <= -umbral: eps.append((ini, lt, None, low))
    return pd.DataFrame(eps, columns=['pico', 'suelo', 'recup', 'prof'])


def tabla_rebotes(s, E, umbral):
    filas = []
    cerr = E[E.recup.notna()]
    for R in REBOTES:
        n = k = 0
        for _, e in cerr.iterrows():
            x = s.loc[e.pico:e.recup]; pk = s.loc[:e.pico].max()
            low, lowt, act = np.inf, None, False
            for t, c in x.items():
                if c < low: low, lowt = c, t
                if low / pk - 1 <= -umbral: act = True
                if act and c / low - 1 >= R:
                    n += 1; k += (lowt == e.suelo); break
        filas.append((R, k, n, k / n if n else np.nan))
    T = pd.DataFrame(filas, columns=['rebote', 'aciertos', 'casos', 'prob'])
    T['prob_suave'] = np.minimum(np.maximum.accumulate(T.prob.ffill()), 0.95)
    return T


def aguja(reb, T):
    return 10 * np.interp(reb, T.rebote, T.prob_suave)


def serie_estado(s, umbral):
    """Para cada día: máximo, mínimo desde el último máximo, rebote y si el medidor está encendido."""
    pk = s.cummax()
    tramo = (s >= pk).cumsum()          # cada nuevo máximo abre un tramo
    low = s.groupby(tramo).cummin()
    return pd.DataFrame({'cierre': s, 'maximo': pk, 'minimo': low,
                         'rebote': s / low - 1, 'activo': (low / pk - 1) <= -umbral})


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--sin-red', action='store_true')
    a = p.parse_args()

    s = cargar()
    if not a.sin_red:
        s = actualizar(s)

    E = episodios(s, UMBRAL); E = E[E.pico >= DESDE]
    T = tabla_rebotes(s, E, UMBRAL)
    n = int(E.recup.notna().sum())
    D = serie_estado(s, UMBRAL)

    hoy = D.iloc[-1]; fecha = D.index[-1]
    x = s.loc[:fecha]; ult_max = x[x >= x.cummax()].index[-1]
    fecha_min = x.loc[ult_max:].idxmin()
    val = float(aguja(hoy.rebote, T)) if hoy.activo else None

    objetivos = {}
    for obj in (5, 7, 9):
        if T.prob_suave.max() >= obj / 10:
            r = float(np.interp(obj / 10, T.prob_suave, T.rebote))
            objetivos[str(obj)] = {'rebote': r, 'cierre': float(hoy.minimo * (1 + r))}

    # historia de los dos últimos años (aguja con la tabla de hoy)
    H = D.loc[fecha - pd.DateOffset(years=2):]
    hist = [{'f': f'{t:%Y-%m-%d}', 'c': round(float(r.cierre), 2),
             'a': round(float(aguja(r.rebote, T)), 2) if r.activo else None} for t, r in H.iterrows()]

    # caídas terminadas usadas en la tabla
    caidas = [{'pico': f'{e.pico:%Y-%m-%d}', 'suelo': f'{e.suelo:%Y-%m-%d}',
               'recup': f'{e.recup:%Y-%m-%d}', 'prof': round(float(e.prof), 4)}
              for _, e in E[E.recup.notna()].iterrows()]

    out = {
        'actualizado': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'fecha': f'{fecha:%Y-%m-%d}', 'cierre': float(hoy.cierre),
        'maximo': float(hoy.maximo), 'fecha_max': f'{ult_max:%Y-%m-%d}',
        'minimo': float(hoy.minimo), 'fecha_min': f'{fecha_min:%Y-%m-%d}',
        'caida_max': float(hoy.minimo / hoy.maximo - 1), 'caida_hoy': float(hoy.cierre / hoy.maximo - 1),
        'rebote': float(hoy.rebote), 'activo': bool(hoy.activo), 'aguja': val,
        'aguja_en_minimo': float(aguja(0, T)),
        'umbral': UMBRAL, 'desde': DESDE, 'n_caidas': n,
        'tabla': [{k: (None if pd.isna(v) else float(v)) for k, v in r.items()} for _, r in T.iterrows()],
        'objetivos': objetivos, 'historia': hist, 'caidas': caidas,
    }
    os.makedirs(os.path.dirname(JSON), exist_ok=True)
    with open(JSON, 'w') as fh: json.dump(out, fh, ensure_ascii=False, separators=(',', ':'))
    print(f"{out['fecha']}: cierre {out['cierre']:.2f}, rebote {out['rebote']:+.1%}, "
          f"aguja {'apagado' if val is None else f'{val:.1f}'}")


if __name__ == '__main__':
    main()
