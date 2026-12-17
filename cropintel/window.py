"""Ideal_Crop_Window tab – one row per LGD district × crop × season, never blank.

Rows: every district × crop × season in the official crop mix (DES; data/govstats/crop_mix_district.csv). A district the
statistics do not cover takes the crop list of its nearest district (labelled).

Sowing window – first source that has the crop × season:
  1 the district's own ICAR-CRIDA contingency plan                     Official plan (AI-read, dates parsed in code)
  2 nearest district plan in the same state within 150 km              Inferred – nearest plan
  3 median window of all plans in the state                            Inferred – state median
  4 median window of all plans in India                                Inferred – India median
  5 reference calendar (reference.REF_SOW)                             Reference
Duration and stage timings: reference.py (published tables / FAO-56 shares). Satellite sowing dates, when a file of them exists
(data/phase6/observed_sowing_district.csv), replace the calendar expectation in the 'Actual' columns; otherwise those columns
hold the date expected from the window, and 'Actual Dates Basis' says so.
"""
import datetime as dt, os
import numpy as np, pandas as pd
from . import calendars as K, reference as R

ANCHOR = {'Kharif': (3, 1), 'Rabi': (8, 1), 'Summer': (11, 1), 'Whole Year': (8, 1)}   # season year starts here
CONF = {1: 90, 3: 60, 4: 50, 5: 40}
NEAR_KM = 150
_LAST = {m: (dt.date(2001, m % 12 + 1, 1) - dt.timedelta(days=1)).day for m in range(1, 13)}


def _anchor(season, year):
    m, d = ANCHOR.get(season, (3, 1))
    return dt.date(year, m, d)


def offsets(sm, sw, em, ew, season):
    """(month, week) window → (start, end) days after the season anchor (end ≥ start)."""
    a = _anchor(season, 2001)
    s = (dt.date(2001, sm, 1 + 7 * (int(sw) - 1)) - a).days % 365
    e_day = _LAST[em] if int(ew) >= 4 else 7 * int(ew)
    e = (dt.date(2001, em, e_day) - a).days % 365
    return s, e + 365 if e < s else e


def _fmt(d):
    return f'{d:%d-%b-%Y}'


def _iso(d):
    return d.isoformat()


LATE = r'\blate|delayed|contingen|very late|staggered'
MIN_STATE_PLANS = 3        # a state median needs at least this many district plans with the crop


def own_windows(cal):
    """Own-plan calendar rows → one window per district × crop × season: union of the normal / timely farming situations
    (irrigated, rainfed, upland …); 'late sown' rows are kept as a note, not stretched into the ideal window."""
    if not len(cal):
        return pd.DataFrame(columns=['district_lgd', 'crop', 'season', 's', 'e', 'text', 'situation', 'url', 'plan_date', 'page', 'flags'])
    rows = []
    for (d, c, se), g in cal.groupby(['district_lgd', 'crop', 'season']):
        late = g.farming_situation.fillna('').str.contains(LATE, case=False) | g.sowing_window_text.fillna('').str.contains(LATE, case=False)
        main = g[~late] if (~late).any() else g          # the normal / timely window; late-sowing rows only noted
        oo = [offsets(r.sowing_start_month, r.sowing_start_week, r.sowing_end_month, r.sowing_end_week, se) for r in main.itertuples()]
        late_txt = ' | '.join(dict.fromkeys(g[late].sowing_window_text.astype(str))) if late.any() and (~late).any() else ''
        sits = sorted({str(x).strip() for x in g.farming_situation.fillna('') if str(x).strip()})
        rows.append({'district_lgd': str(d), 'crop': c, 'season': se, 's': min(o[0] for o in oo), 'e': max(o[1] for o in oo),
                     'text': ' | '.join(dict.fromkeys(f"{t}" + (f' ({fs})' if str(fs).strip() and str(fs) != 'nan' else '')
                                                       for t, fs in zip(g.sowing_window_text, g.farming_situation.fillna('')))),
                     'situation': ', '.join(sits) or 'As stated in plan (single situation)',
                     'url': g.source_url.iloc[0], 'plan_date': g.plan_date.iloc[0], 'page': g.pdf_page.dropna().iloc[0]
                     if g.pdf_page.notna().any() else None, 'plan_district': g.plan_district.iloc[0] if 'plan_district' in g else '',
                     'flags': '; '.join(sorted({f for f in g['flags'].fillna('') if f} |
                                               ({f'late-sowing window in plan (not used as ideal): {late_txt}'} if late_txt else set())))})
    return pd.DataFrame(rows)


