#!/usr/bin/env python3
"""Builds places.json: where to leave the car when the kerb is full, plus motorbike bays and chargers.

Best effort on purpose: a place in two sources counts once, a place in one source still shows.

- Garages and car parks: OpenStreetMap (amenity=parking, not private, not on the street) and the
  city's register of commercial garages (BA Data, 2019). A city garage within 40 m of an OSM one is dropped.
- Motorbike parking: OpenStreetMap plus the city's three motorbike datasets (2019).
- Chargers: OpenStreetMap (amenity=charging_station).

Garage points sit on the kerb, by the way in: a garage drawn in the middle of the block says nothing
about which street to drive down. In order of trust:
  0. an OSM parking_entrance on or next to the car park,
  1. the address: the closest point of that street's kerb to the car park's outline (or the parcel),
  2. no address: the point of the outline closest to any kerb,
  3. nothing within reach: left where the source put it.
Reads kerbs.json, so run it after the kerbs are built.

    python3 scripts/build_places.py
"""
import csv, io, json, math, os, re, datetime, unicodedata, urllib.request, urllib.parse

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
 nwr["amenity"="charging_station"]({s},{w},{n},{e});
nwr["amenity"="parking_entrance"]({s},{w},{n},{e}););
out tags geom;"""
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

# kerbs.json: one row per kerb, coordinates as lon/lat x 1e5, first absolute and then deltas
class Kerbs:
    CELL = 60

    def __init__(self, path):
        j = json.load(open(path))
        self.names = [words(n) for n in j['streets']]
        self.segs, self.grid = [], {}
        for r in j['rows']:
            f, pts, lx, ly = r[7], [], 0, 0
            for q in range(0, len(f), 2):
                lx, ly = (f[0], f[1]) if q == 0 else (lx + f[q], ly + f[q + 1])
                pts.append(world_f(lx / 1e5, ly / 1e5))
            for a, b in zip(pts, pts[1:]):
                k = len(self.segs); self.segs.append((a, b, r[0]))
                for gx in range(int(min(a[0], b[0]) // self.CELL), int(max(a[0], b[0]) // self.CELL) + 1):
                    for gy in range(int(min(a[1], b[1]) // self.CELL), int(max(a[1], b[1]) // self.CELL) + 1):
                        self.grid.setdefault((gx, gy), []).append(k)

    def streets_named(self, name):
        # "Concepción Arenal" and "ARENAL, CONCEPCION", "Av. Santa Fe" and "SANTA FE AV.": the same words
        w = words(name)
        if not w:
            return set()
        return {i for i, n in enumerate(self.names) if n and (n <= w or w <= n)}

    def nearest(self, x, y, reach, streets=None):
        best = None
        for gx in range(int((x - reach) // self.CELL), int((x + reach) // self.CELL) + 1):
            for gy in range(int((y - reach) // self.CELL), int((y + reach) // self.CELL) + 1):
                for k in self.grid.get((gx, gy), ()):
                    a, b, st = self.segs[k]
                    if streets is not None and st not in streets:
                        continue
                    px, py = closest_on(a, b, x, y)
                    d = math.hypot(px - x, py - y)
                    if d <= reach and (best is None or d < best[0]):
                        best = (d, px, py)
        return best

STOP = {'AV', 'AVENIDA', 'CALLE', 'PJE', 'PASAJE', 'GRAL', 'GENERAL', 'DR', 'DOCTOR', 'PRES', 'PRESIDENTE', 'TTE', 'TENIENTE',
        'CNEL', 'CORONEL', 'ING', 'INGENIERO', 'DE', 'DEL', 'LA', 'LAS', 'LOS', 'EL', 'Y', 'BLVD', 'BOULEVARD', 'STA', 'SAN'}

def words(t):
    t = unicodedata.normalize('NFD', t or '').encode('ascii', 'ignore').decode().upper()
    return frozenset(w for w in re.split(r'[^A-Z0-9]+', t) if w and w not in STOP)

def world_f(lon, lat):
    return ((lon - MAP_LON0) * MAP_KX, -(lat - MAP_LAT0) * MAP_KY)

def closest_on(a, b, x, y):
    dx, dy = b[0] - a[0], b[1] - a[1]; L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / L))
    return a[0] + t * dx, a[1] + t * dy

def outline(el):
    """The car park's shape in map metres: its outline every ~5 m, or the single point."""
    if el['type'] == 'node':
        return [world_f(el['lon'], el['lat'])]
    rings = [el.get('geometry') or []] if el['type'] == 'way' else [m.get('geometry') or [] for m in el.get('members', []) if m.get('role') != 'inner']
    pts = []
    for ring in rings:
        ring = [world_f(g['lon'], g['lat']) for g in ring if g]
        for a, b in zip(ring, ring[1:]):
            n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) // 5))
            pts += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    return pts

def centre(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)

SIDEWALK = 5  # metres from the kerb line towards the building: the icon sits on the pavement, not on the kerb colour

