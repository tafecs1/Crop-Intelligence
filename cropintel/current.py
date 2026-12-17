"""Crop_Intelligence_Current – one row per LGD tehsil × crop × season (the 57 v4 columns), intelligence first.

Every column is filled from official statistics, the district crop calendar (Ideal_Crop_Window) and weather. Satellite readings,
when they exist, are added as a check / upgrade – never required:
  crop list + area     DES district crop area (Official) × tehsil share of the district's cropland
                       share = WorldCover cropland (data/cropland_area.csv) when present, otherwise tehsil land area weighted by
                       the satellite cropland sample points already generated (labelled)
  sowing / stage       the district's ideal window (own ICAR-CRIDA plan → nearest plan → state → India → reference) + published
                       stage tables (Inferred); a satellite sowing date upgrades the row to Observed
  weather / health     Open-Meteo last 30 days + 7-day forecast at the tehsil centre (weather.py)
  satellite columns    newest measured reading: NASA MODIS 250 m / VIIRS 500 m composite (daily, no quota) or a Sentinel-2 month
                       (weekly run) – whichever is newer, with its date and source; NDRE only from Sentinel-2
Rows written to the Sheet: crops in or near season (not harvested more than 30 days ago), covering 95 % of the district's crop area,
at most 10 per tehsil, and always the 3 largest crops (Google Sheets cell limit).
"""
import datetime as dt, os
import numpy as np
import pandas as pd
from . import config, reference as R, weather as Wx

HEADER = ['State', 'State LGD Code', 'District', 'District LGD Code', 'Tehsil', 'Tehsil LGD Code', 'Boundary Unit',
          'Crop', 'Crop Season', 'Crop Presence Status', 'Crop Identification Method', 'Crop Identification Confidence',
          'Estimated Crop Area Ha', 'Cropland Area Ha (WorldCover)', 'District Crop Area Ha (Govt/ISRO)', 'Crop Area Evidence',
          'Sowing Date Estimated', 'Sowing Date Earliest', 'Sowing Date Latest', 'Sowing Date Confidence', 'Sowing Date Evidence',
          'Satellite Crop Stage', 'Estimated Crop Stage', 'Final Crop Stage', 'Stage Phase Code', 'Stage Source',
          'Stage Observation Date', 'Growth Stage Confidence', 'Cropland Phase Reason', 'Expected Harvest Window',
          'Crop Health Status', 'Weather Signal', 'Satellite Signal', 'Key Insight',
          'NDVI', 'EVI', 'NDRE (red-edge)', 'NDMI', 'NDWI', 'Sentinel-1 VV', 'Sentinel-1 VH', 'S1 VV-VH (dB)',
          'NDVI Trend (monthly, oldest to latest)',
          'Rainfall mm', 'Rainfall Observation Period', 'Temperature',
          'Valid S2 Pixel Share', 'S2 Scenes / S1 Scenes', 'Field Verification Status', 'Geography Validation',
          'Evidence Classification', 'QC Flags', 'Overall Confidence Score', 'Model Version', 'Source', 'Processing Date', 'Run ID']
MAX_CROPS, COVER, RECENT_DAYS = 10, 0.95, 30
MAIN_SHARE = 0.30          # satellite stage check only for crops ≥ 30 % of the season's crop area (tehsil-wide reading)
GREEN = {'Germination': (0.15, 0.45), 'Vegetative': (0.30, 1), 'Flowering': (0.40, 1), 'Grain Fill/Maturity': (0.30, 1),
         'Harvest': (0, 0.55), 'Land Prep': (0, 0.40), 'Sowing': (0, 0.40), 'Off-season': (0, 0.45)}
NOT_MEASURED = 'Not measured yet – NASA satellite history for this tehsil is being filled by the daily run'
NO_NDRE = 'Needs the Sentinel-2 red-edge band – filled by the weekly Earth Engine run'
NO_RADAR = 'Radar not read – no free radar data service; Sentinel-1 is not in the low-cost weekly run (optical indices used)'