def resolve(dist, crop, season, own, near, state_of, st_med, in_med):
    """→ dict(s, e, level, source text, evidence, conf, text, situation, flags)."""
    k = (dist, crop, season)
    if k in own:
        w = own[k]
        pg = f", p.{int(w['page'])}" if w.get('page') == w.get('page') and w.get('page') is not None else ''
        yr = f" ({str(w['plan_date'])[:4]})" if w.get('plan_date') and str(w['plan_date']) != 'nan' else ''
        return dict(s=w['s'], e=w['e'], level=1, conf=CONF[1], evidence='Official plan (AI-read, dates parsed in code)',
                    source=f"ICAR-CRIDA District Contingency Plan – {w.get('plan_district') or dist}{yr}{pg}; {w['url']}",
                    text=w['text'], situation=w['situation'], flags=w['flags'])
    for donor, km, dname in near.get(dist, []):
        w = own.get((donor, crop, season))
        if w is not None:
            return dict(s=w['s'], e=w['e'], level=2, conf=max(65, 85 - km // 10), evidence='Inferred – nearest district plan',
                        source=f"Nearest ICAR-CRIDA plan: {dname} ({km} km, same state); {w['url']}",
                        text=w['text'], situation=w['situation'], flags=f'window from {dname} plan ({km} km)')
    m = st_med.get((state_of.get(dist), crop, season))
    if m:
        return dict(s=m[0], e=m[1], level=3, conf=CONF[3], evidence='Inferred – state median of ICAR-CRIDA plans',
                    source=f'Median of {m[2]} ICAR-CRIDA district plans in {state_of.get(dist)}', text=f'State median of {m[2]} plans',
                    situation='All situations (state median)', flags='')
    m = in_med.get((crop, season))
    if m:
        return dict(s=m[0], e=m[1], level=4, conf=CONF[4], evidence='Inferred – India median of ICAR-CRIDA plans',
                    source=f'Median of {m[2]} ICAR-CRIDA district plans across India', text=f'India median of {m[2]} plans',
                    situation='All situations (India median)', flags='')
    (sm, sw, em, ew), src = R.ref_sowing(crop, season)
    s, e = offsets(sm, sw, em, ew, season)
    return dict(s=s, e=e, level=5, conf=CONF[5], evidence='Reference calendar', source=src,
                text=f'Reference window (no plan in India lists {crop} – {season})', situation='All situations (reference)', flags='')


def _medians(ow, key_fn, min_n=1):
    out = {}
    for k, g in ow.groupby(key_fn):
        if len(g) >= min_n:
            out[k] = (int(np.median(g.s)), int(max(np.median(g.e), np.median(g.s))), len(g))
    return out


def _occurrence(season, s, e, today):
    """Latest season occurrence whose land preparation (start − 21 d) has begun by `today` → (window start, window end)."""
    for y in (today.year + 1, today.year, today.year - 1, today.year - 2):
        a = _anchor(season, y)
        ws = a + dt.timedelta(days=int(s))
        if ws - dt.timedelta(days=21) <= today:
            return ws, a + dt.timedelta(days=int(e))
    a = _anchor(season, today.year - 2)
    return a + dt.timedelta(days=int(s)), a + dt.timedelta(days=int(e))


def build(mix, cal, master, today, run_id, observed=None):
    """→ DataFrame in the Ideal_Crop_Window layout + report."""
    ow = own_windows(cal)
    own = {(r['district_lgd'], r['crop'], r['season']): r for r in ow.to_dict('records')}
    md = master.drop_duplicates('district_lgd').assign(district_lgd=lambda x: x.district_lgd.astype(str))
    state_of = dict(zip(md.district_lgd, md.state))
    ow = ow.assign(state=ow.district_lgd.map(state_of))
    st_med, in_med = _medians(ow, ['state', 'crop', 'season'], MIN_STATE_PLANS), _medians(ow, ['crop', 'season'])
    cent = K.centroids(master).assign(district_lgd=lambda x: x.district_lgd.astype(str)).set_index('district_lgd')
    have = set(ow.district_lgd)
    near = {}
    for d in md.district_lgd:
        if d not in cent.index:
            continue
        r = cent.loc[d]
        cand = sorted((round(K.km(r.lat, r.lon, cent.at[o, 'lat'], cent.at[o, 'lon'])), o) for o in have
                      if o != d and o in cent.index and cent.at[o, 'state'] == r.state)
        near[d] = [(o, k, cent.at[o, 'district']) for k, o in cand if k <= NEAR_KM]
    obs = {}
    if observed is not None and len(observed):
        obs = {(str(r.district_lgd), r.crop, r.season): pd.Timestamp(r.sowing_date).date() for r in observed.itertuples()}

    mix = mix.assign(district_lgd=mix.district_lgd.astype(str))
    mix = mix.assign(season=np.where(mix.crop.isin(['Sugarcane']), 'Whole Year', mix.season))
    # districts the statistics do not cover → crop list of the nearest covered district (labelled)
    covered = set(mix.district_lgd)
    extra = []
    for d in sorted(set(md.district_lgd) - covered):
        if d not in cent.index:
            continue
        r = cent.loc[d]
        cand = sorted((K.km(r.lat, r.lon, cent.at[o, 'lat'], cent.at[o, 'lon']), o) for o in covered if o in cent.index)
        if cand:
            k, o = cand[0]
            extra.append(mix[mix.district_lgd == o].assign(
                district_lgd=d, area_ha=np.nan, evidence=f'Inferred – crop list of nearest district {cent.at[o, "district"]} '
                                                         f'({round(k)} km); no official figures for this district'))
    if extra:
        mix = pd.concat([mix] + extra, ignore_index=True)

    # crops known only at state level: district area = state official area × district share of the state's geographic area
    geo = master.assign(a=pd.to_numeric(master.area_ha, errors='coerce'), district_lgd=master.district_lgd.astype(str))
    d_geo = geo.groupby('district_lgd').a.sum()
    s_geo = geo.groupby('state').a.sum()
    est = {d: d_geo.get(d, np.nan) / s_geo.get(state_of.get(d), np.nan) for d in md.district_lgd}

    rows, levels = [], []
    for m in mix.itertuples():
        d, crop, season = m.district_lgd, m.crop, m.season
        w = resolve(d, crop, season, own, near, state_of, st_med, in_med)
        levels.append(w['level'])
        (dmin, dmax), dur_src = R.duration(crop, season)
        dmid = round((dmin + dmax) / 2)
        table, st_src = R.stages(crop, dmid)
        ws, we = _occurrence(season, w['s'], w['e'], today)
        sow_mid = ws + (we - ws) / 2
        o = obs.get((d, crop, season))
        actual = o or sow_mid
        basis = 'Observed – satellite sowing date' if o else 'Expected from the ideal window (no satellite sowing date yet)'
        dev = (actual - sow_mid).days
        status = ('Late' if dev > 7 else 'Early' if dev < -7 else 'On Time') if o else 'On Time (calendar expectation)'
        harvest = actual + dt.timedelta(days=dmid)
        das = (today - actual).days
        starts = [(b, n, actual + dt.timedelta(days=s0)) for b, n, s0 in table]
        if today < ws:
            cur = 0
        elif today < actual and today <= we:
            cur = 1
        else:
            cur = max(i for i, (_, _, d0) in enumerate(starts) if d0 <= today)
        over = today > harvest + dt.timedelta(days=20)
        nxt_ws, nxt_we = _occurrence(season, w['s'], w['e'], ws + dt.timedelta(days=400))
        if over:
            stage = f'Season over – harvested by about {_fmt(harvest)}; next sowing {_fmt(nxt_ws)} to {_fmt(nxt_we)}'
            nxt_name, nxt_start, nxt_b = 'Land preparation (next season)', nxt_ws - dt.timedelta(days=21), 'Land Prep'
        else:
            stage = f'{starts[cur][1]} (day {das} after sowing)' if das >= 0 else starts[cur][1]
            if cur + 1 < len(starts):
                nb, nn, _ = starts[cur + 1]
                nxt_name, nxt_b = nn, nb
                nxt_start = max(today, actual + dt.timedelta(days=table[cur + 1][2]))   # this season's expected start
            else:
                nxt_name, nxt_start, nxt_b = 'Land preparation (next season)', nxt_ws - dt.timedelta(days=21), 'Land Prep'
        days_to_h = max(0, (harvest - today).days)
        flags = [f for f in [w['flags']] if f]
        if crop == 'Sugarcane':
            flags.append("Sugarcane: 'Flowering' columns hold the grand-growth phase (cane is harvested before flowering)")
        if str(getattr(m, 'evidence', '')).startswith('Inferred – crop list'):
            flags.append(m.evidence)
        area = getattr(m, 'area_ha', np.nan)
        area_src = f"{getattr(m, 'source', '')} – {getattr(m, 'evidence', '')}".strip(' –')
        if area != area:
            sa = pd.to_numeric(getattr(m, 'state_area_ha', np.nan), errors='coerce')
            area = sa * est.get(d, np.nan) if sa == sa else np.nan
            area_src = (f"Inferred – {getattr(m, 'source', 'DES state-wise APY')} state area × district share of state geographic "
                        f"area (refined by satellite cropland when available)")
        rec = {'State': master_state(md, d), 'State LGD Code': master_col(md, d, 'state_lgd'), 'District': master_col(md, d, 'district'),
               'District LGD Code': d, 'Crop': crop, 'Crop Season': season,
               'Crop Area (ha)': 0 if area != area else (round(float(area), 2) if area < 10 else round(float(area))),
               'Crop Area Source': area_src if area == area else 'No area figure in official statistics for this crop here (0 = not reported)',
               'Final Crop Stage (current)': stage,
               'Stage Basis': ('Observed sowing date + ' if o else 'Ideal-window sowing date + ') + 'crop stage table',
               'Ideal Window Source': w['source'], 'Ideal Window Evidence': w['evidence'], 'Ideal Window Confidence': w['conf'],
               'Plan Sowing Window (as written)': w['text'], 'Farming Situation': w['situation'],
               'Ideal Sowing Window': f'{_fmt(ws)} to {_fmt(we)}',
               'Ideal Harvest Window': f'{_fmt(ws + dt.timedelta(days=dmin))} to {_fmt(we + dt.timedelta(days=dmax))}',
               'Ideal Crop Duration Days': dmid, 'Duration Range Days': f'{dmin}-{dmax}', 'Duration Source': dur_src,
               'Actual Sowing Date (this season)': _iso(actual), 'Actual Dates Basis': basis,
               'Sowing Deviation Days (+ late / − early)': dev, 'Overall Timing Status (Early / On Time / Late)': status,
               'Expected Harvest Date (adjusted)': _iso(harvest), 'Days to Harvest': days_to_h,
               'Next Stage': nxt_name, 'Next Stage Ideal Start': _iso(nxt_start),
               'Machinery Need – Next Stage (Tillage / Seeding / Spraying / Harvesting / None)': R.MACHINERY[nxt_b]}
        for i, (b, n, s0) in enumerate(table):
            i_start = ws + dt.timedelta(days=s0)
            if b == 'Land Prep':
                i_end = ws - dt.timedelta(days=1)
            elif b == 'Sowing':
                i_end = we
            elif b == 'Harvest':
                i_start, i_end = ws + dt.timedelta(days=dmin), we + dt.timedelta(days=dmax)
            else:
                i_end = we + dt.timedelta(days=table[i + 1][2] - 1)
            a_start = actual + dt.timedelta(days=s0)
            rec[f'{b} – Ideal Start'] = _iso(i_start)
            rec[f'{b} – Ideal End'] = _iso(i_end)
            rec[f'{b} – Actual Start'] = _iso(a_start)
            rec[f'{b} – Deviation Days'] = (a_start - (sow_mid + dt.timedelta(days=s0))).days
        rec['Stage Table Source'] = st_src
        rec['QC Flags'] = '; '.join(flags) or 'No issues'
        rec['Run Date'] = _iso(today)
        rec['Run ID'] = run_id
        rows.append(rec)
    df = pd.DataFrame(rows)
    lv = pd.Series(levels).value_counts().to_dict() if levels else {}
    rep = {'rows': len(df), 'districts': int(df['District LGD Code'].nunique()) if len(df) else 0,
           'from_own_plan': lv.get(1, 0), 'from_nearest_plan': lv.get(2, 0), 'from_state_median': lv.get(3, 0),
           'from_india_median': lv.get(4, 0), 'from_reference': lv.get(5, 0),
           'blank_cells': int(df.drop(columns=['Crop Area (ha)']).isna().sum().sum()) if len(df) else 0,
           'districts_without_official_crops': len(extra)}
    return df, rep


_MD = {}


def master_col(md, d, col):
    key = id(md)
    if key not in _MD:
        _MD.clear()
        _MD[key] = md.set_index('district_lgd').astype(str).to_dict('index')
    return _MD[key].get(d, {}).get(col, '')


def master_state(md, d):
    return master_col(md, d, 'state').title()
