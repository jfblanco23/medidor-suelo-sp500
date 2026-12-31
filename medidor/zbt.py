#!/usr/bin/env python3
"""ZBT (impulso de amplitud de Zweig): línea informativa bajo el medidor. No cambia la aguja.

Media exponencial de 10 días de avances/(avances+descensos) en la Bolsa de Nueva York. Salta al
pasar de 0,615 si el último día por debajo de 0,40 fue 10 sesiones antes o menos.

Descarga la hoja gratuita de McClellan Financial Publications (cubre unos meses), sigue la media
guardada en datos/zbt.csv y escribe docs/zbt.json. Se ejecuta después de medidor.py, porque usa sus
fechas de sesión y su mínimo. Si la descarga falla, se queda el último valor, con su fecha.

Uso: python3 medidor/zbt.py [--sin-red]
"""
import json, os, sys, urllib.request
import pandas as pd

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(RAIZ, 'datos', 'zbt.csv')
URL = 'https://www.mcoscillator.com/data/osc_data/OSC-DATA.xls'
UA = {'User-Agent': 'Mozilla/5.0 (medidor-suelo)'}
BAJO, ALTO, PLAZO, ALFA = 0.40, 0.615, 10, 2 / 11
ARRANQUE = 30   # sesiones que se descartan si hay que empezar la media de cero


def descargar():
    """Proporción diaria de acciones que suben."""
    import xlrd
    with urllib.request.urlopen(urllib.request.Request(URL, headers=UA), timeout=60) as r:
        h = xlrd.open_workbook(file_contents=r.read()).sheet_by_name('A')
    if 'ADV' not in str(h.cell_value(7, 1)) or 'DEC' not in str(h.cell_value(7, 2)):
        raise ValueError('la hoja ha cambiado de formato')
    d = {}
    for i in range(8, h.nrows):
        f, a, b = (h.cell_value(i, k) for k in (0, 1, 2))
        if all(isinstance(v, float) for v in (f, a, b)) and a + b >= 1000:   # menos: relleno, no una sesión
            d[pd.Timestamp(xlrd.xldate_as_datetime(f, 0))] = a / (a + b)
    if not d: raise ValueError('la hoja no trae datos')
    return pd.Series(d).sort_index()


def continuar(media, r, sesiones):
    """Añade a la media guardada los días de r. Recalcula los que se repiten, por si los corrigen."""
    r = r[r.index.isin(sesiones)]           # fuera festivos
    if r.empty: return media
    previa = media[media.index < r.index[0]]
    hueco = previa.empty or ((sesiones > previa.index[-1]) & (sesiones < r.index[0])).any()
    m, out = (r.iloc[0] if hueco else previa.iloc[-1]), {}
    for t, v in r.items():
        m += ALFA * (v - m); out[t] = m
    nueva = pd.Series(out)
    if hueco:
        print('hueco en los datos: la media empieza de cero', file=sys.stderr)
        nueva = nueva.iloc[ARRANQUE:]
        previa = media[media.index < nueva.index[0]] if len(nueva) else media
    return pd.concat([previa, nueva])


def saltos(media):
    """Fechas de salto y sesiones desde el último día por debajo de 0,40 (None si no hay)."""
    out, ult, ant = [], None, None
    for i, (t, v) in enumerate(media.items()):
        if v < BAJO: ult = i
        if ant is not None and v > ALTO >= ant and ult is not None and i - ult <= PLAZO: out.append(t)
        ant = v
    return out, (None if ult is None else len(media) - 1 - ult)


def main():
    ses = pd.read_csv(os.path.join(RAIZ, 'datos', 'sp500_diario.csv'), parse_dates=['Date']).Date
    ses = pd.DatetimeIndex(ses)
    media = pd.read_csv(CSV, parse_dates=['Date']).set_index('Date')['Close']
    if '--sin-red' not in sys.argv:
        try:
            media = continuar(media, descargar(), ses).round(6)
            media.rename('Close').rename_axis('Date').to_csv(CSV, date_format='%Y-%m-%d')
        except Exception as e:  # noqa: BLE001
            print(f'ZBT: sin datos nuevos ({e})', file=sys.stderr)
    with open(os.path.join(RAIZ, 'docs', 'datos.json')) as fh: D = json.load(fh)
    S, desde = saltos(media)
    enc = [t for t in S if D['activo'] and t > pd.Timestamp(D['fecha_min'])]
    out = {'fecha': f'{media.index[-1]:%Y-%m-%d}', 'valor': round(float(media.iloc[-1]), 4),
           'sesiones_desde_bajo': desde, 'plazo': PLAZO, 'bajo': BAJO, 'alto': ALTO,
           'activo': D['activo'], 'salto': f'{enc[0]:%Y-%m-%d}' if enc else None}
    with open(os.path.join(RAIZ, 'docs', 'zbt.json'), 'w') as fh: json.dump(out, fh, separators=(',', ':'))
    print('ZBT', out)


if __name__ == '__main__':
    main()