def bucket_of(row, today):
    """Current stage bucket from the Ideal_Crop_Window row's stage start dates."""
    if str(row['Final Crop Stage (current)']).startswith('Season over'):
        return 'Off-season'
    return bucket_at(row, today)


def bucket_at(row, day):
    """Stage bucket on any day of this season (used to compare a satellite month with the stage the crop had THEN)."""
    try:
        starts = [(b, dt.date.fromisoformat(str(row[f'{b} – Actual Start']))) for b in R.BUCKETS]
        harvest = dt.date.fromisoformat(str(row['Expected Harvest Date (adjusted)']))
    except ValueError:
        return 'Off-season'
    if day < starts[0][1] or day > harvest + dt.timedelta(days=20):
        return 'Off-season'
    return [b for b, d0 in starts if d0 <= day][-1]


def tehsil_shares(master, cropland, npts):
    """Tehsil share of its district's cropland → (share series, cropland ha or None, basis text)."""
    m = master.assign(tehsil_lgd=master.tehsil_lgd.astype(str), district_lgd=master.district_lgd.astype(str),
                      area=pd.to_numeric(master.area_ha, errors='coerce').fillna(0))
    if cropland is not None and len(cropland):
        c = cropland.assign(tehsil_lgd=cropland.tehsil_lgd.astype(str)).set_index('tehsil_lgd').cropland_ha
        m['w'] = m.tehsil_lgd.map(c).fillna(0)
        basis, cl = 'WorldCover cropland share of the district (satellite, static map)', m.set_index('tehsil_lgd').w
    else:
        p = npts.assign(tehsil_lgd=npts.tehsil_lgd.astype(str)).set_index('tehsil_lgd').n_points if npts is not None else None
        frac = m.tehsil_lgd.map(p).fillna(config.POINTS_PER_TEHSIL).clip(upper=config.POINTS_PER_TEHSIL) / config.POINTS_PER_TEHSIL \
            if p is not None else 1.0
        m['w'] = m.area * frac
        basis, cl = 'tehsil land-area share of the district, weighted by satellite cropland presence (sample points)', None
    tot = m.groupby('district_lgd').w.transform('sum')
    share = (m.w / tot.where(tot > 0)).fillna(1 / m.groupby('district_lgd').w.transform('size'))
    return dict(zip(m.tehsil_lgd, share)), cl, basis


def select_rows(ideal, today):
    """District rows to show: in or near season, 95 % of area, ≤ MAX_CROPS; at least the 3 largest crops per district."""
    d = ideal.copy()
    d['_area'] = pd.to_numeric(d['Crop Area (ha)'], errors='coerce').fillna(0)
    harv = pd.to_datetime(d['Expected Harvest Date (adjusted)'], errors='coerce').dt.date
    d['_near'] = ~d['Final Crop Stage (current)'].astype(str).str.startswith('Season over') | \
        harv.map(lambda h: h is not None and h == h and (today - h).days <= RECENT_DAYS)
    keep = []
    for _, g in d.sort_values('_area', ascending=False).groupby('District LGD Code', sort=False):
        near = g[g._near]
        tot, acc, take = near._area.sum(), 0, []
        for i, r in near.iterrows():
            if len(take) >= MAX_CROPS or (tot > 0 and acc >= COVER * tot):
                break
            take.append(i)
            acc += r._area
        if len(take) < 3:
            take += [i for i in g.index if i not in take][:3 - len(take)]
        keep += take
    return d.loc[keep]


def _ok(v):
    try:
        return v is not None and not np.isnan(float(v))
    except (TypeError, ValueError):
        return False


