#!/usr/bin/env python3
"""Semáforo de riesgo del S&P 500: cálculo para la página web.

Cinco luces (tendencia, volatilidad, inflación, crédito y diésel > +30 % interanual) y dos versiones:
  V1 prudente: 0 luces 100 %, 1 luz 50 %, 2 o más 0 %; más la señal de salida de la curva del VIX.
  V2 con reentrada por pánico: si el VIX cerró > 40 en las últimas 126 sesiones, mínimo 50 %
     (100 % si además el índice está sobre su media de 200).
Más el módulo opcional de corto táctico.

Descarga VIX y VIX3M (Yahoo; VIX de FRED si falla), BAA10Y e IPC (FRED/BLS) y el precio del diésel (EIA; GASDESW de FRED si falla), los guarda en datos/
y escribe docs/semaforo.json. Usa datos/sp500_diario.csv, que actualiza medidor.py.

Uso:
    python3 medidor/semaforo.py            # descarga y calcula
    python3 medidor/semaforo.py --sin-red  # solo calcula
"""
import argparse, io, json, os, sys, urllib.error, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAT = os.path.join(RAIZ, 'datos')
JSON = os.path.join(RAIZ, 'docs', 'semaforo.json')
UA = {'User-Agent': 'Mozilla/5.0 (medidor-suelo)'}


def leer(nombre):
    p = os.path.join(DAT, nombre)
    if not os.path.exists(p): return pd.Series(dtype=float)
    s = pd.read_csv(p, parse_dates=['Date']).set_index('Date')['Close']
    s = pd.to_numeric(s, errors='coerce').dropna().sort_index()
    return s[~s.index.duplicated(keep='last')]


def guardar(s, nombre):
    s.rename('Close').rename_axis('Date').to_csv(os.path.join(DAT, nombre), date_format='%Y-%m-%d')


def yahoo(simbolo, rango='6mo'):
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{simbolo}?range={rango}&interval=1d'
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        j = json.load(r)['chart']['result'][0]
    t = pd.to_datetime(j['timestamp'], unit='s', utc=True).tz_convert('America/New_York').normalize().tz_localize(None)
    s = pd.Series(j['indicators']['quote'][0]['close'], index=t, dtype=float).dropna()
    ny = pd.Timestamp.now(tz='America/New_York')
    if len(s) and s.index[-1] == ny.normalize().tz_localize(None) and ny.hour < 17:
        s = s.iloc[:-1]  # sesión aún abierta
    return s


def fred(serie, desde=None):
    if desde is None: desde = f'{pd.Timestamp.now().year - 3}-01-01'
    clave = os.environ.get('FRED_API_KEY')
    if clave:  # API oficial de FRED (clave gratuita); responde mejor desde GitHub
        url = (f'https://api.stlouisfed.org/fred/series/observations?series_id={serie}'
               f'&observation_start={desde}&file_type=json&api_key={clave}')
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            obs = json.load(r)['observations']
        s = pd.Series({pd.Timestamp(o['date']): pd.to_numeric(o['value'], errors='coerce') for o in obs}).dropna()
        if s.empty: raise ValueError('FRED sin datos')
        return s
    url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={serie}&cosd={desde}'
    # sin cabecera propia: FRED deja colgada la conexión con el User-Agent de UA
    with urllib.request.urlopen(url, timeout=60) as r:
        d = pd.read_csv(io.StringIO(r.read().decode()))
    d.columns = ['Date', 'Close']
    d['Close'] = pd.to_numeric(d.Close, errors='coerce')
    d = d.dropna()
    return pd.Series(d.Close.values, index=pd.to_datetime(d.Date))


