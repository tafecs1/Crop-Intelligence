"""Phase 3 – monthly satellite index readings at the cropland sample points (all India).

Cost note (8-Dec-2026): reading 1.57 M points at 10 m cost 194 EECU-h for one month (130 % of the free quota) because the points
cover nearly every 10 m processing tile of Indian cropland. Readings are now taken at SAMPLE_SCALE = 30 m (≈ 1/9 of the pixels).

For one calendar month: a cloud-free Sentinel-2 composite (Cloud Score+ mask), six indices with the same formulas as v4, read
only at the Phase 2 sample points and summarised per tehsil inside Earth Engine (median, 25th / 75th percentile, clear points).
One export task per point batch writes a small table asset; `collect` turns the assets into data/indices/YYYY-MM.csv.
The Earth Engine compute actually used (EECU) is read back from the finished tasks for the Phase 3 quota gate.
"""
import calendar, datetime as dt, os
import pandas as pd
from . import config, points as P

INDICES = ['NDVI', 'EVI', 'NDWI', 'NDRE', 'SAVI', 'BSI', 'NDMI']
BASE_SCALE = 100             # m – weekly low-cost baseline (≈ 1/11 of the 30 m pixels); 30 m replaces it month by month
STATS = ['median', 'p25', 'p75']
CS_THRESHOLD = 0.60          # Cloud Score+ cs_cdf: keep pixels at least this clear
MIN_CLEAR_SHARE = 0.20       # below this share of clear points a tehsil-month is marked low coverage
INDIA_BBOX = [68.0, 6.5, 97.5, 37.5]
TASK_PREFIX = 'cropintel_idx_'


# ---------- months ----------
def latest_full_month(today=None):
    today = today or dt.date.today()
    first = today.replace(day=1)
    return (first - dt.timedelta(days=1)).strftime('%Y-%m')


def month_list(end_ym, n):
    y, m = map(int, end_ym.split('-'))
    out = []
    for _ in range(n):
        out.append(f'{y:04d}-{m:02d}')
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def month_bounds(ym):
    y, m = map(int, ym.split('-'))
    start = dt.date(y, m, 1)
    return str(start), str(start + dt.timedelta(days=calendar.monthrange(y, m)[1]))


def tag(ym):
    return ym.replace('-', '')


def asset_id(ym, k, scale=None):
    return f'{config.ASSET_ROOT}/idx_{tag(ym)}_s{scale or config.SAMPLE_SCALE}_b{k:03d}'


def task_name(ym, k, scale=None):
    return f'{TASK_PREFIX}{tag(ym)}_s{scale or config.SAMPLE_SCALE}_b{k:03d}'


def csv_path(ym, scale=None):
    """data/indices/s30/YYYY-MM.csv – one folder per sampling scale, so months read at different scales are never mixed."""
    return os.path.join(config.DATA_DIR, 'indices', f's{scale or config.SAMPLE_SCALE}', f'{ym}.csv')


def available(scale):
    """Months on disk for one scale. The first November 2026 run (10 m, before the cost fix) sits in data/indices/ itself."""
    folder = os.path.dirname(csv_path('2000-01', scale))
    files = {f[:7]: os.path.join(folder, f) for f in os.listdir(folder)} if os.path.isdir(folder) else {}
    if scale == 10:
        legacy = os.path.join(config.DATA_DIR, 'indices')
        if os.path.isdir(legacy):
            files.update({f[:7]: os.path.join(legacy, f) for f in os.listdir(legacy) if f.endswith('.csv')})
    return dict(sorted(files.items()))


# ---------- Earth Engine ----------
def composite(ee, ym):
    """Monthly median of cloud-masked Sentinel-2 L2A → the six indices (v4 formulas)."""
    start, end = month_bounds(ym)
    region = ee.Geometry.Rectangle(INDIA_BBOX)
    cs = ee.ImageCollection('GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED')
    s2 = (ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED').filterBounds(region).filterDate(start, end)
          .linkCollection(cs, ['cs_cdf'])
          .map(lambda i: i.select(['B2', 'B3', 'B4', 'B5', 'B8', 'B11']).updateMask(i.select('cs_cdf').gte(CS_THRESHOLD))
               .divide(10000)))
    img = s2.median()
    N, R, B, G, RE, S = [img.select(b) for b in ['B8', 'B4', 'B2', 'B3', 'B5', 'B11']]
    return ee.Image.cat([
        N.subtract(R).divide(N.add(R)).rename('NDVI'),
        N.subtract(R).multiply(2.5).divide(N.add(R.multiply(6)).subtract(B.multiply(7.5)).add(1)).rename('EVI'),
        G.subtract(N).divide(G.add(N)).rename('NDWI'),
        N.subtract(RE).divide(N.add(RE)).rename('NDRE'),
        N.subtract(R).multiply(1.5).divide(N.add(R).add(0.5)).rename('SAVI'),
        S.add(R).subtract(N.add(B)).divide(S.add(R).add(N).add(B)).rename('BSI'),
        N.subtract(S).divide(N.add(S)).rename('NDMI'),
        N.subtract(R).divide(N.add(R)).gt(config.GREEN_NDVI).rename('GREEN')]).toFloat()   # 1 = actively green this month


