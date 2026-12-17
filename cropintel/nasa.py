"""v5.8.0 – NASA MODIS / VIIRS vegetation readings per tehsil, no Earth Engine quota (ORNL DAAC TESViS REST service).

What is measured (computed here from the products' own surface reflectance, after their own cloud / quality flags):
  VI product   MOD13Q1 (Terra MODIS, 250 m, 16-day) → NDVI, EVI, SAVI
               backups when it stops delivering: MYD13Q1 (Aqua MODIS 250 m), then VNP13A1 (VIIRS 500 m)
  water prod.  VNP13A1 (VIIRS, 500 m, 16-day; has green and SWIR1 bands) → NDWI, NDMI, BSI (+ NDVI, EVI)
  NDRE needs a red-edge band (Sentinel-2 only) and radar needs Sentinel-1 – neither exists here.

Where: a 4 × 4 km window around the tehsil's reference point (tehsil_master lat/lon). Inside it only crop-like pixels count:
pixels whose own 24-month greenness rises and falls like a crop (max NDVI ≥ 0.40, seasonal swing p90 − p10 ≥ 0.20, median
< 0.75 so evergreen forest is left out). The pixel list is fixed per tehsil after its history is read. When no pixel looks
crop-like, all land pixels are used and the row says so.

Each composite is stored once (data/nasa/<product>/<YYYY-MM>.csv.gz, one row per tehsil × composite date), so the daily run
only fetches what is new. History (24 months) is filled round-robin within a time budget; the service's own speed and any
'too many requests' answers decide how much is done per run. Nothing here can fail the daily run.
"""
import datetime as dt, glob, gzip, hashlib, json, math, os, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd
from . import config

API = 'https://modis.ornl.gov/rst/api/v1'
UA = {'User-Agent': 'CropIntel pipeline (research use; GitHub Actions)', 'Accept': 'application/json'}
KM = 2                         # window = ±2 km around the tehsil reference point
REFL_SCALE = 1e-4              # surface reflectance scale of MOD13Q1 / MYD13Q1 / VNP13A1
ROLES = {'red': 'red_reflectance', 'nir': 'nir_reflectance', 'blue': 'blue_reflectance', 'green': 'green_reflectance',
         'swir1': 'swir1_reflectance', 'rel': 'pixel_reliability'}
PRODUCTS = {   # roles to fetch, accepted pixel-reliability values, label
    'MOD13Q1': {'roles': ['red', 'nir', 'blue', 'rel'], 'ok_rel': {0, 1}, 'label': 'NASA MODIS Terra 250 m', 'res': 250},
    'MYD13Q1': {'roles': ['red', 'nir', 'blue', 'rel'], 'ok_rel': {0, 1}, 'label': 'NASA MODIS Aqua 250 m', 'res': 250},
    'VNP13A1': {'roles': ['red', 'nir', 'blue', 'green', 'swir1', 'rel'], 'ok_rel': {0, 1, 2, 3}, 'label': 'NASA VIIRS 500 m',
                'res': 500},
}
VI_ORDER = ['MOD13Q1', 'MYD13Q1', 'VNP13A1']      # first fresh one supplies NDVI / EVI / SAVI
WATER = 'VNP13A1'                                  # supplies NDWI / NDMI / BSI
FRESH_DAYS = 48                                    # a product whose newest composite is older than this is treated as ended
INDEX_COLS = ['NDVI', 'EVI', 'SAVI', 'NDWI', 'NDMI', 'BSI']
CROP_RULE = 'crop-like pixels (max NDVI ≥ 0.40, seasonal swing ≥ 0.20, median < 0.75)'


def root():
    return os.path.join(config.DATA_DIR, 'nasa')


# ------------------------------------------------------------------ index maths (pure, tested)
def indices(b):
    """b: {role: float array of reflectance (0–1)} → {index: array}; NaN where a needed band is missing."""
    nan = lambda: np.full(len(next(iter(b.values()))), np.nan)
    r, n, bl, g, s = (b.get(k) for k in ('red', 'nir', 'blue', 'green', 'swir1'))
    with np.errstate(divide='ignore', invalid='ignore'):
        out = {'NDVI': (n - r) / (n + r) if r is not None and n is not None else nan(),
               'EVI': 2.5 * (n - r) / (n + 6 * r - 7.5 * bl + 1) if bl is not None and r is not None else nan(),
               'SAVI': 1.5 * (n - r) / (n + r + 0.5) if r is not None and n is not None else nan(),
               'NDWI': (g - n) / (g + n) if g is not None and n is not None else nan(),
               'NDMI': (n - s) / (n + s) if s is not None and n is not None else nan(),
               'BSI': ((s + r) - (n + bl)) / ((s + r) + (n + bl)) if s is not None and bl is not None else nan()}
    for k, v in out.items():
        v[~np.isfinite(v)] = np.nan
        if k == 'EVI':
            v[(v < -1) | (v > 1)] = np.nan
    return out


