#!/usr/bin/env python3
"""Builds risk.json: where people report badly parked cars, plus what takes kerb space away:
bus stops, taxi ranks, rubbish bins and street markets.

Complaints come from BA Data, "Sistema Único de Atención Ciudadana" (the 147 / Boti reports),
one CSV per year: https://data.buenosaires.gob.ar/dataset/sistema-unico-atencion-ciudadana
Download the yearly CSVs and pass their paths:

    python3 scripts/build_risk.py suaci2025.csv suaci2026.csv

Only the count per 40 m cell leaves this script: no complaint id, time, channel or person data.
Bus stops, taxi ranks, bins and markets come live from the city GeoServer.
"""
import csv, json, math, re, sys, urllib.request, datetime, os

CELL = 40  # metres
# the map's own flat projection (index.html, toWorld): rows are stored in its metres so the page does no maths
MAP_LON0, MAP_LAT0, MAP_KY = -58.4437, -34.6189, 110540
MAP_KX = math.cos(math.radians(MAP_LAT0)) * 111320
KINDS = {'Vehículo mal estacionado': 0, 'Auto en depósito': 1}

# Gauss-Krüger Buenos Aires (the city's own grid): x/y in the complaint CSVs
A, F = 6378388.0, 1 / 297.0
E2 = 2 * F - F * F
EP2 = E2 / (1 - E2)
LAT0, LON0, FE, FN = math.radians(-34.6297166), math.radians(-58.4627), 100000.0, 100000.0

def merid(p):
    e4, e6 = E2 * E2, E2 ** 3
    return A * ((1 - E2/4 - 3*e4/64 - 5*e6/256) * p - (3*E2/8 + 3*e4/32 + 45*e6/1024) * math.sin(2*p)
                + (15*e4/256 + 45*e6/1024) * math.sin(4*p) - (35*e6/3072) * math.sin(6*p))

M0 = merid(LAT0)

def gkba_to_lonlat(x, y):
    m = M0 + (y - FN)
    mu = m / (A * (1 - E2/4 - 3*E2**2/64 - 5*E2**3/256))
    e1 = (1 - math.sqrt(1 - E2)) / (1 + math.sqrt(1 - E2))
    p1 = (mu + (3*e1/2 - 27*e1**3/32) * math.sin(2*mu) + (21*e1**2/16 - 55*e1**4/32) * math.sin(4*mu)
          + (151*e1**3/96) * math.sin(6*mu) + (1097*e1**4/512) * math.sin(8*mu))
    s, c, t = math.sin(p1), math.cos(p1), math.tan(p1)
    c1, t1 = EP2 * c * c, t * t
    n1 = A / math.sqrt(1 - E2 * s * s)
    r1 = A * (1 - E2) / (1 - E2 * s * s) ** 1.5
    d = (x - FE) / n1
    lat = p1 - (n1 * t / r1) * (d*d/2 - (5 + 3*t1 + 10*c1 - 4*c1*c1 - 9*EP2) * d**4/24
                                + (61 + 90*t1 + 298*c1 + 45*t1*t1 - 252*EP2 - 3*c1*c1) * d**6/720)
    lon = LON0 + (d - (1 + 2*t1 + c1) * d**3/6 + (5 - 2*c1 + 28*t1 - 3*c1*c1 + 8*EP2 + 24*t1*t1) * d**5/120) / c
    return to_wgs84(lat, lon)

# the grid sits on the old Campo Inchauspe datum: without this shift every point lands about 50 m off
def to_wgs84(lat, lon, dx=-148.0, dy=136.0, dz=90.0):
    n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
    X = n * math.cos(lat) * math.cos(lon) + dx
    Y = n * math.cos(lat) * math.sin(lon) + dy
    Z = n * (1 - E2) * math.sin(lat) + dz
    a, e2 = 6378137.0, 0.00669437999014
    p = math.hypot(X, Y); la = math.atan2(Z, p * (1 - e2))
    for _ in range(5):
        nn = a / math.sqrt(1 - e2 * math.sin(la) ** 2)
        la = math.atan2(Z + e2 * nn * math.sin(la), p)
    return math.degrees(math.atan2(Y, X)), math.degrees(la)

