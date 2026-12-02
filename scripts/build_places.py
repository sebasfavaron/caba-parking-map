#!/usr/bin/env python3
"""Builds places.json: where to leave the car when the kerb is full, plus motorbike bays and chargers.

Best effort on purpose: a place in two sources counts once, a place in one source still shows.

- Garages and car parks: OpenStreetMap (amenity=parking, not private, not on the street) and the
  city's register of commercial garages (BA Data, 2019). A city garage within 40 m of an OSM one is dropped.
- Motorbike parking: OpenStreetMap plus the city's three motorbike datasets (2019).
- Chargers: OpenStreetMap (amenity=charging_station).

    python3 scripts/build_places.py
"""
import csv, io, json, math, os, datetime, urllib.request, urllib.parse

MAP_LON0, MAP_LAT0, MAP_KY = -58.4437, -34.6189, 110540
MAP_KX = math.cos(math.radians(MAP_LAT0)) * 111320
BBOX = (-34.706, -58.532, -34.527, -58.335)  # south, west, north, east
UA = {'User-Agent': 'caba-parking-map/1.0 (+https://mapa.ballbox.app)'}
OVERPASS = [  # the main server answers 502 often; any mirror returns the same data
    'https://overpass-api.de/api/interpreter',
    'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
    'https://overpass.kumi.systems/api/interpreter',
    'https://overpass.private.coffee/api/interpreter',
]
CDN = 'https://cdn.buenosaires.gob.ar/datosabiertos/datasets/'
CITY = {
    'garages': CDN + 'transporte-y-obras-publicas/garajes-comerciales/garajes-comerciales.csv',
    'moto_private': CDN + 'transporte-y-obras-publicas/estacionamientos-motos/estacionamientos-de-motos-privado.csv',
    'moto_public': CDN + 'transporte-y-obras-publicas/estacionamientos-motos/estacionamientos-de-motos-publico.csv',
    'moto_bays': CDN + 'cajones-para-estacionamiento-de-motos/cajones-para-estacionamiento-de-motos.csv',
}
# garage kinds, as the page draws them
KIND = {'surface': 1, 'multi-storey': 2, 'underground': 3, 'rooftop': 2}

def get(url, data=None, timeout=180):
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def overpass():
    s, w, n, e = BBOX
    q = f"""[out:json][timeout:170];
(nwr["amenity"="parking"]({s},{w},{n},{e});
 nwr["amenity"="motorcycle_parking"]({s},{w},{n},{e});
 nwr["amenity"="charging_station"]({s},{w},{n},{e}););
out center tags;"""
    last = None
    for url in OVERPASS:
        try:
            j = json.loads(get(url, urllib.parse.urlencode({'data': q}).encode()))
            if j.get('elements'):
                return j['elements']
        except Exception as err:  # try the next mirror
            last = err
    raise RuntimeError(f'every Overpass server failed: {last}')

def csv_rows(url):
    return list(csv.DictReader(io.StringIO(get(url, timeout=120).decode('utf-8-sig', errors='replace'))))

def world(lon, lat):
    return [round((lon - MAP_LON0) * MAP_KX), round(-(lat - MAP_LAT0) * MAP_KY)]

def inside(lon, lat):
    s, w, n, e = BBOX
    return s <= lat <= n and w <= lon <= e

def addr(t):
    street, num = t.get('addr:street') or '', t.get('addr:housenumber') or ''
    return f'{street} {num}'.strip()

def title(s):
    # city rows are "ARENAL, CONCEPCION": first name first, in normal case
    s = (s or '').strip()
    if ', ' in s:
        a, b = s.split(', ', 1); s = f'{b} {a}'
    return ' '.join(w if w.isupper() and len(w) <= 3 and w not in ('DE', 'LA', 'EL', 'DEL', 'LOS', 'LAS', 'Y') else w.capitalize() for w in s.split())

