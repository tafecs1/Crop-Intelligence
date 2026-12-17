"""v5.7.1 probe – can GitHub reach the no-quota satellite data services, how fast, and with what limits?

Nothing here touches the Sheet, Earth Engine or Gemini. It prints a report and saves data/probe/report.json, used to size
the v5.8.0 NASA MODIS/VIIRS step (how many tehsils per day, how many days for the 24-month history).

Services checked:
  * NASA ORNL DAAC MODIS/VIIRS Land Product Subsets REST API (https://modis.ornl.gov/rst/api/v1/…)
      /products, /{product}/bands, /{product}/dates, /{product}/subset (max 10 dates per request)
  * ISRO VEDAS (SAC) vegetation monitoring pages
  * IndiaAI AIKosh district NDVI dataset page
"""
import json, math, os, statistics, time
from concurrent.futures import ThreadPoolExecutor

UA = {'User-Agent': 'CropIntel pipeline (research use; GitHub Actions)', 'Accept': 'application/json'}
ORNL = 'https://modis.ornl.gov/rst/api/v1'
# Products we may use: vegetation indices (NDVI, EVI) and surface reflectance (for NDWI, NDMI); VIIRS = MODIS successor
CANDIDATES = {
    'MOD13Q1': 'Terra MODIS vegetation indices 250 m, 16-day',
    'MYD13Q1': 'Aqua MODIS vegetation indices 250 m, 16-day (8 days offset from Terra)',
    'MOD09A1': 'Terra MODIS surface reflectance 500 m, 8-day (NDWI, NDMI)',
    'VNP13A1': 'VIIRS vegetation indices 500 m, 16-day (backup when MODIS ends)',
    'VNP09H1': 'VIIRS surface reflectance 500 m, 8-day (backup)',
}
# Fixed farmland test spots across India (no dependency on repo data): (name, lat, lon)
SPOTS = [('Vaishali BR', 25.80, 85.25), ('Ludhiana PB', 30.85, 75.85), ('Thanjavur TN', 10.75, 79.15),
         ('Vidisha MP', 23.55, 77.85), ('Guntur AP', 16.25, 80.35), ('Nashik MH', 20.05, 73.95),
         ('Bardhaman WB', 23.20, 87.85), ('Hisar HR', 29.15, 75.70), ('Rajkot GJ', 22.25, 70.85),
         ('Belagavi KA', 15.90, 74.60), ('Kurukshetra HR', 29.95, 76.85), ('Nalgonda TS', 17.05, 79.25),
         ('Bareilly UP', 28.35, 79.45), ('Sri Ganganagar RJ', 29.90, 73.90), ('Cuttack OD', 20.45, 85.85),
         ('Nagaon AS', 26.35, 92.70), ('Raipur CG', 21.30, 81.65), ('Dharwad KA', 15.45, 75.00),
         ('Jalgaon MH', 21.00, 75.55), ('Muzaffarnagar UP', 29.45, 77.70)]
VEDAS = ['https://vedas.sac.gov.in/', 'https://vedas.sac.gov.in/vegetation-monitoring/index.html']
AIKOSH = ['https://aikosh.indiaai.gov.in/home/datasets/details/getndvi_i17_get_data_1.html']
TEHSILS = 6242          # tehsils with cropland in the index tabs
HISTORY_MONTHS = 24


def _call(get, url, params=None, timeout=60):
    t = time.time()
    try:
        r = get(url, params=params, headers=UA, timeout=timeout)
        out = {'status': r.status_code, 'secs': round(time.time() - t, 2), 'bytes': len(r.content)}
        try:
            out['_json'] = r.json()
        except Exception:
            out['_text'] = r.text[:300]
        for h in ('Retry-After', 'X-RateLimit-Limit', 'X-RateLimit-Remaining'):
            if h in r.headers:
                out[h] = r.headers[h]
        return out
    except Exception as e:
        return {'status': 'error', 'secs': round(time.time() - t, 2), 'error': f'{type(e).__name__}: {str(e)[:150]}'}


def _clean(d):
    return {k: v for k, v in d.items() if not k.startswith('_')}


def products(get):
    r = _call(get, f'{ORNL}/products')
    names = []
    if isinstance(r.get('_json'), dict):
        names = [p.get('product') for p in r['_json'].get('products', []) if isinstance(p, dict)]
    return {**_clean(r), 'n_products': len(names), 'available': {p: (p in names) for p in CANDIDATES}}


def bands(get, product):
    r = _call(get, f'{ORNL}/{product}/bands')
    b = []
    if isinstance(r.get('_json'), dict):
        b = [x.get('band') for x in r['_json'].get('bands', []) if isinstance(x, dict)]
    return {**_clean(r), 'bands': b}


def dates(get, product, lat, lon):
    r = _call(get, f'{ORNL}/{product}/dates', {'latitude': lat, 'longitude': lon})
    d = []
    if isinstance(r.get('_json'), dict):
        d = [x.get('modis_date') for x in r['_json'].get('dates', []) if isinstance(x, dict)]
    return {**_clean(r), 'n_dates': len(d), 'first': d[0] if d else None, 'last': d[-1] if d else None, '_dates': d}


def subset(get, product, lat, lon, start, end, band=None, km=1):
    p = {'latitude': lat, 'longitude': lon, 'startDate': start, 'endDate': end, 'kmAboveBelow': km, 'kmLeftRight': km}
    if band:
        p['band'] = band
    r = _call(get, f'{ORNL}/{product}/subset', p, timeout=120)
    j = r.get('_json') if isinstance(r.get('_json'), dict) else {}
    sub = j.get('subset', []) if isinstance(j.get('subset'), list) else []
    got_bands = sorted({s.get('band') for s in sub if isinstance(s, dict)} - {None})
    got_dates = sorted({s.get('calendar_date') or s.get('modis_date') for s in sub if isinstance(s, dict)} - {None})
    px = len(sub[0].get('data', [])) if sub and isinstance(sub[0], dict) else 0
    return {**_clean(r), 'keys': sorted(j)[:20], 'n_records': len(sub), 'bands_returned': got_bands,
            'dates_returned': got_dates, 'pixels_per_record': px, 'scale': j.get('scale'),
            'example_values': (sub[0].get('data', [])[:5] if sub and isinstance(sub[0], dict) else [])}


