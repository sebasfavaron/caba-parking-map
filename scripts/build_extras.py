"""Build extras.json: traffic cameras and loading bays from BA Data, with the date of each file.

Run: python3 scripts/build_extras.py   (writes extras.json next to index.html)
"""
import csv, io, json, urllib.request, datetime

CKAN = 'https://data.buenosaires.gob.ar/api/3/action/package_show?id='
get = lambda u: urllib.request.urlopen(u, timeout=60).read()

def dataset(pid, fmt):
    r = json.loads(get(CKAN + pid))['result']
    res = next(x for x in r['resources'] if x['format'].upper() == fmt)
    date = (res.get('last_modified') or res.get('created'))[:10]
    return res['url'], date, 'https://data.buenosaires.gob.ar/dataset/' + pid

cam_url, cam_date, cam_page = dataset('camaras-fijas-control-vehicular', 'CSV')
rows = csv.DictReader(io.StringIO(get(cam_url).decode('utf-8-sig')), delimiter=';')
types = ['Analítica de video', 'Cinemómetro', 'Control de pesados']
cams = []
for x in rows:
    t = x['tipo_de_fiscalizador'].strip()
    if t not in types: types.append(t)
    cams.append([round(float(x['longitud'].replace(',', '.')), 6), round(float(x['latitud'].replace(',', '.')), 6),
                 types.index(t), x['ubicación'].strip()])

bay_url, bay_date, bay_page = dataset('cajones-para-carga-descarga', 'GEOJSON')
bays = []
for f in json.loads(get(bay_url))['features']:
    lon, lat = f['geometry']['coordinates'][:2]
    bays.append([round(lon, 6), round(lat, 6), (f['properties'].get('DIRECCION') or '').strip()])

out = {
    'fetched': datetime.date.today().isoformat(),
    'cams': {'date': cam_date, 'page': cam_page, 'types': types, 'rows': cams},
    'bays': {'date': bay_date, 'page': bay_page, 'rows': bays},
}
json.dump(out, open('extras.json', 'w'), ensure_ascii=False, separators=(',', ':'))
print(len(cams), 'cameras', cam_date, '|', len(bays), 'bays', bay_date)