def readings(frames, nasa_vi=None, nasa_water=None, nasa_monthly=None):
    """{tehsil: dict} – the newest measured reading per tehsil from Sentinel-2 months and the NASA composites (newer wins,
    Sentinel-2 wins a tie), NDWI/NDMI from the same source when it has them else from NASA VIIRS, NDRE only from Sentinel-2,
    and the monthly NDVI series of whichever source has more months."""
    s2 = {}
    for ym in sorted(frames or {}):
        f, scale = frames[ym]
        for r in f.itertuples():
            t = str(r.tehsil_lgd)
            e = s2.setdefault(t, {'trend': []})
            v = getattr(r, 'NDVI_median', np.nan)
            if _ok(v):
                e['trend'].append(f'{v:.2f} ({dt.date(int(ym[:4]), int(ym[5:]), 1):%b-%y})')
                e.update({'date': dt.date(int(ym[:4]), int(ym[5:]), 15), 'label': f'Sentinel-2 {scale} m',
                          'scenes': f'monthly Sentinel-2 composite {ym} ({scale} m)', 'NDVI': v, 'EVI': r.EVI_median,
                          'NDRE': r.NDRE_median, 'NDWI': r.NDWI_median, 'NDMI': getattr(r, 'NDMI_median', np.nan),
                          'clear': r.clear_share})
            elif ym == max(frames):
                e['coverage'] = r.coverage
    nv, nw, nm = nasa_vi or {}, nasa_water or {}, nasa_monthly or {}
    out = {}
    for t in set(s2) | set(nv) | set(nw):
        a, n, w = s2.get(t, {}), nv.get(t), nw.get(t)
        e = {'coverage': a.get('coverage')}
        n_mid = n['date'] + dt.timedelta(days=8) if n else None
        if 'NDVI' in a and (not n or a['date'] >= n_mid):
            e.update({k: a[k] for k in ('date', 'label', 'scenes', 'NDVI', 'EVI', 'clear')})
        elif n:
            e.update({'date': n_mid, 'label': n['label'], 'NDVI': n['NDVI'], 'EVI': n['EVI'], 'clear': n['clear'],
                      'scenes': f"{n['label']} 16-day composite from {n['date']:%d-%b-%Y}, {n['n_px']} pixels ({n['basis']})"})
        if 'NDVI' in e:
            from_s2 = e['label'].startswith('Sentinel')
            for k in ('NDWI', 'NDMI'):
                if from_s2 and _ok(a.get(k)):
                    e[k], e[k + '_src'] = a[k], e['label']
                elif w and _ok(w.get(k)):
                    e[k], e[k + '_src'] = w[k], f"{w['label']} ({w['date']:%d-%b-%Y})"
        if _ok(a.get('NDRE')):
            e['NDRE'] = a['NDRE']
        nser = nm.get(t, [])
        e['trend'] = a.get('trend', []) if len(a.get('trend', [])) >= len(nser) else nser
        if n:
            e.update({k: n[k] for k in ('change_45d', 'change_from', 'vs_last_year') if k in n})
        out[t] = e
    return out


def trend_text(s):
    """'Rising (+0.12 since 02-Oct) | vs last year −0.03 | 0.41 (Jan-25) | …' – never blank."""
    head = []
    c = s.get('change_45d')
    if c is not None:
        head.append(f"{'Rising' if c > 0.05 else 'Falling' if c < -0.05 else 'Stable'} ({c:+.2f} since "
                    f"{dt.date.fromisoformat(s['change_from']):%d-%b})")
    if s.get('vs_last_year') is not None:
        head.append(f"vs same time last year {s['vs_last_year']:+.2f}")
    series = s.get('trend', [])
    if not head and not series:
        return NOT_MEASURED
    return ' | '.join(head + series)


def _r(x, n=3):
    try:
        x = float(x)
        return None if np.isnan(x) else round(x, n)
    except (TypeError, ValueError):
        return None


def insight(crop, stage_txt, bucket, health, nxt, nxt_start, timing_basis, sat_ok):
    parts = [f'{crop}: {stage_txt}.']
    if bucket != 'Off-season':
        parts.append(f'Next: {nxt} from {nxt_start}.')
    if health.startswith('At risk'):
        parts.append(health.replace('At risk – ', 'Watch: ').rstrip('.') + '.')
    if not sat_ok:
        parts.append('Stage from the district calendar; satellite check pending.')
    return ' '.join(parts)