def _last10(ds):
    return (ds[-10], ds[-1]) if len(ds) >= 10 else ((ds[0], ds[-1]) if ds else (None, None))


def speed_test(get, product, start, end, band, workers):
    """One subset call per test spot; returns timing and error counts."""
    def one(s):
        return subset(get, product, s[1], s[2], start, end, band=band)
    t = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(one, SPOTS))
    wall = time.time() - t
    ok = [r for r in res if r.get('status') == 200 and r.get('n_records')]
    secs = [r['secs'] for r in res if isinstance(r.get('secs'), (int, float))]
    codes = {}
    for r in res:
        codes[str(r.get('status'))] = codes.get(str(r.get('status')), 0) + 1
    return {'workers': workers, 'calls': len(res), 'ok': len(ok), 'status_counts': codes,
            'median_secs': round(statistics.median(secs), 2) if secs else None, 'max_secs': max(secs) if secs else None,
            'wall_secs': round(wall, 1), 'calls_per_min': round(len(res) / wall * 60, 1) if wall else None,
            'retry_after': sorted({r['Retry-After'] for r in res if 'Retry-After' in r})}


def estimate(calls_per_min, all_bands_in_one_call, n_vi_bands=3, n_sr_bands=4, minutes_per_day=240):
    """Calls and days for the 24-month history of all tehsils (MOD13Q1 16-day + MOD09A1 8-day)."""
    if not calls_per_min:
        return None
    vi_dates, sr_dates = math.ceil(HISTORY_MONTHS * 30.4 / 16), math.ceil(HISTORY_MONTHS * 30.4 / 8)
    vi_calls = math.ceil(vi_dates / 10) * (1 if all_bands_in_one_call else n_vi_bands)
    sr_calls = math.ceil(sr_dates / 10) * (1 if all_bands_in_one_call else n_sr_bands)
    per_tehsil = vi_calls + sr_calls
    total = per_tehsil * TEHSILS
    per_day = calls_per_min * minutes_per_day
    upkeep = (1 * (1 if all_bands_in_one_call else n_vi_bands) / 16 + 1 * (1 if all_bands_in_one_call else n_sr_bands) / 8) * TEHSILS
    return {'calls_per_tehsil_history': per_tehsil, 'total_history_calls': total,
            'calls_per_day_at_4h': int(per_day), 'days_for_history': round(total / per_day, 1),
            'upkeep_calls_per_day': int(upkeep), 'upkeep_minutes_per_day': round(upkeep / calls_per_min, 1)}


def page(get, url):
    t = time.time()
    try:
        r = get(url, headers={'User-Agent': UA['User-Agent']}, timeout=45)
        body = r.text[:20000].lower()
        return {'url': url, 'status': r.status_code, 'secs': round(time.time() - t, 1), 'bytes': len(r.content),
                'type': r.headers.get('content-type', '')[:40],
                'mentions': [w for w in ('ndvi', 'api', 'json', 'district', 'download', 'login') if w in body]}
    except Exception as e:
        return {'url': url, 'status': 'error', 'error': f'{type(e).__name__}: {str(e)[:150]}'}


def run(get, out_dir, sleep=time.sleep):
    rep = {'when_utc': time.strftime('%Y-%m-%d %H:%M'), 'ornl': {}, 'vedas': [], 'aikosh': []}
    o = rep['ornl']
    o['products'] = products(get)
    lat, lon = SPOTS[0][1], SPOTS[0][2]
    for prod in CANDIDATES:
        b = bands(get, prod)
        d = dates(get, prod, lat, lon)
        ds = d.pop('_dates')
        start, end = _last10(ds)
        info = {'about': CANDIDATES[prod], 'bands': b, 'dates': d}
        if start:
            info['subset_all_bands'] = subset(get, prod, lat, lon, start, end)               # no band → all bands?
            if b.get('bands'):
                info['subset_one_band'] = subset(get, prod, lat, lon, start, end, band=b['bands'][0])
            info['_window'] = (start, end, b.get('bands', [None])[0])
        o[prod] = info
        sleep(1)
    main = next((p for p in ('MOD13Q1', 'VNP13A1') if o.get(p, {}).get('_window')), None)
    if main:
        start, end, band0 = o[main]['_window']
        all_in_one = len(o[main].get('subset_all_bands', {}).get('bands_returned', [])) > 1
        o['speed_sequential'] = speed_test(get, main, start, end, None if all_in_one else band0, workers=1)
        sleep(5)
        o['speed_parallel_4'] = speed_test(get, main, start, end, None if all_in_one else band0, workers=4)
        best = max((o['speed_sequential'], o['speed_parallel_4']),
                   key=lambda s: (s['ok'] == s['calls'], s['calls_per_min'] or 0))
        o['estimate'] = {'product': main, 'all_bands_in_one_call': all_in_one, 'based_on_workers': best['workers'],
                         **(estimate(best['calls_per_min'], all_in_one) or {})}
    for p in o.values():
        if isinstance(p, dict):
            p.pop('_window', None)
    rep['vedas'] = [page(get, u) for u in VEDAS]
    rep['aikosh'] = [page(get, u) for u in AIKOSH]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'report.json'), 'w') as f:
        json.dump(rep, f, indent=1, default=str)
    return rep