def crop_pixels(ndvi):
    """ndvi: dates × pixels array (NaN = not usable) → (pixel index list, basis text)."""
    good = np.sum(~np.isnan(ndvi), axis=0)
    with np.errstate(all='ignore'):
        mx, md = np.nanmax(ndvi, axis=0), np.nanmedian(ndvi, axis=0)
        sw = np.nanpercentile(ndvi, 90, axis=0) - np.nanpercentile(ndvi, 10, axis=0)
    land = good >= 6
    crop = land & (mx >= 0.40) & (sw >= 0.20) & (md < 0.75)
    if crop.sum() >= 3:
        return [int(i) for i in np.flatnonzero(crop)], CROP_RULE
    if land.sum():
        return [int(i) for i in np.flatnonzero(land)], 'no crop-like pixel in the 4 × 4 km window – all land pixels used'
    return [], 'no usable pixel (cloud / water) in the 4 × 4 km window'


# ------------------------------------------------------------------ service access
class Service:
    """Thread-safe GET with a shared pause when the service says 'too many requests' / is busy."""
    def __init__(self, get, sleep=time.sleep):
        self.get, self.sleep, self.lock = get, sleep, threading.Lock()
        self.pause_until, self.calls, self.errors, self.throttled, self.secs = 0.0, 0, 0, 0, 0.0

    def json(self, path, params=None, tries=3):
        for k in range(tries):
            wait = self.pause_until - time.time()
            if wait > 0:
                self.sleep(wait)
            t = time.time()
            try:
                r = self.get(f'{API}/{path}', params=params, headers=UA, timeout=120)
                with self.lock:
                    self.calls += 1
                    self.secs += time.time() - t
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (429, 502, 503, 504):
                    ra = r.headers.get('Retry-After', '')
                    with self.lock:
                        self.throttled += 1
                        self.pause_until = time.time() + (float(ra) if ra.replace('.', '').isdigit() else 30 * (k + 1))
                    continue
                with self.lock:
                    self.errors += 1
                return None
            except Exception:
                with self.lock:
                    self.errors += 1
                self.sleep(5 * (k + 1))
        return None


def product_info(svc, product, lat, lon):
    """→ {'bands': {role: band name}, 'dates': [(modis_date, calendar_date)]} or None."""
    b = svc.json(f'{product}/bands')
    d = svc.json(f'{product}/dates', {'latitude': lat, 'longitude': lon})
    if not b or not d:
        return None
    names = [x.get('band', '') for x in b.get('bands', [])]
    roles = {}
    for role, key in ROLES.items():
        hit = [n for n in names if key in n.lower().replace('-', '_')]
        if hit:
            roles[role] = sorted(hit, key=len)[0]
    dates = [(x['modis_date'], x.get('calendar_date') or modis_to_iso(x['modis_date'])) for x in d.get('dates', [])]
    need = PRODUCTS[product]['roles']
    if not dates or any(r not in roles for r in need):
        return None
    return {'bands': {r: roles[r] for r in need}, 'dates': dates}


def modis_to_iso(md):
    return (dt.date(int(md[1:5]), 1, 1) + dt.timedelta(days=int(md[5:]) - 1)).isoformat()


def fetch_window(svc, product, info, lat, lon, chunk, mode):
    """One block of ≤10 composite dates → ({calendar_date: {role: array}}, ncols, mode) or None on failure."""
    start, end = chunk[0][0], chunk[-1][0]
    base = {'latitude': lat, 'longitude': lon, 'startDate': start, 'endDate': end, 'kmAboveBelow': KM, 'kmLeftRight': KM}
    by_band = {v: k for k, v in info['bands'].items()}
    recs, ncols = [], None
    if mode in (None, 'all'):
        j = svc.json(f'{product}/subset', base)
        if j is None:
            return None
        got = {s.get('band') for s in j.get('subset', [])}
        if set(info['bands'].values()) <= got:
            recs, ncols, mode = j['subset'], j.get('ncols'), 'all'
        else:
            mode = 'band'
    if mode == 'band':
        for band in info['bands'].values():
            j = svc.json(f'{product}/subset', {**base, 'band': band})
            if j is None:
                return None
            recs += j.get('subset', [])
            ncols = ncols or j.get('ncols')
    out = {}
    for s in recs:
        role = by_band.get(s.get('band'))
        if role:
            cd = s.get('calendar_date') or modis_to_iso(s['modis_date'])
            out.setdefault(cd, {})[role] = np.asarray(s.get('data', []), dtype=float)
    return out, ncols, mode