def main():
    els = overpass()
    garages, moto, ev = [], [], []
    for el in els:
        t = el.get('tags', {})
        lon, lat = (el['lon'], el['lat']) if 'lon' in el else (el['center']['lon'], el['center']['lat'])
        if not inside(lon, lat):
            continue
        a = t.get('amenity')
        if a == 'parking':
            if t.get('access') in ('private', 'no', 'customers', 'permit', 'delivery'):
                continue
            if t.get('parking') in ('street_side', 'lane', 'on_street', 'layby'):
                continue  # that is the kerb itself, already on the map
            fee = {'yes': 1, 'no': 0}.get(t.get('fee'), -1)
            garages.append(world(lon, lat) + [KIND.get(t.get('parking'), 0), t.get('name') or t.get('operator') or '',
                                              addr(t), fee, t.get('opening_hours') or '', 'osm'])
        elif a == 'motorcycle_parking':
            moto.append(world(lon, lat) + [t.get('name') or '', addr(t), 'osm'])
        elif a == 'charging_station':
            ev.append(world(lon, lat) + [t.get('name') or t.get('operator') or t.get('brand') or '', addr(t),
                                         t.get('opening_hours') or '', t.get('access') or ''])
    osm_g = len(garages)

    # city garages, unless OSM already has one within 40 m
    grid = {}
    for g in garages:
        grid.setdefault((g[0] // 40, g[1] // 40), []).append(g)
    def near(x, y, r=40):
        for gx in range(x // 40 - 1, x // 40 + 2):
            for gy in range(y // 40 - 1, y // 40 + 2):
                for g in grid.get((gx, gy), []):
                    if math.hypot(g[0] - x, g[1] - y) <= r:
                        return True
        return False
    city_g = 0
    for r in csv_rows(CITY['garages']):
        if (r.get('tipo2_16') or '').strip().upper() == 'CERRADO':
            continue
        try:
            lon, lat = float(r['long']), float(r['lat'])
        except (KeyError, ValueError):
            continue
        if not inside(lon, lat):
            continue
        x, y = world(lon, lat)
        if near(x, y):
            continue
        garages.append([x, y, 0, title(r.get('nombre')), f"{title(r.get('calle_nombre'))} {r.get('calle_altura') or ''}".strip(), 1, '', 'city'])
        city_g += 1

    city_m = 0
    for key in ('moto_private', 'moto_public', 'moto_bays'):
        for r in csv_rows(CITY[key]):
            try:
                lon, lat = float(r['long']), float(r['lat'])
            except (KeyError, ValueError):
                continue
            if not inside(lon, lat):
                continue
            where = f"{title(r.get('calle'))} {r.get('altura') or ''}".strip() if r.get('altura') else (r.get('dom_norma') or r.get('calle') or '')
            label = {'moto_private': 'Estacionamiento privado para motos', 'moto_public': 'Estacionamiento público para motos',
                     'moto_bays': 'Cajón para motos'}[key]
            moto.append(world(lon, lat) + [label, title(where) if where.isupper() else where, 'city'])
            city_m += 1

    out = {
        'fetched': datetime.date.today().isoformat(),
        'coords': 'map metres (index.html toWorld)',
        'sources': {
            'osm': 'https://www.openstreetmap.org/copyright',
            'garages': 'https://data.buenosaires.gob.ar/dataset/garajes-comerciales',
            'moto': 'https://data.buenosaires.gob.ar/dataset/estacionamientos-motos',
            'cityYear': '2019',
        },
        # x, y, kind (0 unknown, 1 open air, 2 building, 3 underground), name, address, fee (1 yes, 0 no, -1 unknown), hours, source
        'garages': garages,
        # x, y, name, address, source
        'moto': moto,
        # x, y, name, address, hours, access
        'ev': ev,
    }
    dst = os.path.join(os.path.dirname(__file__), '..', 'places.json')
    with open(dst, 'w') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print(len(garages), 'garages', f'({osm_g} osm, {city_g} city)', len(moto), 'moto', f'({city_m} city)', len(ev), 'ev',
          os.path.getsize(dst) // 1024, 'KB')

if __name__ == '__main__':
    main()
