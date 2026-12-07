"""Phase 2b – cropland sample points per tehsil, generated once in Earth Engine and stored as assets.
Each point is a random ESA WorldCover cropland pixel (10 m) inside the tehsil; up to POINTS_PER_TEHSIL per tehsil.
Satellite values are later read only at these points (quota-saving design, Phase 0 spec §5)."""
import json, time
from shapely.geometry import mapping
from . import config


def batches(lgd_codes, size):
    codes = list(lgd_codes)
    return [codes[i:i + size] for i in range(0, len(codes), size)]


def asset_id(k):
    return f'{config.ASSET_ROOT}/points_{config.POINTS_VERSION}_b{k:03d}'


def ensure_folder(ee):
    try:
        ee.data.getAsset(config.ASSET_ROOT)
    except Exception:
        ee.data.createAsset({'type': 'FOLDER'}, config.ASSET_ROOT)
        print('📁 created Earth Engine folder', config.ASSET_ROOT)


def existing_assets(ee):
    try:
        return {a['name'].split('/assets/')[-1] for a in ee.data.listAssets({'parent': config.ASSET_ROOT}).get('assets', [])}
    except Exception:
        return set()


def submit(ee, geo, n_points=None, size=None):
    """Start one export task per batch of tehsils whose asset does not exist yet. Returns list of (batch, task id)."""
    n_points = n_points or config.POINTS_PER_TEHSIL
    size = size or config.POINT_BATCH
    ensure_folder(ee)
    have = existing_assets(ee)
    cropland = ee.ImageCollection('ESA/WorldCover/v200').first().select('Map').eq(40).selfMask().rename('cropland')
    geo = geo.set_index('tehsil_lgd')
    simp = geo.geometry.simplify(config.SIMPLIFY_DEG, preserve_topology=True)
    started = []
    for k, codes in enumerate(batches(geo.index, size)):
        aid = asset_id(k)
        if aid.split('/assets/')[-1] in have:
            continue
        feats = [ee.Feature(ee.Geometry(mapping(simp[c]), None, False), {'tehsil_lgd': c}) for c in codes]
        fc = ee.FeatureCollection(feats)

        def per_tehsil(f):
            pts = cropland.sample(region=f.geometry(), scale=10, numPixels=n_points * 3, seed=42, geometries=True, tileScale=4)
            return pts.limit(n_points).map(lambda p: p.set('tehsil_lgd', f.get('tehsil_lgd')).select(['tehsil_lgd']))
        out = fc.map(per_tehsil).flatten()
        task = ee.batch.Export.table.toAsset(collection=out, description=f'cropintel_points_b{k:03d}', assetId=aid)
        task.start()
        started.append((k, task.id))
        print(f'🚀 batch {k:03d}: {len(codes)} tehsils → {aid} (task {task.id})')
    return started


def status(ee, prefix='cropintel_points_'):
    """Summary of export tasks for the point sets."""
    tasks = [t for t in ee.data.getTaskList() if t.get('description', '').startswith(prefix)]
    latest = {}
    for t in tasks:                                       # newest first
        latest.setdefault(t['description'], t)
    counts = {}
    for t in latest.values():
        counts[t['state']] = counts.get(t['state'], 0) + 1
    failed = [(d, t.get('error_message', '')) for d, t in latest.items() if t['state'] == 'FAILED']
    return counts, failed


def check_points(ee, master, n_batches):
    """Phase 2 gate on the point assets: every batch exists; points per tehsil summary."""
    import pandas as pd
    have = existing_assets(ee)
    missing = [k for k in range(n_batches) if asset_id(k).split('/assets/')[-1] not in have]
    if missing:
        return {'missing_batches': missing}
    counts = {}
    for k in range(n_batches):
        h = ee.FeatureCollection(asset_id(k)).aggregate_histogram('tehsil_lgd').getInfo()
        counts.update(h)
    s = pd.Series({c: counts.get(c, 0) for c in master.tehsil_lgd})
    return {'missing_batches': [], 'total_points': int(s.sum()), 'tehsils_full': int((s >= config.POINTS_PER_TEHSIL).sum()),
            'tehsils_some': int(((s > 0) & (s < config.POINTS_PER_TEHSIL)).sum()), 'tehsils_none': int((s == 0).sum()),
            'none_examples': list(s[s == 0].index[:10])}
