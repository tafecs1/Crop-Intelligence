"""Phase 4 – the six index tabs (NDVI_MoM … BSI_MoM): one row per LGD tehsil, the last 24 months across.

Values are only ever measured (never filled or interpolated). Two kinds of source:
  Sentinel-2 (Earth Engine, weekly run): per month the finest reading – 30 m, else the 100 m baseline, else the 10 m trial month
  NASA MODIS 250 m / VIIRS 500 m (ORNL service, daily run, no quota) – v5.8.0
Each row uses ONE source for its whole 24-month series (the one with the most measured months; Sentinel-2 wins a tie), so
month-on-month % and trends never mix satellites. The row's source is in 'Source / Resolution'; NDRE exists only in Sentinel-2.
The crop columns (Dominant Crop, Crop Season, Final Crop Stage) come from the intelligence pipeline (current.dominant).
"""
import datetime as dt
import numpy as np
import pandas as pd
from . import config, extract as X

TAB_OF = {'NDVI': 'NDVI_MoM', 'EVI': 'EVI_MoM', 'NDWI': 'NDWI_MoM', 'NDRE': 'NDRE_MoM', 'SAVI': 'SAVI_MoM', 'BSI': 'BSI_MoM'}
INVERT = {'BSI'}                       # more bare soil = less crop cover → a rise is "Declining"
ID_COLS = ['State', 'State LGD Code', 'District', 'District LGD Code', 'Tehsil', 'Tehsil LGD Code']
CROP_COLS = ['Dominant Crop', 'Crop Season', 'Final Crop Stage (current)']
SCALES = [30, 100, 10]                 # preference order per month
SUMMARY_COLS = ['Latest Month', 'Latest Value', 'Latest MoM %', 'YoY % (latest month vs same month last year)', '24M Average',
                '24M Min', '24M Max', 'Trend Direction (Improving / Stable / Declining, 3-month rolling)', 'Valid Months (out of 24)']
TAIL_COLS = ['Coverage (latest month)', 'Clear Point Share (latest month)', 'Cropland Sample Points', 'Source / Resolution', 'Month Sources',
             'QC Flags', 'Run ID']


def label(ym):
    return dt.date(int(ym[:4]), int(ym[5:]), 1).strftime('%b-%Y')


def pct(a, b):
    if a is None or b is None or abs(b) < 0.02:
        return None
    return round((a - b) / abs(b) * 100, 1)


def trend(vals, invert):
    a = [v for v in vals[-6:-3] if v is not None]
    b = [v for v in vals[-3:] if v is not None]
    if not a or not b:
        return 'Insufficient data (needs 6 months)'
    p = pct(float(np.mean(b)), float(np.mean(a)))
    if p is None:
        return 'Stable'
    p = -p if invert else p
    return 'Improving' if p > 5 else ('Declining' if p < -5 else 'Stable')


def header(months):
    cols = ID_COLS + CROP_COLS + SUMMARY_COLS
    for i, ym in enumerate(months):
        cols.append(f'{label(ym)} Value')
        if i:
            cols.append(f'{label(ym)} MoM %')
    return cols + TAIL_COLS


def num(x):
    try:
        x = float(x)
        return None if np.isnan(x) else round(x, 4)
    except (TypeError, ValueError):
        return None


def _series(look, months, code, idx):
    return [num(look[ym].at[code, f'{idx}_median']) if ym in look and code in look[ym].index and f'{idx}_median' in look[ym]
            else None for ym in months]


