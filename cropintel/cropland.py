"""Phase 5 (part B) – cropland area per LGD tehsil, ESA WorldCover 2021 (class 40), computed once in Earth Engine.

The tehsil boundaries are uploaded in the same 32 batches as the sample points; per batch one export task sums the area of cropland
pixels (read at CROPLAND_SCALE m) inside each tehsil. Result: data/cropland_area.csv (tehsil_lgd, cropland_ha, cropland_share).
"""
import os
import pandas as pd
from shapely.geometry import mapping
from . import config, points as P

TASK_PREFIX = 'cropintel_crop_'
VERSION = 'w1'


def asset_id(k):
    return f'{config.ASSET_ROOT}/cropland_{VERSION}_b{k:03d}'


def task_name(k):
    return f'{TASK_PREFIX}{VERSION}_b{k:03d}'


def csv_path():
    return os.path.join(config.DATA_DIR, 'cropland_area.csv')


def submit(ee, geo, ops):
    have = P.existing_assets(ee)
    crop_ha = (ee.ImageCollection('ESA/WorldCover/v200').first().select('Map').eq(40)
               .multiply(ee.Image.pixelArea()).divide(10_000).rename('cropland_ha'))
    geo = geo.set_index('tehsil_lgd')
    simp = geo.geometry.simplify(config.SIMPLIFY_DEG, preserve_topology=True)
    started = []
    for k, codes in enumerate(P.batches(geo.index, config.POINT_BATCH)):
        busy = (ops.get(task_name(k)) or {}).get('state') in ('READY', 'RUNNING', 'CANCELLING')
        if asset_id(k).split('/assets/')[-1] in have or busy:
            continue
        fc = ee.FeatureCollection([ee.Feature(ee.Geometry(mapping(simp[c]), None, False), {'tehsil_lgd': c}) for c in codes])
        out = crop_ha.reduceRegions(collection=fc, reducer=ee.Reducer.sum(), scale=config.CROPLAND_SCALE, tileScale=4)
        out = out.map(lambda f: ee.Feature(ee.Geometry.Point([0, 0]),
                                           {'tehsil_lgd': f.get('tehsil_lgd'), 'cropland_ha': f.get('sum')}))
        task = ee.batch.Export.table.toAsset(collection=out, description=task_name(k), assetId=asset_id(k))
        task.start()
        started.append(k)
    return started


def collect(ee, master, n):
    rows = []
    for k in range(n):
        rows += [f['properties'] for f in ee.FeatureCollection(asset_id(k)).getInfo()['features']]
    df = tidy(rows, master)
    df.to_csv(csv_path(), index=False)
    return df


def tidy(rows, master):
    raw = pd.DataFrame(rows, columns=['tehsil_lgd', 'cropland_ha'])
    raw['tehsil_lgd'] = raw.tehsil_lgd.astype(str)
    df = master[['tehsil_lgd', 'state', 'district_lgd', 'area_ha']].astype({'tehsil_lgd': str}).merge(raw, on='tehsil_lgd', how='left')
    df['cropland_ha'] = pd.to_numeric(df.cropland_ha, errors='coerce').fillna(0).round(1)
    df['area_ha'] = pd.to_numeric(df.area_ha, errors='coerce')
    df['cropland_share'] = (df.cropland_ha / df.area_ha).clip(upper=1).round(4)
    df['source'] = f'ESA WorldCover 2021 class 40, {config.CROPLAND_SCALE} m'
    return df[['tehsil_lgd', 'district_lgd', 'cropland_ha', 'area_ha', 'cropland_share', 'source']]


def summary(df):
    return {'tehsils': len(df), 'cropland_Mha': round(df.cropland_ha.sum() / 1e6, 1),
            'tehsils_without_cropland': int((df.cropland_ha == 0).sum()),
            'median_cropland_share': round(float(df.cropland_share.median()), 3)}