def to_reflectance(raw, ok_rel):
    """raw {role: array} → ({role: reflectance with NaN for bad pixels}, good mask)."""
    rel = raw.get('rel')
    n = len(rel) if rel is not None else len(next(iter(raw.values())))
    good = np.isin(rel, list(ok_rel)) if rel is not None else np.ones(n, bool)
    b = {}
    for role, a in raw.items():
        if role == 'rel':
            continue
        v = a * REFL_SCALE
        bad = (a <= 0) | (a > 10000) | ~good
        v[bad] = np.nan
        b[role] = v
        good = good & ~bad
    return b, good


def summarise(cd_raw, ok_rel, px):
    """{calendar_date: raw} + chosen pixels → rows {date, n_px, n_good, NDVI…}."""
    rows = []
    for cd in sorted(cd_raw):
        b, good = to_reflectance(cd_raw[cd], ok_rel)
        idx = indices(b)
        sel = np.zeros(len(good), bool)
        sel[[p for p in px if p < len(good)]] = True
        use = sel & good
        row = {'date': cd, 'n_px': int(sel.sum()), 'n_good': int(use.sum())}
        for k in INDEX_COLS:
            v = idx[k][use]
            v = v[~np.isnan(v)]
            row[k] = round(float(np.median(v)), 4) if len(v) else np.nan
        rows.append(row)
    return rows


def tehsil_history(svc, product, info, lat, lon, dates, mode, px=None):
    """Fetch the given composite dates for one tehsil → (rows, px, basis, mode) or None when any call failed."""
    cd_raw = {}
    for i in range(0, len(dates), 10):
        got = fetch_window(svc, product, info, lat, lon, dates[i:i + 10], mode)
        if got is None:
            return None
        part, _, mode = got
        cd_raw.update(part)
    if not cd_raw:
        return None
    ok_rel = PRODUCTS[product]['ok_rel']
    basis = None
    if px is None:
        stack = []
        for cd in sorted(cd_raw):
            b, good = to_reflectance(cd_raw[cd], ok_rel)
            stack.append(indices(b)['NDVI'])
        n = max(len(a) for a in stack)
        stack = np.vstack([np.pad(a, (0, n - len(a)), constant_values=np.nan) for a in stack])
        px, basis = crop_pixels(stack)
    return summarise(cd_raw, ok_rel, px), px, basis, mode


# ------------------------------------------------------------------ storage
def month_of(cd):
    """Composite → month of its middle day (16-day composites: start + 8)."""
    d = dt.date.fromisoformat(cd) + dt.timedelta(days=8)
    return f'{d:%Y-%m}'


def load_obs(product):
    files = sorted(glob.glob(os.path.join(root(), product, '*.csv.gz')))
    if not files:
        return pd.DataFrame(columns=['tehsil_lgd', 'date', 'n_px', 'n_good'] + INDEX_COLS)
    return pd.concat([pd.read_csv(f, dtype={'tehsil_lgd': str}) for f in files], ignore_index=True)


def save_obs(product, new_rows):
    """Merge new rows into the month shards (only touched months are rewritten; gzip without timestamp = stable files)."""
    if not new_rows:
        return
    new = pd.DataFrame(new_rows)
    new['_m'] = new['date'].map(month_of)
    os.makedirs(os.path.join(root(), product), exist_ok=True)
    for m, g in new.groupby('_m'):
        p = os.path.join(root(), product, f'{m}.csv.gz')
        old = pd.read_csv(p, dtype={'tehsil_lgd': str}) if os.path.exists(p) else None
        df = pd.concat([old, g.drop(columns='_m')], ignore_index=True) if old is not None else g.drop(columns='_m')
        df = df.drop_duplicates(['tehsil_lgd', 'date'], keep='last').sort_values(['tehsil_lgd', 'date'])
        with gzip.GzipFile(p, 'wb', mtime=0) as f:
            f.write(df.to_csv(index=False).encode())