def build(idx, months, frames, master, run_id, scale=None, crops=None, nasa=None):
    """frames: {ym: (Sentinel-2 DataFrame, scale)}. nasa: [(label, {ym: DataFrame})] from nasa.monthly.
    crops: {tehsil: (crop, season, stage)}. One row per tehsil, all India."""
    frames = {ym: (f if isinstance(f, tuple) else (f, scale)) for ym, f in frames.items()}
    s2 = {ym: f.set_index(f.tehsil_lgd.astype(str)) for ym, (f, _) in frames.items()}
    sc = {ym: s for ym, (_, s) in frames.items()}
    nasa = [(lab, {ym: f.set_index(f.tehsil_lgd.astype(str)) for ym, f in fr.items()}) for lab, fr in (nasa or []) if fr]
    parts = [f'Sentinel-2 {s} m: {n}' for s, n in sorted({s: sum(1 for v in sc.values() if v == s) for s in set(sc.values())}.items())]
    parts += [f'{lab}: {len(fr)}' for lab, fr in nasa]
    src = ', '.join(parts) + ' month(s)' if parts else 'none yet'
    crops = crops or {}
    rows = []
    for t in master.itertuples():
        code = str(t.tehsil_lgd)
        cands = [(_series(s2, months, code, idx), s2, 'Sentinel-2')] + [(_series(fr, months, code, idx), fr, lab) for lab, fr in nasa]
        vals, look, kind = max(cands, key=lambda c: sum(v is not None for v in c[0]))      # first (Sentinel-2) wins ties
        valid = [v for v in vals if v is not None]
        last_i = max((i for i, v in enumerate(vals) if v is not None), default=None)
        lv = vals[last_i] if last_i is not None else None
        prev = vals[last_i - 1] if last_i else None
        yoy = vals[last_i - 12] if last_i is not None and last_i >= 12 else None
        ref_ym = max(look) if look else None                 # the source's newest month (shows a cloudy latest month)
        lat = look[ref_ym].loc[code] if ref_ym in look and code in look[ref_ym].index else None
        cov = lat['coverage'] if lat is not None else 'not measured'
        flags = []
        if cov == 'no cropland points':
            flags.append('no cropland detected by satellite (WorldCover) – no Sentinel-2 values')
        elif cov != 'ok':
            flags.append(f'latest month {cov}')
        if not valid:
            flags.append('NDRE needs the Sentinel-2 red-edge band – filled by the weekly Earth Engine run' if idx == 'NDRE'
                         else 'no measured month yet – NASA history is being filled by the daily run')
        elif len(valid) < 6:
            flags.append(f'only {len(valid)} measured month(s) so far – history is being filled')
        if kind != 'Sentinel-2' and valid:
            flags.append('NASA reading of crop-like pixels in a 4 × 4 km window at the tehsil reference point')
        if kind == 'Sentinel-2':
            res = f'Sentinel-2 {sc.get(months[last_i])} m' if last_i is not None else 'not measured yet'
        else:
            res = kind
        crop, season, stage = crops.get(code, ('No crop reported in official statistics', '–', '–'))
        row = [t.state, str(t.state_lgd), t.district, str(t.district_lgd), t.tehsil, code, crop, season, stage,
               label(months[last_i]) if last_i is not None else 'No measured month',
               lv, pct(lv, prev), pct(lv, yoy),
               round(float(np.mean(valid)), 4) if valid else None, min(valid) if valid else None, max(valid) if valid else None,
               trend(vals, idx in INVERT), len(valid)]
        for i, v in enumerate(vals):
            row.append(v)
            if i:
                row.append(pct(v, vals[i - 1]))
        npts = lat['n_points'] if lat is not None else None
        row += [cov, num(lat['clear_share']) if lat is not None else None,
                int(npts) if npts is not None and pd.notna(npts) else None,
                res, src, '; '.join(flags) or 'none', run_id]
        rows.append(row)
    return pd.DataFrame(rows, columns=header(months))


def load(scale, months):
    files = X.available(scale)
    return {ym: pd.read_csv(p, dtype={'tehsil_lgd': str}) for ym, p in files.items() if ym in months}


def load_best(months):
    """{ym: (DataFrame, scale)} – per month the finest reading available (30 m > 100 m > 10 m trial)."""
    out = {}
    for s in reversed(SCALES):                     # coarser / older first, the preferred scale overwrites
        for ym, p in X.available(s).items():
            if ym in months:
                out[ym] = (pd.read_csv(p, dtype={'tehsil_lgd': str}), s)
    return dict(sorted(out.items()))


def choose_scale():
    """Configured scale if it has any month; otherwise the newest data that exists (logged, and shown in the Scale column)."""
    for s in [config.SAMPLE_SCALE, 10]:
        if X.available(s):
            return s
    return None
