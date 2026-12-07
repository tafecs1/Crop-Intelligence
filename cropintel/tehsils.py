"""Phase 2a – tehsil master from the LGD sub-district file (all India). One row per LGD tehsil code."""
import os, re, math
import pandas as pd

NAME_COLS = {'state': ['stname'], 'district': ['dtname'], 'tehsil': ['sdtname']}
CODE_COLS = {'state_lgd': ['state_lgd'], 'district_lgd': ['dist_lgd'], 'tehsil_lgd': ['subdt_lgd']}


def _col(df, options):
    for o in options:
        if o in df.columns:
            return o
    raise SystemExit(f'⛔ LGD file has none of the columns {options}; columns are {list(df.columns)}')


def code(x):
    """LGD code as text: 123.0 → '123'; blanks → ''."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return ''
    try:
        return str(int(float(x)))
    except (TypeError, ValueError):
        return str(x).strip()


def clean(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def build_master(gdf):
    """gdf: GeoDataFrame of LGD sub-districts (any CRS). Returns (master DataFrame, GeoDataFrame in EPSG:4326, report dict)."""
    import geopandas as gpd
    g = gdf.set_crs(4326) if gdf.crs is None else gdf.to_crs(4326)
    out = pd.DataFrame({k: g[_col(g, v)].map(clean) for k, v in NAME_COLS.items()})
    for k, v in CODE_COLS.items():
        out[k] = g[_col(g, v)].map(code)
    out['geometry'] = g.geometry.values
    rep = {'rows_in_file': len(out)}
    bad = out.tehsil_lgd.eq('') | out.geometry.isna()
    rep['dropped_no_code_or_geometry'] = int(bad.sum())
    out = out[~bad]
    # the same LGD code split into several polygons → dissolve into one tehsil
    rep['duplicate_code_rows'] = int(out.tehsil_lgd.duplicated().sum())
    geo = gpd.GeoDataFrame(out, geometry='geometry', crs=4326)
    geo = geo.dissolve(by='tehsil_lgd', aggfunc='first', as_index=False)
    geo['geometry'] = geo.geometry.buffer(0)
    eq = geo.to_crs(6933)
    geo['area_ha'] = (eq.area / 1e4).round(1)
    pt = geo.geometry.representative_point()
    geo['lat'], geo['lon'] = pt.y.round(5), pt.x.round(5)
    geo = geo.sort_values(['state', 'district', 'tehsil', 'tehsil_lgd']).reset_index(drop=True)
    rep.update(tehsils=len(geo), states=geo.state.nunique(), districts=geo.district_lgd.nunique(),
               missing_district_code=int(geo.district_lgd.eq('').sum()), missing_state_code=int(geo.state_lgd.eq('').sum()))
    cols = ['state', 'state_lgd', 'district', 'district_lgd', 'tehsil', 'tehsil_lgd', 'area_ha', 'lat', 'lon']
    return geo[cols].copy(), geo, rep


def download_lgd(url, dest):
    import requests, geopandas as gpd
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not os.path.exists(dest):
        with requests.get(url, stream=True, timeout=600, headers={'User-Agent': 'CropIntel/5'}) as r:
            r.raise_for_status()
            with open(dest, 'wb') as f:
                for ch in r.iter_content(1 << 20):
                    f.write(ch)
    return gpd.read_parquet(dest)


def check_master(m):
    """Phase 2 gate on the master table. Returns list of problems (empty = pass)."""
    probs = []
    if m.tehsil_lgd.duplicated().any():
        probs.append('duplicate tehsil LGD codes')
    if (m.area_ha <= 0).any():
        probs.append(f'{int((m.area_ha <= 0).sum())} tehsils with zero area')
    if not m.tehsil_lgd.str.fullmatch(r'\d+').all():
        probs.append('non-numeric tehsil LGD codes')
    if len(m) < 5000:
        probs.append(f'only {len(m)} tehsils – all-India LGD file should have > 6,000')
    return probs