def place(K, pts, street, entrances=()):
    """Where the way in is. Returns x, y and how it was found (0 entrance, 1 address, 2 nearest street, 3 not moved)."""
    cx, cy = centre(pts)
    found, how = None, 3
    for ex, ey in entrances:
        hit = K.nearest(ex, ey, 30)
        if hit:
            found, how, ref = hit, 0, (ex, ey); break
    if not found:
        named = K.streets_named(street) if street else set()
        for streets, reach, h in ((named, 150, 1), (None, 120, 2)):
            if streets == set():
                continue
            for px, py in pts:
                hit = K.nearest(px, py, reach, streets)
                if hit and (not found or hit[0] < found[0]):
                    found, ref = hit, (px, py)
            if found:
                how = h; break
    if not found:
        return round(cx), round(cy), 3
    _, kx, ky = found
    # step back from the kerb towards the car park, so the icon lands on the pavement in front of it
    vx, vy = ref[0] - kx, ref[1] - ky
    if abs(vx) + abs(vy) < 1:
        vx, vy = cx - kx, cy - ky
    d = math.hypot(vx, vy) or 1
    s = min(SIDEWALK, d)
    return round(kx + vx / d * s), round(ky + vy / d * s), how

def main():
    els = overpass()
    K = Kerbs(os.path.join(os.path.dirname(__file__), '..', 'kerbs.json'))
    entr = [world_f(e['lon'], e['lat']) for e in els if e.get('tags', {}).get('amenity') == 'parking_entrance' and 'lon' in e]
    egrid = {}
    for e in entr:
        egrid.setdefault((int(e[0] // 50), int(e[1] // 50)), []).append(e)
    def entrances_for(pts):
        # entrances on the outline or within 15 m of it (or 40 m of a car park mapped as a single point)
        reach = 40 if len(pts) == 1 else 15
        out = set()
        for px, py in pts:
            for gx in range(int(px // 50) - 1, int(px // 50) + 2):
                for gy in range(int(py // 50) - 1, int(py // 50) + 2):
                    for e in egrid.get((gx, gy), ()):
                        if math.hypot(e[0] - px, e[1] - py) <= reach:
                            out.add(e)
        return sorted(out)
    garages, moto, ev = [], [], []
    for el in els:
        t = el.get('tags', {})
        if 'lon' in el:
            lon, lat = el['lon'], el['lat']
        elif el.get('bounds'):
            b = el['bounds']; lon, lat = (b['minlon'] + b['maxlon']) / 2, (b['minlat'] + b['maxlat']) / 2
        else:
            continue
        if not inside(lon, lat):
            continue
        a = t.get('amenity')
        if a == 'parking':
            if t.get('access') in ('private', 'no', 'customers', 'permit', 'delivery'):
                continue
            if t.get('parking') in ('street_side', 'lane', 'on_street', 'layby'):
                continue  # that is the kerb itself, already on the map
            fee = {'yes': 1, 'no': 0}.get(t.get('fee'), -1)
            pts = outline(el) or [world_f(lon, lat)]
            x, y, how = place(K, pts, t.get('addr:street'), entrances_for(pts))
            garages.append([x, y, KIND.get(t.get('parking'), 0), t.get('name') or t.get('operator') or '',
                            addr(t), fee, t.get('opening_hours') or '', 'osm', how, *map(round, centre(pts))])
        elif a == 'motorcycle_parking':
            moto.append(world(lon, lat) + [t.get('name') or '', addr(t), 'osm'])
        elif a == 'charging_station':
            ev.append(world(lon, lat) + [t.get('name') or t.get('operator') or t.get('brand') or '', addr(t),
                                         t.get('opening_hours') or '', t.get('access') or ''])
    osm_g = len(garages)

    # city garages, unless OSM already has one within 40 m
    grid = {}
    for g in garages:
        grid.setdefault((g[9] // 40, g[10] // 40), []).append(g)
    def near(x, y, r=40):
        for gx in range(x // 40 - 1, x // 40 + 2):
            for gy in range(y // 40 - 1, y // 40 + 2):
                for g in grid.get((gx, gy), []):
                    if math.hypot(g[9] - x, g[10] - y) <= r:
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
        px, py, how = place(K, [world_f(lon, lat)], r.get('calle_nombre'))
        garages.append([px, py, 0, title(r.get('nombre')), f"{title(r.get('calle_nombre'))} {r.get('calle_altura') or ''}".strip(), 1, '', 'city', how])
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
        'garages': [g[:9] for g in garages],
        # x, y, name, address, source
        'moto': moto,
        # x, y, name, address, hours, access
        'ev': ev,
    }
    dst = os.path.join(os.path.dirname(__file__), '..', 'places.json')
    with open(dst, 'w') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print('placed by', {h: sum(1 for g in garages if g[8] == h) for h in range(4)}, '(0 entrance, 1 address, 2 nearest street, 3 not moved)')
    print(len(garages), 'garages', f'({osm_g} osm, {city_g} city)', len(moto), 'moto', f'({city_m} city)', len(ev), 'ev',
          os.path.getsize(dst) // 1024, 'KB')

if __name__ == '__main__':
    main()