def batch_table(ee, img, k, scale=None):
    """Per-tehsil summary for one point batch: {idx}_{stat} for 6 indices × 3 stats, plus n_clear."""
    pts = ee.FeatureCollection(P.asset_id(k))
    samples = img.sampleRegions(collection=pts, properties=['tehsil_lgd'], scale=scale or config.SAMPLE_SCALE, tileScale=4,
                                geometries=False)
    bands = INDICES + ['GREEN']
    red = (ee.Reducer.median().combine(ee.Reducer.percentile([25, 75]), sharedInputs=True)
           .combine(ee.Reducer.mean(), sharedInputs=True).combine(ee.Reducer.count(), sharedInputs=True)
           .repeat(len(bands)).group(groupField=len(bands), groupName='tehsil_lgd'))
    groups = ee.List(samples.reduceColumns(red, bands + ['tehsil_lgd']).get('groups'))

    def to_feature(g):
        g = ee.Dictionary(g)
        props = ee.Dictionary({'tehsil_lgd': g.get('tehsil_lgd'), 'n_clear': ee.List(g.get('count')).get(0),
                               'green_share': ee.List(g.get('mean')).get(len(INDICES))})
        for st in STATS:
            props = props.combine(ee.Dictionary.fromLists([f'{i}_{st}' for i in INDICES],
                                                          ee.List(g.get(st)).slice(0, len(INDICES))))
        return ee.Feature(ee.Geometry.Point([0, 0]), props)    # table assets need a geometry; a dummy point is enough
    return ee.FeatureCollection(groups.map(to_feature))


def submit(ee, ym, n_batches, scale=None):
    """Start one export per point batch whose index asset for this month does not exist yet."""
    have = P.existing_assets(ee)
    ops = operations(ee)
    img, started = composite(ee, ym), []
    for k in range(n_batches):
        aid = asset_id(ym, k, scale)
        busy = (ops.get(task_name(ym, k, scale)) or {}).get('state') in ('READY', 'RUNNING', 'CANCELLING')
        if aid.split('/assets/')[-1] in have or busy:       # done, or already queued – never start a duplicate
            continue
        task = ee.batch.Export.table.toAsset(collection=batch_table(ee, img, k, scale), description=task_name(ym, k, scale),
                                             assetId=aid)
        task.start()
        started.append(k)
    print(f'🚀 {ym} at {scale or config.SAMPLE_SCALE} m: {len(started)} export tasks started ({n_batches - len(started)} already done or queued)')
    return started


def operations(ee, prefix=TASK_PREFIX):
    """Our tasks (index tasks by default) from Earth Engine: newest state + EECU per task description."""
    out = {}
    for op in ee.data.listOperations():
        md = op.get('metadata', {})
        d = md.get('description', '')
        if not d.startswith(prefix) or d in out:               # newest first
            continue
        state = {'SUCCEEDED': 'COMPLETED', 'PENDING': 'READY'}.get(md.get('state'), md.get('state'))
        out[d] = {'state': state, 'eecu_s': float(md.get('batchEecuUsageSeconds') or 0),
                  'created': md.get('createTime', ''), 'error': op.get('error', {}).get('message', '')}
    return out


def month_state(ops, ym, n_batches, scale=None):
    mine = [ops.get(task_name(ym, k, scale)) for k in range(n_batches)]
    counts = {}
    for t in mine:
        s = t['state'] if t else 'NOT_STARTED'
        counts[s] = counts.get(s, 0) + 1
    eecu_h = sum(t['eecu_s'] for t in mine if t) / 3600
    failed = [(task_name(ym, k, scale), t['error']) for k, t in enumerate(mine) if t and t['state'] in ('FAILED', 'CANCELLED')]
    return counts, eecu_h, failed


def used_this_month(ops, today=None):
    """EECU-hours of our index tasks created in the current calendar month (UTC)."""
    m = (today or dt.date.today()).strftime('%Y-%m')
    return sum(t['eecu_s'] for t in ops.values() if t['created'].startswith(m)) / 3600


# ---------- results ----------
def points_per_tehsil(ee, master, n_batches):
    path = os.path.join(config.DATA_DIR, 'points_per_tehsil.csv')
    if os.path.exists(path):
        return pd.read_csv(path, dtype={'tehsil_lgd': str})
    counts = {}
    for k in range(n_batches):
        counts.update(ee.FeatureCollection(P.asset_id(k)).aggregate_histogram('tehsil_lgd').getInfo())
    df = pd.DataFrame({'tehsil_lgd': master.tehsil_lgd.astype(str)})
    df['n_points'] = df.tehsil_lgd.map(counts).fillna(0).astype(int)
    df.to_csv(path, index=False)
    return df