def build(ideal, mix, master, today, run_id, version, weather=None, frames=None, cropland=None, npts=None, nasa=None):
    """→ (sheet DataFrame, report)."""
    share, cl_ha, share_basis = tehsil_shares(master, cropland, npts)
    nasa = nasa or {}
    sat = readings(frames or {}, nasa.get('vi'), nasa.get('water'), nasa.get('monthly'))
    wx = weather or {}
    md = master.assign(tehsil_lgd=master.tehsil_lgd.astype(str), district_lgd=master.district_lgd.astype(str))
    by_d = {k: g for k, g in md.groupby('district_lgd')}
    mixk = mix.assign(district_lgd=mix.district_lgd.astype(str)).set_index(['district_lgd', 'crop', 'season'])
    # cropland estimate without the WorldCover file: the district's largest single-season crop area (≈ net sown area) × share
    seas = ideal.assign(_a=pd.to_numeric(ideal['Crop Area (ha)'], errors='coerce').fillna(0))
    net = seas[seas['Crop Season'] != 'Whole Year'].groupby(['District LGD Code', 'Crop Season'])._a.sum().groupby(level=0).max()
    net = net.add(seas[seas['Crop Season'] == 'Whole Year'].groupby('District LGD Code')._a.sum(), fill_value=0)

    def rows_for(sel):
        out = []
        tot = sel.assign(_a=pd.to_numeric(sel['Crop Area (ha)'], errors='coerce').fillna(0)) \
            .groupby(['District LGD Code', 'Crop Season'])._a.sum().to_dict()
        for _, r in sel.iterrows():
            d = str(r['District LGD Code'])
            crop, season = r['Crop'], r['Crop Season']
            bucket = bucket_of(r, today)
            area_d = _r(r['Crop Area (ha)'], 1) or 0
            key = (d, crop, 'Whole Year' if crop == 'Sugarcane' else season)
            ev_area = str(mixk.loc[key, 'evidence'].iloc[0] if isinstance(mixk.loc[key, 'evidence'], pd.Series) else mixk.loc[key, 'evidence']) \
                if key in mixk.index else 'Inferred (crop list of nearest district)'
            official = ev_area.startswith('Official')
            presence = ('Reported in district statistics' if official else 'Reported in state statistics (district share estimated)'
                        if 'state' in ev_area.lower() else 'Expected from nearest district statistics')
            id_conf = 85 if official else 60 if 'state' in ev_area.lower() else 45
            win_conf = int(r['Ideal Window Confidence'])
            stage_txt = str(r['Final Crop Stage (current)'])
            sow = r['Actual Sowing Date (this season)']
            ws_txt = str(r['Ideal Sowing Window']).split(' to ')
            for t in by_d.get(d, pd.DataFrame()).itertuples():
                code = t.tehsil_lgd
                sh = share.get(code, 0)
                s = sat.get(code, {})
                w = wx.get(code, {})
                wtxt, health = Wx.signal(w, bucket if bucket != 'Off-season' else 'Off-season')
                sat_ok = 'NDVI' in s
                mid = s['date'] if sat_ok else None
                crop_share = area_d / tot.get((d, season), 0) if tot.get((d, season)) else 0
                if sat_ok and (today - mid).days <= 75 and crop_share >= MAIN_SHARE:
                    b_then = bucket_at(r, mid)                  # the stage the crop had in the satellite month
                    lo, hi = GREEN.get(b_then, (0, 1))
                    nd = float(s['NDVI'])
                    fits = lo <= nd <= hi
                    phase = (f"Cropland NDVI {nd:.2f} around {mid:%d-%b-%Y} ({s['label']}) is "
                             f"{'consistent' if fits else 'NOT consistent'} with the calendar stage then ({b_then.lower()}; "
                             f"expected NDVI {lo:.2f}–{hi:.2f}, modelled from the stage); area-wide reading, not crop-specific")
                    g_conf = min(95, win_conf + (5 if fits else -15))
                    rel = 'within' if fits else ('below' if nd < lo else 'above')
                    sat_sig = (f"NDVI {nd:.2f}, EVI {float(s['EVI']):.2f} around {mid:%d-%b-%Y} ({s['label']}, "
                               f"{float(s['clear'] or 0):.0%} clear pixels) – {rel} the expected {lo:.2f}–{hi:.2f} for "
                               f"{b_then.lower()} (expected range modelled from the crop stage)")
                else:
                    fits = None
                    phase = ('No cropland detected by satellite in this tehsil' if s.get('coverage') == 'no cropland points'
                             else f"Latest satellite reading ({mid:%d-%b-%Y}) is too old to check this season's stage"
                             if sat_ok and (today - mid).days > 75
                             else f"{crop} is {crop_share:.0%} of the season's crop area – too small to check with a tehsil-wide "
                                  f"satellite reading; stage from the district calendar" if sat_ok
                             else 'No satellite reading yet for this tehsil – stage from the district calendar only')
                    sat_sig = phase
                    g_conf = win_conf - 5
                cl = cl_ha.get(code) if cl_ha is not None else None
                cl_val = round(float(cl), 1) if cl is not None else round(float(net.get(d, 0)) * sh, 1)
                qc = [f for f in [str(r['QC Flags'])] if f and f != 'No issues']
                if fits is False:
                    qc.append('satellite greenness does not match the calendar stage – check')
                if area_d * sh < 1:
                    qc.append('crop area in this tehsil under 1 ha (district share)')
                overall = round(np.mean([id_conf, win_conf, g_conf]))
                rec = {
                    'State': t.state.title(), 'State LGD Code': str(t.state_lgd), 'District': t.district, 'District LGD Code': d,
                    'Tehsil': t.tehsil, 'Tehsil LGD Code': code, 'Boundary Unit': 'LGD sub-district (tehsil)',
                    'Crop': crop, 'Crop Season': season, 'Crop Presence Status': presence,
                    'Crop Identification Method': f'Official crop statistics ({r["Crop Area Source"].split(" – ")[0]})',
                    'Crop Identification Confidence': id_conf,
                    'Estimated Crop Area Ha': round(area_d * sh, 1),
                    'Cropland Area Ha (WorldCover)': cl_val,
                    'District Crop Area Ha (Govt/ISRO)': area_d,
                    'Crop Area Evidence': f'{ev_area}; district area × tehsil share {sh:.1%} ({share_basis})' +
                                          ('' if cl is not None else '; cropland estimated as the district net sown area × share '
                                           '(WorldCover figure replaces it after the one-off cropland step)'),
                    'Sowing Date Estimated': sow,
                    'Sowing Date Earliest': pd.to_datetime(ws_txt[0], format='%d-%b-%Y').date().isoformat(),
                    'Sowing Date Latest': pd.to_datetime(ws_txt[-1], format='%d-%b-%Y').date().isoformat(),
                    'Sowing Date Confidence': win_conf,
                    'Sowing Date Evidence': f"{r['Ideal Window Evidence']} – {r['Ideal Window Source']}",
                    'Satellite Crop Stage': ('Not observed for this crop yet – tehsil greenness ' +
                                             ('consistent with the calendar stage' if fits else 'does not match the calendar stage')
                                             if fits is not None else 'Not observed yet – calendar stage used'),
                    'Estimated Crop Stage': stage_txt, 'Final Crop Stage': stage_txt,
                    'Stage Phase Code': f'S{R.BUCKETS.index(bucket) + 1} {bucket}' if bucket in R.BUCKETS else 'S0 Off-season',
                    'Stage Source': f"Calendar sowing date + {r['Stage Table Source'].split(':')[0]} stage table (Inferred)",
                    'Stage Observation Date': today.isoformat(), 'Growth Stage Confidence': g_conf,
                    'Cropland Phase Reason': phase, 'Expected Harvest Window': r['Ideal Harvest Window'],
                    'Crop Health Status': health, 'Weather Signal': wtxt, 'Satellite Signal': sat_sig,
                    'Key Insight': insight(crop, stage_txt, bucket, health, r['Next Stage'], r['Next Stage Ideal Start'],
                                           r['Actual Dates Basis'], fits is not None),
                    'NDVI': _r(s.get('NDVI')) if sat_ok else NOT_MEASURED,
                    'EVI': _r(s.get('EVI')) if _ok(s.get('EVI')) else ('Not usable in this composite (out of range)' if sat_ok
                                                                       else NOT_MEASURED),
                    'NDRE (red-edge)': _r(s.get('NDRE')) if _ok(s.get('NDRE')) else NO_NDRE,
                    'NDMI': _r(s.get('NDMI')) if _ok(s.get('NDMI')) else NOT_MEASURED,
                    'NDWI': _r(s.get('NDWI')) if _ok(s.get('NDWI')) else NOT_MEASURED,
                    'Sentinel-1 VV': NO_RADAR, 'Sentinel-1 VH': NO_RADAR, 'S1 VV-VH (dB)': NO_RADAR,
                    'NDVI Trend (monthly, oldest to latest)': trend_text(s),
                    'Rainfall mm': _r(w.get('rain_30d_mm'), 1) if w else 'Weather reading pending',
                    'Rainfall Observation Period': w.get('period') or 'Weather reading pending',
                    'Temperature': (f"mean max {w['tmax_mean_c']:.1f} °C / mean min {w['tmin_mean_c']:.1f} °C (30 days)"
                                    if w else 'Weather reading pending'),
                    'Valid S2 Pixel Share': _r(s.get('clear'), 3) if sat_ok and _ok(s.get('clear')) else NOT_MEASURED,
                    'S2 Scenes / S1 Scenes': (f"{s['scenes']}" + (f"; NDWI/NDMI: {s['NDWI_src']}" if s.get('NDWI_src') and
                                              s['NDWI_src'] != s['label'] else '') + ' / radar not read' if sat_ok else NOT_MEASURED),
                    'Field Verification Status': 'Not field-verified',
                    'Geography Validation': ('Consistent: crop reported for this district in official statistics; sowing window '
                                             'from ' + r['Ideal Window Evidence'].lower()),
                    'Evidence Classification': ('Official (crop, area) + Inferred (stage)' if official else
                                                'Inferred (area from state statistics) + Inferred (stage)') +
                                               (' + Observed (satellite check)' if fits is not None else ''),
                    'QC Flags': '; '.join(qc) or 'No issues',
                    'Overall Confidence Score': overall, 'Model Version': version,
                    'Source': 'DES crop statistics; ICAR-CRIDA contingency plans; ' + Wx.SOURCE.split(',')[0] +
                              ('; Sentinel-2 (Copernicus)' if sat_ok and s['label'].startswith('Sentinel') else
                               '; NASA MODIS/VIIRS via ORNL DAAC' if sat_ok else ''),
                    'Processing Date': today.isoformat(), 'Run ID': run_id}
                out.append(rec)
        return out

    sel = select_rows(ideal, today)
    sheet_df = pd.DataFrame(rows_for(sel), columns=HEADER)
    rep = {'sheet_rows': len(sheet_df), 'sheet_cells': len(sheet_df) * len(HEADER), 'district_crop_rows_used': len(sel),
           'tehsils': int(sheet_df['Tehsil LGD Code'].nunique()), 'blank_cells': int(sheet_df.isna().sum().sum()),
           'with_satellite_check': int((sheet_df['Evidence Classification'].str.contains('Observed')).sum()),
           'with_weather': int((sheet_df['Rainfall mm'] != 'Weather reading pending').sum()),
           'weather_risk_rows': int(sheet_df['Crop Health Status'].str.startswith('At risk').sum())}
    return sheet_df, rep


def dominant(sheet_df):
    """Tehsil → (dominant in-season crop, season, current stage) for the index tabs (largest estimated area)."""
    if not len(sheet_df):
        return {}
    d = sheet_df.assign(_a=pd.to_numeric(sheet_df['Estimated Crop Area Ha'], errors='coerce').fillna(0),
                        _in=~sheet_df['Final Crop Stage'].str.startswith('Season over'))
    d = d.sort_values(['_in', '_a'], ascending=False).drop_duplicates('Tehsil LGD Code')
    return {r['Tehsil LGD Code']: (r['Crop'], r['Crop Season'], r['Final Crop Stage']) for _, r in d.iterrows()}
