"""Phase 4 – the six index tabs (NDVI_MoM … BSI_MoM): one row per LGD tehsil, the last 24 months across.

Built only from measured monthly files (data/indices/s<scale>/YYYY-MM.csv); a month that is missing or low-coverage stays blank – it is
never filled or interpolated. One sampling scale per build, so months read at 10 m and 30 m are never mixed.
The crop columns of the v4 layout (Dominant Crop, Crop Season, Final Crop Stage) are added in Phase 7, when Phases 5–6 produce them.
"""
import datetime as dt
import numpy as np
import pandas as pd
from . import config, extract as X

TAB_OF = {'NDVI': 'NDVI_MoM', 'EVI': 'EVI_MoM', 'NDWI': 'NDWI_MoM', 'NDRE': 'NDRE_MoM', 'SAVI': 'SAVI_MoM', 'BSI': 'BSI_MoM'}
INVERT = {'BSI'}                       # more bare soil = less crop cover → a rise is "Declining"
ID_COLS = ['State', 'State LGD Code', 'District', 'District LGD Code', 'Tehsil', 'Tehsil LGD Code']
SUMMARY_COLS = ['Latest Month', 'Latest Value', 'Latest MoM %', 'YoY % (latest month vs same month last year)', '24M Average',
                '24M Min', '24M Max', 'Trend Direction (Improving / Stable / Declining, 3-month rolling)', 'Valid Months (out of 24)']
TAIL_COLS = ['Coverage (latest month)', 'Clear Point Share (latest month)', 'Cropland Sample Points', 'Scale (m)', 'QC Flags', 'Run ID']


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
    cols = ID_COLS + SUMMARY_COLS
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


def build(idx, months, frames, master, run_id, scale):
    """frames: {ym: DataFrame from extract.tidy}. Returns a DataFrame in the tab's column order (all India, every tehsil)."""
    look = {ym: f.set_index(f.tehsil_lgd.astype(str)) for ym, f in frames.items()}
    latest = max(frames) if frames else None
    rows = []
    for t in master.itertuples():
        code = str(t.tehsil_lgd)
        vals = [num(look[ym].at[code, f'{idx}_median']) if ym in look and code in look[ym].index else None for ym in months]
        valid = [v for v in vals if v is not None]
        last_i = max((i for i, v in enumerate(vals) if v is not None), default=None)
        lv = vals[last_i] if last_i is not None else None
        prev = vals[last_i - 1] if last_i else None
        yoy = vals[last_i - 12] if last_i is not None and last_i >= 12 else None
        lat = look[latest].loc[code] if latest and code in look[latest].index else None
        cov = lat['coverage'] if lat is not None else 'not measured'
        flags = []
        if cov == 'no cropland points':
            flags.append('no cropland detected by satellite (WorldCover) – no index values')
        elif cov != 'ok':
            flags.append(f'latest month {cov}')
        if 0 < len(valid) < 6:
            flags.append(f'only {len(valid)} measured month(s) so far – history is being filled')
        row = [t.state, str(t.state_lgd), t.district, str(t.district_lgd), t.tehsil, code,
               label(months[last_i]) if last_i is not None else 'No measured month',
               lv, pct(lv, prev), pct(lv, yoy),
               round(float(np.mean(valid)), 4) if valid else None, min(valid) if valid else None, max(valid) if valid else None,
               trend(vals, idx in INVERT), len(valid)]
        for i, v in enumerate(vals):
            row.append(v)
            if i:
                row.append(pct(v, vals[i - 1]))
        row += [cov, num(lat['clear_share']) if lat is not None else None,
                int(lat['n_points']) if lat is not None and pd.notna(lat['n_points']) else None,
                scale, '; '.join(flags) or 'none', run_id]
        rows.append(row)
    return pd.DataFrame(rows, columns=header(months))


def load(scale, months):
    files = X.available(scale)
    return {ym: pd.read_csv(p, dtype={'tehsil_lgd': str}) for ym, p in files.items() if ym in months}


def choose_scale():
    """Configured scale if it has any month; otherwise the newest data that exists (logged, and shown in the Scale column)."""
    for s in [config.SAMPLE_SCALE, 10]:
        if X.available(s):
            return s
    return None