def tidy(rows, npts, ym, scale=None):
    """Raw per-tehsil rows (all batches) → one row per tehsil in the master, with coverage flags."""
    raw = pd.DataFrame(rows)
    if raw.empty:
        raw = pd.DataFrame(columns=['tehsil_lgd', 'n_clear'])
    raw['tehsil_lgd'] = raw['tehsil_lgd'].astype(str)
    df = npts.merge(raw, on='tehsil_lgd', how='left')
    df.insert(1, 'month', ym)
    df['n_clear'] = df['n_clear'].fillna(0).astype(int)
    df['clear_share'] = (df.n_clear / df.n_points.where(df.n_points > 0)).round(3)
    df['coverage'] = 'ok'
    df.loc[df.clear_share < MIN_CLEAR_SHARE, 'coverage'] = 'low (cloud)'
    df.loc[df.n_points == 0, 'coverage'] = 'no cropland points'
    cols = [f'{i}_{s}' for i in INDICES for s in STATS] + ['green_share']
    for c in cols:
        df[c] = pd.to_numeric(df.get(c), errors='coerce').round(4)
    df.loc[df.coverage != 'ok', cols] = None                  # never publish a value from too few clear points
    df['scale_m'] = scale or config.SAMPLE_SCALE
    return df[['tehsil_lgd', 'month', 'n_points', 'n_clear', 'clear_share', 'coverage'] + cols + ['scale_m']]


def collect(ee, ym, master, n_batches, scale=None):
    rows = []
    for k in range(n_batches):
        fc = ee.FeatureCollection(asset_id(ym, k, scale)).getInfo()
        rows += [f['properties'] for f in fc['features']]
    df = tidy(rows, points_per_tehsil(ee, master, n_batches), ym, scale)
    os.makedirs(os.path.dirname(csv_path(ym, scale)), exist_ok=True)
    df.to_csv(csv_path(ym, scale), index=False)
    return df


def summary(df):
    ok = df[df.coverage == 'ok']
    return {'tehsils': len(df), 'ok': len(ok), 'low_cloud': int((df.coverage == 'low (cloud)').sum()),
            'no_points': int((df.coverage == 'no cropland points').sum()),
            'NDVI_median_all_india': round(float(ok.NDVI_median.median()), 3) if len(ok) else None,
            'NDVI_range': [round(float(ok.NDVI_median.min()), 3), round(float(ok.NDVI_median.max()), 3)] if len(ok) else None}


def gate(eecu_month_h, quota_h=150, share=0.8):
    """Phase 3 gate: steady-state monthly use (one new month) must be ≤ share × quota.
    Also returns how many back-fill months fit in one calendar month under the same ceiling."""
    limit = quota_h * share
    fits = eecu_month_h <= limit
    per_month = int(limit // eecu_month_h) if eecu_month_h > 0 else 0
    return {'eecu_h_per_month_of_data': round(eecu_month_h, 2), 'limit_h': limit, 'pass': fits,
            'share_of_quota': f'{eecu_month_h / quota_h:.0%}', 'backfill_months_per_calendar_month': per_month}


def plan_week(months, have, state, cost, used_h, quota_h=150, share=0.8, max_months=6, base=BASE_SCALE, fine=None):
    """Weekly satellite plan → [(month, scale)] to start, cheapest-first so the Sheet is complete before it is refined:
    1 missing months at the low-cost base scale (newest first); 2 once every month has a value, months still without a 30 m
    reading (newest first).
    have(ym, scale) → csv exists; state(ym, scale) → 'done' | 'busy' | 'todo'; cost: {scale: measured EECU-h per month or None}.
    A scale whose cost is not measured yet gets exactly one month, so its cost is measured before more are started."""
    fine = fine or config.SAMPLE_SCALE
    budget = quota_h * share - used_h
    guess = {base: 6.0, fine: 25.0}                  # used only to decide whether one measuring month fits
    take = []
    missing_base = [m for m in reversed(months) if not have(m, base) and not have(m, fine)]
    for scale, ms in ((base, missing_base), (fine, [] if missing_base else [m for m in reversed(months) if not have(m, fine)])):
        unit = cost.get(scale)
        for ym in ms:
            if len(take) >= max_months or state(ym, scale) != 'todo' or any(ym == t[0] for t in take):
                continue
            c = unit if unit else guess[scale]
            if c > budget:
                break
            take.append((ym, scale))
            budget -= c
            if not unit:                              # measure first
                break
    return take


def cancel(ee):
    """Cancel every queued or running index / cropland task (used after a code fix, so stale tasks do not block or waste quota)."""
    n = 0
    for op in ee.data.listOperations():
        md = op.get('metadata', {})
        if md.get('description', '').startswith((TASK_PREFIX, 'cropintel_crop_')) and md.get('state') in ('PENDING', 'RUNNING'):
            ee.data.cancelOperation(op['name'])
            n += 1
    return n