def cells(paths):
    grid, first, last = {}, '9999', '0000'
    for p in paths:
        with open(p, encoding='utf-8', errors='replace') as f:
            for row in csv.DictReader(f):
                k = KINDS.get(row['prestacion'])
                # 2026 names the grid columns x/y; 2025 calls the same grid values long/lat
                sx, sy = row.get('x') or row.get('long'), row.get('y') or row.get('lat')
                if k is None or not sx or not sy:
                    continue
                try:
                    x, y = float(sx), float(sy)
                except ValueError:
                    continue
                if not (85000 < x < 115000 and 85000 < y < 115000):
                    continue
                key = (int(x // CELL), int(y // CELL))
                v = grid.setdefault(key, [0, 0]); v[k] += 1
                d = row['fecha_ingreso'][:10]
                first, last = min(first, d), max(last, d)
    return grid, first, last

def features(name):
    url = ('https://geoserver.buenosaires.gob.ar/geoserver/ows?service=WFS&version=2.0.0&request=GetFeature'
           f'&typeName=catalogo_og_130:{name}&outputFormat=application/json&srsName=EPSG:4326')
    for attempt in range(4):  # the GeoServer stalls now and then
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                j = json.load(r)
            break
        except (TimeoutError, OSError):
            if attempt == 3:
                raise
    return [f for f in j['features'] if f.get('geometry')]

def ll(f):
    return round(f['geometry']['coordinates'][0], 6), round(f['geometry']['coordinates'][1], 6)

def wfs(name):
    return [[*ll(f), f['properties'].get('dir') or ''] for f in features(name)]

def world(f):
    lon, lat = ll(f)
    return [round((lon - MAP_LON0) * MAP_KX), round(-(lat - MAP_LAT0) * MAP_KY)]

def bins():
    # 32,000 bins: map metres and kind only (0 rubbish, 1 recycling), the address would triple the file
    return [world(f) + [0] for f in features('contenedores_negros')] + [world(f) + [1] for f in features('contenedores_verdes')]

DAYS = {'LUNES': 1, 'MARTES': 2, 'MIERCOLES': 3, 'MIÉRCOLES': 3, 'JUEVES': 4, 'VIERNES': 5, 'SABADO': 6, 'SÁBADO': 6, 'DOMINGO': 0}

def markets():
    # neighbourhood food markets: one row per day and place, with the hours they hold the street
    out = []
    for f in features('ferias_itinerantes_abastecimiento_barrial'):
        p = f['properties']
        hrs = re.findall(r'(\d{1,2})[:.](\d{2})', p.get('hor') or '')
        h0, h1 = (int(hrs[0][0]) + int(hrs[0][1]) / 60, int(hrs[1][0]) + int(hrs[1][1]) / 60) if len(hrs) >= 2 else (8, 14)
        out.append([*ll(f), DAYS.get((p.get('dia') or '').strip().upper(), -1), h0, h1, p.get('dir') or '', p.get('obs_dir') or ''])
    return out

def fairs():
    # craft and book fairs: places only, the layer has no days or hours
    return [[*ll(f), f['properties'].get('nam') or '', f['properties'].get('tip') or ''] for f in features('espacios_feriales')]

def main():
    grid, first, last = cells(sys.argv[1:])
    rows = []
    for (cx, cy), (bad, dep) in grid.items():
        if bad + dep < 2:  # one report in two years says little and doubles the file
            continue
        lon, lat = gkba_to_lonlat((cx + .5) * CELL, (cy + .5) * CELL)
        rows.append([round((lon - MAP_LON0) * MAP_KX), round(-(lat - MAP_LAT0) * MAP_KY), bad, dep])
    counts = sorted(r[2] for r in rows if r[2])
    q = lambda f: counts[min(len(counts) - 1, int(f * len(counts)))]
    out = {
        'fetched': datetime.date.today().isoformat(),
        'complaints': {
            'from': first, 'to': last, 'cell': CELL, 'coords': 'map metres (index.html toWorld)',
            'page': 'https://data.buenosaires.gob.ar/dataset/sistema-unico-atencion-ciudadana',
            'total': [sum(r[2] for r in rows), sum(r[3] for r in rows)],
            'q': [q(.5), q(.8), q(.95)],
            'rows': rows,
        },
        'bus': wfs('colectivos_caba_paradas'),
        'taxi': wfs('paradas_taxis'),
        'bins': bins(),
        'markets': markets(),
        'fairs': fairs(),
    }
    dst = os.path.join(os.path.dirname(__file__), '..', 'risk.json')
    with open(dst, 'w') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print(len(rows), 'cells', out['complaints']['total'], 'q', out['complaints']['q'], first, last,
          len(out['bus']), 'bus', len(out['taxi']), 'taxi', len(out['bins']), 'bins', len(out['markets']), 'markets',
          len(out['fairs']), 'fairs', os.path.getsize(dst) // 1024, 'KB')

if __name__ == '__main__':
    main()