def load_pixels(product):
    p = os.path.join(root(), f'{product}_pixels.csv')
    if not os.path.exists(p):
        return {}
    d = pd.read_csv(p, dtype={'tehsil_lgd': str, 'px': str}).fillna({'px': ''})
    return {r.tehsil_lgd: ([int(x) for x in str(r.px).split()], r.basis) for r in d.itertuples()}


def save_pixels(product, pix):
    os.makedirs(root(), exist_ok=True)
    pd.DataFrame([{'tehsil_lgd': t, 'n': len(p), 'basis': b, 'px': ' '.join(map(str, p))} for t, (p, b) in sorted(pix.items())]) \
        .to_csv(os.path.join(root(), f'{product}_pixels.csv'), index=False)


def load_state():
    p = os.path.join(root(), 'service.json')
    return json.load(open(p)) if os.path.exists(p) else {}


def save_state(s):
    os.makedirs(root(), exist_ok=True)
    json.dump(s, open(os.path.join(root(), 'service.json'), 'w'), indent=1, default=str)


# ------------------------------------------------------------------ the daily refresh
def _order(code):
    return hashlib.md5(code.encode()).hexdigest()       # spreads each day's batch across India


def refresh(get, master, today, minutes=120, workers=4, sleep=time.sleep, history_months=None):
    """Upkeep (new composites for tehsils with history) first, then history for the rest, until the time budget is used."""
    deadline = [time.time() + minutes * 60]          # list: shared with the worker threads, set to 0 to stop
    hm = history_months or config.HISTORY_MONTHS
    first = dt.date(today.year, today.month, 1)
    for _ in range(hm):
        first = (first - dt.timedelta(days=1)).replace(day=1)
    svc = Service(get, sleep)
    st = load_state()
    st.setdefault('modes', {})
    m = master.assign(tehsil_lgd=master.tehsil_lgd.astype(str))
    lat0, lon0 = float(m.lat.iloc[len(m) // 2]), float(m.lon.iloc[len(m) // 2])
    rep = {'products': {}}
    infos = {}
    for p in dict.fromkeys(VI_ORDER + [WATER]):
        info = product_info(svc, p, lat0, lon0)
        if info is None:
            rep['products'][p] = 'not available from the service'
            continue
        info['dates'] = [d for d in info['dates'] if dt.date.fromisoformat(d[1]) >= first - dt.timedelta(days=8)]
        last = dt.date.fromisoformat(info['dates'][-1][1]) if info['dates'] else None
        info['fresh'] = bool(last and (today - last).days <= FRESH_DAYS)
        info['last'] = last.isoformat() if last else None
        infos[p] = info
    vi = next((p for p in VI_ORDER if p in infos and infos[p]['fresh']), None)
    todo = [p for p in dict.fromkeys([vi, WATER]) if p and p in infos]
    st['vi_product'], st['water_product'] = vi, (WATER if WATER in infos else None)
    for p in todo:
        info = infos[p]
        pix = load_pixels(p)
        obs = load_obs(p)
        last_by = obs.groupby('tehsil_lgd')['date'].max().to_dict() if len(obs) else {}
        codes = sorted(m.tehsil_lgd, key=_order)
        upkeep = [c for c in codes if c in pix and last_by.get(c, '') < info['dates'][-1][1]]
        hist = [c for c in codes if c not in pix]
        ll = m.set_index('tehsil_lgd')[['lat', 'lon']].to_dict('index')
        new_rows, done_up, done_hist, failed = [], 0, 0, 0
        lock = threading.Lock()

        def job(code, kind):
            if time.time() > deadline[0]:
                return code, kind, 'late', None
            lat, lon = ll[code]['lat'], ll[code]['lon']
            if kind == 'up':
                dates = [d for d in info['dates'] if d[1] > last_by.get(code, '')]
                res = tehsil_history(svc, p, info, lat, lon, dates, st['modes'].get(p), px=pix[code][0])
            else:
                res = tehsil_history(svc, p, info, lat, lon, info['dates'], st['modes'].get(p))
            return code, kind, 'ok' if res else 'fail', res
        for batch_kind, batch in (('up', upkeep), ('hist', hist)):
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(job, c, batch_kind) for c in batch]
                for f in as_completed(futs):
                    code, kind, status, res = f.result()
                    if status != 'ok':
                        failed += status == 'fail'
                        continue
                    rows, px, basis, mode = res
                    with lock:
                        st['modes'][p] = mode
                        new_rows += [{'tehsil_lgd': code, **r} for r in rows]
                        if kind == 'hist':
                            pix[code] = (px, basis)
                            done_hist += 1
                        else:
                            done_up += 1
                    if len(new_rows) > 20000:           # save as we go – a cancelled job keeps its work
                        with lock:
                            save_obs(p, new_rows)
                            save_pixels(p, pix)
                            new_rows = []
                    if svc.throttled >= 20:
                        deadline[0] = 0                 # the service keeps asking us to slow down: stop for today
                        for x in futs:
                            x.cancel()
                        break
        save_obs(p, new_rows)
        save_pixels(p, pix)
        rep['products'][p] = {'label': PRODUCTS[p]['label'], 'newest_composite': info['last'], 'upkeep_done': done_up,
                              'history_done_today': done_hist, 'failed': failed,
                              'tehsils_with_history': f'{len(pix):,}/{len(m):,} ({len(pix) / len(m):.0%})'}
    rep['calls'] = svc.calls
    rep['errors'] = svc.errors
    rep['throttled'] = svc.throttled
    rep['avg_secs_per_call'] = round(svc.secs / svc.calls, 2) if svc.calls else None
    rep['vi_product'], rep['water_product'] = st['vi_product'], st['water_product']
    st['last_run'] = {'date': today.isoformat(), **{k: v for k, v in rep.items() if k != 'products'}}
    st['progress'] = {p: v.get('tehsils_with_history') for p, v in rep['products'].items() if isinstance(v, dict)}
    save_state(st)
    return rep


# ------------------------------------------------------------------ outputs for the tabs
def monthly(product, months, obs=None, pix=None):
    """→ {ym: DataFrame shaped like the Sentinel-2 month files (tehsil_lgd, n_points, clear_share, coverage, <IDX>_median)}."""
    obs = load_obs(product) if obs is None else obs
    pix = load_pixels(product) if pix is None else pix
    if not len(obs):
        return {}
    o = obs.assign(month=obs['date'].map(month_of))
    o = o[o.month.isin(months)]
    out = {}
    for ym, g in o.groupby('month'):
        agg = g.groupby('tehsil_lgd').agg(n_px=('n_px', 'max'), n_good=('n_good', 'sum'), n_comp=('date', 'nunique'),
                                          **{f'{k}_median': (k, 'median') for k in INDEX_COLS}).reset_index()
        agg['n_points'] = agg.n_px
        agg['clear_share'] = (agg.n_good / (agg.n_px * agg.n_comp)).where(agg.n_px > 0).round(3)
        agg['n_clear'] = agg.n_good
        agg['coverage'] = np.where(agg.NDVI_median.notna(), 'ok', 'all cloudy')
        agg['NDRE_median'] = np.nan
        agg['month'] = ym
        out[ym] = agg
    return out


def latest(product, obs=None, pix=None):
    """Tehsil → newest usable composite with 45-day change and the change vs the same time last year."""
    obs = load_obs(product) if obs is None else obs
    pix = load_pixels(product) if pix is None else pix
    out = {}
    if not len(obs):
        return out
    o = obs[obs.NDVI.notna()].sort_values(['tehsil_lgd', 'date'])
    for code, g in o.groupby('tehsil_lgd'):
        last = g.iloc[-1]
        d = dt.date.fromisoformat(last.date)
        rec = {'date': d, 'label': PRODUCTS[product]['label'], 'product': product,
               'clear': round(last.n_good / last.n_px, 3) if last.n_px else None, 'n_px': int(last.n_px),
               'basis': pix.get(code, ([], ''))[1], **{k: last[k] for k in INDEX_COLS}}
        ds = g.date.map(dt.date.fromisoformat)
        back = g[(ds <= d - dt.timedelta(days=40)) & (ds >= d - dt.timedelta(days=70))]
        if len(back):
            rec['change_45d'] = round(float(last.NDVI - back.iloc[-1].NDVI), 3)
            rec['change_from'] = back.iloc[-1].date
        yr = g[(ds >= d - dt.timedelta(days=377)) & (ds <= d - dt.timedelta(days=353))]
        if len(yr):
            rec['vs_last_year'] = round(float(last.NDVI - yr.iloc[-1].NDVI), 3)
        out[code] = rec
    return out


def progress():
    return load_state().get('progress', {})