def bls_ipc():
    """IPC-U sin desestacionalizar (la misma serie que CPIAUCNSL de FRED), de la API pública del BLS."""
    hoy = pd.Timestamp.now().year
    cuerpo = json.dumps({'seriesid': ['CUUR0000SA0'], 'startyear': str(hoy - 4), 'endyear': str(hoy)}).encode()
    req = urllib.request.Request('https://api.bls.gov/publicAPI/v2/timeseries/data/', data=cuerpo,
                                 headers={**UA, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        j = json.load(r)
    filas = [(pd.Timestamp(int(d['year']), int(d['period'][1:]), 1), pd.to_numeric(d['value'], errors='coerce'))
             for d in j['Results']['series'][0]['data'] if d['period'].startswith('M') and d['period'] != 'M13']
    filas = [(t, v) for t, v in filas if pd.notna(v)]
    if not filas: raise ValueError(j.get('message') or 'BLS sin datos')
    return pd.Series(dict(filas)).sort_index()


def eia_diesel():
    """Precio semanal del diésel en gasolinera, EE. UU. (EIA; la misma serie que GASDESW de FRED). Se publica el lunes."""
    url = 'https://www.eia.gov/dnav/pet/hist_xls/EMD_EPD2D_PTE_NUS_DPGw.xls'
    with urllib.request.urlopen(url, timeout=60) as r:  # la EIA rechaza agentes con nombre propio
        d = pd.read_excel(io.BytesIO(r.read()), sheet_name='Data 1', skiprows=2)
    d.columns = ['Date', 'Close']
    d['Close'] = pd.to_numeric(d.Close, errors='coerce')
    d = d.dropna()
    return pd.Series(d.Close.values, index=pd.to_datetime(d.Date)).sort_index()


def eia_produccion_diesel():
    """Producción semanal de diésel y gasóleo en EE. UU., miles de barriles al día (EIA, WDIRPUS2). No entra en las luces."""
    url = 'https://www.eia.gov/dnav/pet/hist_xls/WDIRPUS2w.xls'
    with urllib.request.urlopen(url, timeout=60) as r:
        d = pd.read_excel(io.BytesIO(r.read()), sheet_name='Data 1', skiprows=2)
    d.columns = ['Date', 'Close']
    d['Close'] = pd.to_numeric(d.Close, errors='coerce')
    d = d.dropna()
    return pd.Series(d.Close.values, index=pd.to_datetime(d.Date)).sort_index()


def fusionar(nombre, nuevo):
    viejo = leer(nombre)
    s = pd.concat([viejo, nuevo]); s = s[~s.index.duplicated(keep='last')].sort_index()
    guardar(s, nombre)


def descargar():
    trabajos = [
        ('vix.csv', [lambda: yahoo('%5EVIX'), lambda: fred('VIXCLS')]),
        ('vix3m.csv', [lambda: yahoo('%5EVIX3M'), lambda: fred('VXVCLS')]),
        ('baa10y.csv', [lambda: fred('BAA10Y')]),
        ('ipc.csv', [bls_ipc, lambda: fred('CPIAUCNSL', '2015-01-01')]),
        ('diesel.csv', [eia_diesel, lambda: fred('GASDESW')]),
        ('diesel_produccion.csv', [eia_produccion_diesel]),  # solo informativa, para el widget
        ('eurusd.csv', [lambda: yahoo('EURUSD=X'), lambda: fred('DEXUSEU')]),
    ]
    for nombre, fuentes in trabajos:
        for i, f in enumerate(fuentes):
            try:
                x = f().round({'diesel.csv': 3, 'eurusd.csv': 4, 'diesel_produccion.csv': 0}.get(nombre, 2)); fusionar(nombre, x); print(f'{nombre}: {len(x)} datos (fuente {i + 1}), último {x.index[-1]:%Y-%m-%d}'); break
            except Exception as e:  # noqa: BLE001
                print(f'{nombre} fuente {i + 1} falló: {e}', file=sys.stderr)


def rsi2(c):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 2, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 2, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def calcular():
    spx = leer('sp500_diario.csv'); vix = leer('vix.csv'); v3 = leer('vix3m.csv')
    baa = leer('baa10y.csv'); ipc = leer('ipc.csv'); dz = leer('diesel.csv')
    D = pd.DataFrame({'c': spx}).loc['1989-01-01':]
    D['ma'] = D.c.rolling(200).mean()
    D['vix'] = vix.reindex(D.index).ffill(limit=3)
    D['v3'] = v3.reindex(D.index).ffill(limit=3)
    # crédito: diferencial y su media de 252 sesiones
    b = baa.copy(); bm = b.rolling(252).mean()
    D['baa'] = b.reindex(D.index, method='ffill'); D['baa_media'] = bm.reindex(D.index, method='ffill')
    D['baa_fecha'] = pd.Series(b.index, index=b.index).reindex(D.index, method='ffill')
    # inflación: interanual del IPC y la de tres meses antes; mes publicado = m-1 desde el día 15, si no m-2
    if len(ipc):
        yoy = ipc.pct_change(12); yoy3 = yoy.shift(3)
        mes = D.index.to_period('M') - np.where(D.index.day >= 15, 1, 2)
        ref = pd.PeriodIndex(mes, freq='M').to_timestamp()
        D['ipc_mes'] = ref
        D['ipc_yoy'] = yoy.reindex(ref).values
        D['ipc_yoy3'] = yoy3.reindex(ref).values
        # si aún no está ese mes, el último disponible
        falta = D.ipc_yoy.isna()
        if falta.any():
            ult = yoy.dropna().index[-1]
            D.loc[falta & (D.ipc_mes > ult), ['ipc_mes', 'ipc_yoy', 'ipc_yoy3']] = [ult, yoy[ult], yoy3[ult]]
    else:
        D['ipc_mes'] = pd.NaT; D['ipc_yoy'] = np.nan; D['ipc_yoy3'] = np.nan

    # diésel: precio semanal frente al de 52 semanas antes; el dato del lunes se usa desde el miércoles
    if len(dz):
        dy = dz / dz.shift(52) - 1
        fi = pd.Series(dz.index, index=dz.index)
        dy.index = dy.index + pd.Timedelta(days=2); fi.index = dy.index
        pr = dz.copy(); pr.index = dy.index
        idx = D.index.union(dy.index)
        D['dies_yoy'] = dy.reindex(idx).ffill().reindex(D.index)
        D['dies_precio'] = pr.reindex(idx).ffill().reindex(D.index)
        D['dies_fecha'] = fi.reindex(idx).ffill().reindex(D.index)
    else:
        D['dies_yoy'] = np.nan; D['dies_precio'] = np.nan; D['dies_fecha'] = pd.NaT

    D['L_tend'] = D.c < D.ma
    D['L_vol'] = D.vix > 25
    D['L_inf'] = (D.ipc_yoy >= 0.05) & (D.ipc_yoy > D.ipc_yoy3)
    D['L_cred'] = D.baa > D.baa_media + 0.2
    D['L_dies'] = D.dies_yoy > 0.30
    D['luces'] = D[['L_tend', 'L_vol', 'L_inf', 'L_cred', 'L_dies']].sum(axis=1)
    D['v1_base'] = D.luces.map({0: 1.0, 1: 0.5}).fillna(0.0)

    # V1: salida por la curva del VIX (invertida = VIX > VIX3M)
    inv = (D.vix > D.v3)
    normal10 = (~inv).rolling(10).sum() == 10
    hubo_inv = inv.rolling(126).max() == 1
    cond = (normal10 & hubo_inv & D.v3.notna()).fillna(False)
    activa, fin, curva = False, None, []
    idx = list(D.index)
    for i, t in enumerate(idx):
        if inv.iloc[i]: activa = False
        if cond.iloc[i] and not (cond.iloc[i - 1] if i else False):
            activa, fin = True, i + 62
        if activa and i > fin: activa = False
        curva.append(activa)
    D['curva'] = curva
    D['v1'] = np.where(D.curva, np.maximum(D.v1_base, 0.5), D.v1_base)

    # V2: reentrada por pánico
    D['panico'] = (D.vix > 40).rolling(126, min_periods=1).max() == 1
    D['v2'] = np.where(D.panico, np.where(D.c > D.ma, 1.0, np.maximum(D.v1_base, 0.5)), D.v1_base)

    # corto táctico
    D['rsi2'] = rsi2(D.c)
    D['corto_senal'] = (D.c < D.ma) & (D.ma < D.ma.shift(20)) & (D.rsi2 > 90)
    return D


def sonda():
    for url in ('https://api.stlouisfed.org/fred/series?series_id=BAA10Y&file_type=json',):
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20)
            print('sonda', url, 'ok')
        except urllib.error.HTTPError as e:
            print('sonda', url, 'responde', e.code)
        except Exception as e:  # noqa: BLE001
            print('sonda', url, 'falla', e)


def main():
    if os.environ.get('SONDA'): sonda()
    p = argparse.ArgumentParser(); p.add_argument('--sin-red', action='store_true'); a = p.parse_args()
    if not a.sin_red: descargar()
    D = calcular(); D = D[D.ma.notna()]
    h = D.iloc[-1]; t = D.index[-1]
    f = lambda x: None if pd.isna(x) else float(x)
    color = ['verde', 'ambar', 'rojo'][min(int(h.luces), 2)]

    # corto: señal en las últimas 6 sesiones -> ventana de 5 sesiones a partir del cierre siguiente
    ult = D.corto_senal.iloc[-6:]
    corto = {'senal_hoy': bool(h.corto_senal), 'rsi2': f(h.rsi2),
             'ma_sube': bool(h.ma >= D.ma.iloc[-21]), 'ma_hace20': f(D.ma.iloc[-21]),
             'ultima_senal': f'{ult[ult].index[-1]:%Y-%m-%d}' if ult.any() else None}

    pan = D.vix > 40
    ult_panico = pan[pan].index[-1] if pan.any() else None
    vix_fecha = D.vix.last_valid_index()

    eur = leer('eurusd.csv')  # dólares por euro; no entra en las luces, lo usa el widget del CFD

    hist = D.loc[t - pd.DateOffset(years=2):]
    out = {
        'actualizado': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'fecha': f'{t:%Y-%m-%d}', 'luces_n': int(h.luces), 'color': color,
        'v1': f(h.v1), 'v2': f(h.v2), 'v1_base': f(h.v1_base),
        'luces': {
            'tendencia': {'on': bool(h.L_tend), 'valor': f(h.c), 'ref': f(h.ma)},
            'volatilidad': {'on': bool(h.L_vol), 'valor': f(h.vix), 'ref': 25.0,
                            'fecha': f'{vix_fecha:%Y-%m-%d}' if vix_fecha is not None else None},
            'inflacion': {'on': bool(h.L_inf), 'valor': f(h.ipc_yoy), 'ref': f(h.ipc_yoy3),
                          'mes': None if pd.isna(h.ipc_mes) else f'{pd.Timestamp(h.ipc_mes):%Y-%m}'},
            'credito': {'on': bool(h.L_cred), 'valor': f(h.baa), 'ref': f(h.baa_media + 0.2), 'media': f(h.baa_media),
                        'fecha': None if pd.isna(h.baa_fecha) else f'{pd.Timestamp(h.baa_fecha):%Y-%m-%d}'},
            'diesel': {'on': bool(h.L_dies), 'valor': f(h.dies_yoy), 'ref': 0.30, 'precio': f(h.dies_precio),
                       'fecha': None if pd.isna(h.dies_fecha) else f'{pd.Timestamp(h.dies_fecha):%Y-%m-%d}'},
        },
        'curva': {'activa': bool(h.curva), 'vix': f(h.vix), 'vix3m': f(h.v3), 'invertida': bool(h.vix > h.v3) if pd.notna(h.v3) else None,
                  'sesiones_normal': int(((D.vix <= D.v3)[::-1].cumprod()).sum())},
        'panico': {'activo': bool(h.panico), 'ultimo_vix40': f'{ult_panico:%Y-%m-%d}' if ult_panico is not None else None},
        'corto': corto,
        'eurusd': {'valor': f(eur.iloc[-1]), 'fecha': f'{eur.index[-1]:%Y-%m-%d}'} if len(eur) else None,
        'historia': [{'f': f'{i:%Y-%m-%d}', 'n': int(r.luces), 'v1': float(r.v1), 'v2': float(r.v2)} for i, r in hist.iterrows()],
    }
    with open(JSON, 'w') as fh: json.dump(out, fh, ensure_ascii=False, separators=(',', ':'))
    L = out['luces']
    print(f"{out['fecha']}: {out['luces_n']} luces ({color}) V1 {h.v1:.0%} V2 {h.v2:.0%} | "
          f"SPX {h.c:.1f} vs MA {h.ma:.1f}; VIX {h.vix}; IPC {L['inflacion']['valor']} ({L['inflacion']['mes']}); "
          f"BAA {h.baa} vs {h.baa_media + 0.2:.2f}; diésel {L['diesel']['valor']}; curva {h.curva}; pánico {h.panico}; RSI2 {h.rsi2:.1f}")


if __name__ == '__main__':
    main()
