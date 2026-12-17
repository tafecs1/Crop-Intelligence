"""Pipeline entry point – one step per phase, run from GitHub Actions (all India only)."""
import argparse, datetime as dt, os, sys, time
from . import __version__, config, connect


def check():
    print(f'CropIntel {__version__} – connection check (all India)')
    who = connect.earth_engine(config.EE_PROJECT)
    print(f'✅ Earth Engine OK as {who} (project {config.EE_PROJECT or "from key"})')
    sid = connect.sheet_id(config.SHEET_ID_RAW)
    if not sid:
        raise SystemExit('⛔ Secret CROP_SHEET_ID is empty')
    _, sh = connect.sheets(sid)
    print(f'✅ Google Sheet OK – can edit "{sh.title}" ({len(sh.worksheets())} tabs)')


def stats():
    """Official DES district crop statistics (all India) – downloaded, checked, saved to data/govstats/."""
    from . import govstats
    done = govstats.fetch(os.path.join(config.DATA_DIR, 'govstats'))
    print('✅ Official statistics saved:', {y: f'{n:,} rows' for y, (_, n, _) in done.items()})
    # Phase 5 part A: all principal crops (state file + district all-crops portal) → crop mix per LGD district
    import pandas as pd, requests
    from . import crops
    m = pd.read_csv(config.MASTER_CSV, dtype=str)
    des = pd.read_csv(os.path.join(config.DATA_DIR, 'govstats', 'des_district_apy_latest.csv'))
    mix, rep = crops.run(m, des, config.DATA_DIR, requests.get)
    print('🌾 crop mix report:', rep)
    print('🌾 area by crop where district figures exist (lakh ha):')
    print(crops.coverage_report(mix).to_string())


def _geo():
    from . import tehsils
    gdf = tehsils.download_lgd(config.LGD_URL, os.path.join(config.WORK_DIR, 'LGD_Subdistricts.parquet'))
    return tehsils.build_master(gdf)


def master():
    from . import tehsils
    m, _, rep = _geo()
    print('📋 LGD report:', rep)
    probs = tehsils.check_master(m)
    os.makedirs(config.DATA_DIR, exist_ok=True)
    m.to_csv(config.MASTER_CSV, index=False)
    print(f'💾 {config.MASTER_CSV}: {len(m):,} tehsils, {m.state.nunique()} states, {m.district_lgd.nunique()} districts, '
          f'{m.area_ha.sum() / 1e6:.1f} Mha')
    if probs:
        raise SystemExit('⛔ Phase 2 gate failed: ' + '; '.join(probs))
    print('✅ Tehsil master passes the Phase 2 checks')


def points():
    import ee
    from . import points as P
    connect.earth_engine(config.EE_PROJECT)
    m, geo, _ = _geo()
    started = P.submit(ee, geo)
    n = len(P.batches(m.tehsil_lgd, config.POINT_BATCH))
    print(f'🚀 {len(started)} export tasks started ({n} batches in total; existing ones skipped)')
    t0 = time.time()
    while time.time() - t0 < 4.5 * 3600:                  # wait for the tasks (they also run on if this job stops)
        counts, failed = P.status(ee)
        print(time.strftime('%H:%M'), 'tasks:', counts)
        if failed:
            raise SystemExit('⛔ export failed: ' + '; '.join(f'{d}: {e[:150]}' for d, e in failed[:5]))
        if not any(k in counts for k in ('READY', 'RUNNING')):
            break
        time.sleep(300)
    points_status(m)


def points_status(m=None):
    import ee, pandas as pd
    from . import points as P
    connect.earth_engine(config.EE_PROJECT)
    m = m if m is not None else pd.read_csv(config.MASTER_CSV, dtype=str)
    counts, failed = P.status(ee)
    print('tasks:', counts, '| failed:', failed[:5])
    rep = P.check_points(ee, m, len(P.batches(m.tehsil_lgd, config.POINT_BATCH)))
    print('📍 points report:', rep)
    if rep.get('missing_batches'):
        raise SystemExit(f"⏳ {len(rep['missing_batches'])} point batches not finished yet – run step 'points-status' later")
    print('✅ Sample points ready for all batches')


def _wait_months(ee, X, months, n, hours=4.5):
    """Wait for this run's month tasks; stop early on failure. Tasks keep running in Earth Engine if the job stops."""
    t0 = time.time()
    while time.time() - t0 < hours * 3600:
        ops = X.operations(ee)
        states = {ym: X.month_state(ops, ym, n) for ym in months}
        print(time.strftime('%H:%M'), {ym: c for ym, (c, _, _) in states.items()})
        failed = [f for _, (_, _, fl) in states.items() for f in fl]
        if failed:
            raise SystemExit('⛔ export failed: ' + '; '.join(f'{d}: {e[:200]}' for d, e in failed[:5]))
        if all(set(c) == {'COMPLETED'} for c, _, _ in states.values()):
            return True
        time.sleep(300)
    return False


def _finish_months(ee, X, months, m, n):
    """Collect every finished month into data/indices/, print coverage and the quota gate."""
    ops = X.operations(ee)
    done, last_eecu = [], None
    for ym in months:
        counts, eecu_h, _ = X.month_state(ops, ym, n)
        if set(counts) != {'COMPLETED'} and not os.path.exists(X.csv_path(ym)):
            print(f'⏳ {ym}: {counts} – not finished')
            continue
        if not os.path.exists(X.csv_path(ym)):
            df = X.collect(ee, ym, m, n)
            print(f'💾 {X.csv_path(ym)}:', X.summary(df), f'| compute {eecu_h:.2f} EECU-h')
        done.append(ym)
        last_eecu = eecu_h if eecu_h > 0 else last_eecu
    if last_eecu:
        g = X.gate(last_eecu)
        print('🚦 Phase 3 quota gate:', g, f'| used by index tasks this calendar month: {X.used_this_month(ops):.2f} EECU-h')
    return done


def _setup():
    import ee, pandas as pd
    from . import extract as X, points as P
    connect.earth_engine(config.EE_PROJECT)
    m = pd.read_csv(config.MASTER_CSV, dtype=str)
    return ee, X, m, len(P.batches(m.tehsil_lgd, config.POINT_BATCH))


def extract():
    """One month for all India (default: the latest finished month; override with input MONTH=YYYY-MM)."""
    ee, X, m, n = _setup()
    ym = os.environ.get('MONTH', '').strip() or X.latest_full_month()
    X.submit(ee, ym, n)
    if not _wait_months(ee, X, [ym], n):
        raise SystemExit("⏳ still running – run step 'extract-status' later (tasks continue in Earth Engine)")
    _finish_months(ee, X, [ym], m, n)


def extract_status():
    """Collect any finished months of the last 24 and print the quota gate. Starts nothing."""
    ee, X, m, n = _setup()
    done = _finish_months(ee, X, X.month_list(X.latest_full_month(), config.HISTORY_MONTHS), m, n)
    print(f'📅 months ready: {len(done)} / {config.HISTORY_MONTHS}', done[-3:])


def backfill():
    """Fill the 24-month history, as many months as fit under 80 % of this calendar month's quota (gate must pass)."""
    ee, X, m, n = _setup()
    months = X.month_list(X.latest_full_month(), config.HISTORY_MONTHS)
    ops = X.operations(ee)
    per_month = [X.month_state(ops, ym, n)[1] for ym in months]
    measured = [e for e in per_month if e > 0]
    if not measured:
        raise SystemExit("⛔ no measured month yet – run step 'extract' first (it measures the cost of one month)")
    cost = max(measured)                                             # cautious: the most expensive month seen
    g = X.gate(cost)
    print('🚦 Phase 3 quota gate:', g)
    if not g['pass']:
        raise SystemExit('⛔ gate failed – one month of data costs more than 80 % of the free quota; back-fill not started')
    room = g['limit_h'] - X.used_this_month(ops)
    def busy(ym):
        c = X.month_state(ops, ym, n)[0]
        return any(s in c for s in ('READY', 'RUNNING', 'CANCELLING'))
    todo = [ym for ym in months if not os.path.exists(X.csv_path(ym))
            and X.month_state(ops, ym, n)[0].get('COMPLETED', 0) < n and not busy(ym)]
    take = todo[-max(0, int(room // cost)):] if room >= cost else []
    print(f'📅 missing months: {len(todo)} | budget left this calendar month: {room:.1f} EECU-h → starting {len(take)}: {take}')
    for ym in take:
        X.submit(ee, ym, n)
    if take and not _wait_months(ee, X, take, n):
        print("⏳ still running – run step 'extract-status' later")
    _finish_months(ee, X, months, m, n)
    left = len([ym for ym in months if not os.path.exists(X.csv_path(ym))])
    print(f'📅 months still missing: {left}' + (' – run backfill again next calendar month' if left else ' ✅ history complete'))


def cancel():
    """Cancel all queued / running index tasks (starts nothing)."""
    import ee
    from . import extract as X
    connect.earth_engine(config.EE_PROJECT)
    print(f'🛑 cancelled {X.cancel(ee)} index tasks')


def cropland():
    """Phase 5: one-off cropland area per tehsil (ESA WorldCover) → data/cropland_area.csv. Uses Earth Engine once."""
    import ee
    from . import cropland as CL, extract as X
    connect.earth_engine(config.EE_PROJECT)
    if os.path.exists(CL.csv_path()):
        print('✅ cropland area already saved:', CL.csv_path()); return
    m, geo, _ = _geo()
    n = len(P_batches(m))
    started = CL.submit(ee, geo, X.operations(ee, CL.TASK_PREFIX))
    print(f'🚀 cropland: {len(started)} export tasks started ({n} batches)')
    t0 = time.time()
    while time.time() - t0 < 4.5 * 3600:
        ops = X.operations(ee, CL.TASK_PREFIX)
        states = [(ops.get(CL.task_name(k)) or {}).get('state', 'NOT_STARTED') for k in range(n)]
        counts = {s: states.count(s) for s in set(states)}
        print(time.strftime('%H:%M'), counts)
        bad = [CL.task_name(k) + ': ' + ops[CL.task_name(k)]['error'][:200] for k in range(n) if states[k] in ('FAILED', 'CANCELLED')]
        if bad:
            raise SystemExit('⛔ export failed: ' + '; '.join(bad[:5]))
        if set(states) == {'COMPLETED'}:
            break
        time.sleep(300)
    else:
        raise SystemExit("⏳ still running – run step 'cropland' again later (finished batches are kept)")
    df = CL.collect(ee, m, n)
    eecu = sum(ops[CL.task_name(k)]['eecu_s'] for k in range(n)) / 3600
    print(f'💾 {CL.csv_path()}:', CL.summary(df), f'| compute {eecu:.2f} EECU-h (one-off)')


def P_batches(m):
    from . import points as P
    return P.batches(m.tehsil_lgd, config.POINT_BATCH)


def tabs():
    """Phase 4: write the six index tabs (all India, last 24 months) to the Google Sheet. No Earth Engine use."""
    import pandas as pd
    from . import extract as X, tabs as T, sheet
    m = pd.read_csv(config.MASTER_CSV, dtype=str)
    months = X.month_list(X.latest_full_month(), config.HISTORY_MONTHS)
    scale = T.choose_scale()
    if scale is None:
        raise SystemExit("⛔ no monthly index file yet – run step 'extract' first")
    frames = T.load(scale, months)
    if scale != config.SAMPLE_SCALE:
        print(f'⚠️ no {config.SAMPLE_SCALE} m months yet – building from the {scale} m readings (shown in column "Source / Resolution")')
    print(f'📅 measured months ({scale} m): {list(frames)} of {months[0]} … {months[-1]}')
    _, sh = connect.sheets(connect.sheet_id(config.SHEET_ID_RAW))
    run_id = 'RUN-' + dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime('%Y%m%d-%H%M%S')
    for idx, name in T.TAB_OF.items():
        df = T.build(idx, months, frames, m, run_id, scale)
        n = sheet.write_tab(sh, name, df)
        have = df['Valid Months (out of 24)']
        print(f'✅ {name}: {len(df):,} tehsils × {len(df.columns)} columns ({n:,} cells) | tehsils with a latest value: '
              f'{int(df["Latest Value"].notna().sum()):,} | median latest {idx}: {df["Latest Value"].median():.3f} | '
              f'months per tehsil: {int(have.min())}–{int(have.max())}')
    print(f'🧾 Run ID {run_id}')


def sources_probe():
    """Phase 6 step 1: can GitHub reach the contingency plans and Agromet bulletins, and does the Gemini key work? No EE use."""
    import requests
    from . import probe
    rep = probe.run(requests.get, requests.post, os.path.join(config.DATA_DIR, 'phase6'), os.environ.get('GEMINI_API_KEY', '').strip())
    for group in ('crida_index', 'imd'):
        print(f'🔎 {group}:')
        for f in rep[group]:
            print('   ', {k: v for k, v in f.items() if k != 'examples'}, f.get('examples', ''))
    c = rep['crida_crawl']
    print(f"🕸️ CRIDA homepage: {c.get('home_links_matching')} matching links, {c.get('home_direct_cp_pdfs')} direct plan PDFs; "
          'best pages:')
    for p in c.get('pages', []):
        print('   ', p)
    print('🧭 deep scan of index pages:')
    for d in rep['crida_deep']:
        print('   ', d)
    print('📄 contingency plan sample:', rep['crida_sample'])
    g = dict(rep['gemini'] or {})
    kept, bad = g.pop('kept', []), g.pop('rejected', [])
    print('🤖 Gemini:', g)
    for r in kept:
        print('   ✅', r)
    for r in bad:
        print('   ❌', r)


def _ist_today():
    if config.RUN_DATE:
        return dt.date.fromisoformat(config.RUN_DATE)
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()


def _read_calendars(lim):
    """Gemini reads up to `lim` more contingency plans (skipped when all are read) and the own-plan calendar is rebuilt."""
    import pandas as pd, requests
    from . import calendars as K
    m = pd.read_csv(config.MASTER_CSV, dtype=str)
    cal, rep = K.run(requests.get, requests.post, os.environ.get('GEMINI_API_KEY', '').strip(),
                     os.path.join(config.DATA_DIR, 'phase6'), m, limit=lim)
    print('📚 plans:', {k: rep[k] for k in ('plans_listed', 'plans_matched_to_lgd', 'plans_used', 'match_types')})
    print('🤖 model:', rep['model'], '| this run:', rep['extract'])
    print('🗓️ own-plan calendar:', rep['calendar'])
    left = rep['extract']['to_do'] - rep['extract']['done_now']
    print(f'➡️ plans still to read: {left}' + (' – the daily automatic run continues' if left > 0 else ' – all plans read ✅'))
    return cal, m


def calendars():
    """Phase 6 step 2: read the next batch of ICAR-CRIDA contingency plans (LIMIT, default 150)."""
    _read_calendars(int(os.environ.get('LIMIT', '').strip() or 150))


def _run_id(today):
    return f"RUN-{today:%Y%m%d}-{os.environ.get('GITHUB_RUN_ID', 'local')}"


def _build_ideal(cal, m, today):
    import pandas as pd
    from . import calendars as K, window as W
    if cal is None:
        cal, _ = K.build(os.path.join(config.DATA_DIR, 'phase6'), m)
    mix = pd.read_csv(os.path.join(config.DATA_DIR, 'govstats', 'crop_mix_district.csv'), dtype={'district_lgd': str})
    obs_f = os.path.join(config.DATA_DIR, 'phase6', 'observed_sowing_district.csv')
    obs = pd.read_csv(obs_f) if os.path.exists(obs_f) else None          # satellite sowing dates – optional upgrade
    df, rep = W.build(mix, cal, m, today, _run_id(today), obs)
    print('🪟 Ideal_Crop_Window:', rep)
    if rep['blank_cells']:
        raise SystemExit(f"⛔ {rep['blank_cells']} blank cells in Ideal_Crop_Window – not written")
    return df, mix


def ideal(cal=None, m=None):
    """Ideal_Crop_Window tab only: every district × crop × season, never blank."""
    import pandas as pd
    from . import sheet
    m = m if m is not None else pd.read_csv(config.MASTER_CSV, dtype=str)
    df, _ = _build_ideal(cal, m, _ist_today())
    _, sh = connect.sheets(connect.sheet_id(config.SHEET_ID_RAW))
    n = sheet.write_tab(sh, 'Ideal_Crop_Window', df, freeze_cols=6)
    print(f'✅ Ideal_Crop_Window written: {len(df):,} rows × {len(df.columns)} columns ({n:,} cells)')


def _collect_satellite(quiet=False):
    """Save any finished satellite months (base 100 m and 30 m) as CSV. Starts nothing; uses almost no Earth Engine compute."""
    if not os.environ.get('EE_KEY_JSON'):
        return []
    try:
        ee, X, m, n = _setup()
        ops = X.operations(ee)
        got = []
        for scale in (X.BASE_SCALE, config.SAMPLE_SCALE):
            for ym in X.month_list(X.latest_full_month(), config.HISTORY_MONTHS):
                c, eecu, _ = X.month_state(ops, ym, n, scale)
                if set(c) == {'COMPLETED'} and not os.path.exists(X.csv_path(ym, scale)):
                    df = X.collect(ee, ym, m, n, scale)
                    got.append((ym, scale))
                    print(f'🛰️ saved {ym} at {scale} m:', X.summary(df), f'| {eecu:.2f} EECU-h')
        return got
    except BaseException as e:
        if not quiet:
            print(f'⚠️ satellite collection skipped: {type(e).__name__}: {str(e)[:200]}')
        return []


def _nasa(m, today, months, minutes):
    """NASA MODIS/VIIRS: fetch what is new (within the time budget), then build the inputs for the tabs. Never fails the run."""
    import datetime as dt, requests
    from . import nasa as N
    if minutes >= 5:
        try:
            rep = N.refresh(requests.get, m, today, minutes=minutes,
                            workers=int(os.environ.get('NASA_WORKERS', '').strip() or 4))
            print('🛰️ NASA MODIS/VIIRS:', rep)
        except BaseException as e:
            print(f'⚠️ NASA refresh skipped: {type(e).__name__}: {str(e)[:200]}')
    else:
        print('⏭️ NASA refresh skipped – no time left in this run (cached readings still used)')
    st = N.load_state()
    vi, wa = st.get('vi_product'), st.get('water_product')
    out = {'tabs': [], 'vi': {}, 'water': {}, 'monthly': {}}
    try:
        for p in dict.fromkeys([x for x in (vi, wa) if x]):
            fr = N.monthly(p, months)
            if fr:
                out['tabs'].append((N.PRODUCTS[p]['label'], fr))
        if vi:
            out['vi'] = N.latest(vi)
            for ym, f in N.monthly(vi, months).items():
                lab = dt.date(int(ym[:4]), int(ym[5:]), 1).strftime('%b-%y')
                for r in f[f.NDVI_median.notna()].itertuples():
                    out['monthly'].setdefault(str(r.tehsil_lgd), []).append(f'{r.NDVI_median:.2f} ({lab})')
        if wa:
            out['water'] = N.latest(wa)
        print(f"🛰️ NASA readings: {len(out['vi']):,} tehsils with NDVI/EVI ({vi}), {len(out['water']):,} with NDWI/NDMI ({wa}); "
              f"history progress {N.progress()}")
    except BaseException as e:
        print(f'⚠️ NASA readings not used this run: {type(e).__name__}: {str(e)[:200]}')
    return out


def nasa():
    """Manual: NASA MODIS/VIIRS refresh only (no Sheet write) – up to NASA_MINUTES (default 240) minutes."""
    import pandas as pd
    from . import extract as X
    m = pd.read_csv(config.MASTER_CSV, dtype=str)
    m[['lat', 'lon']] = m[['lat', 'lon']].astype(float)
    today = _ist_today()
    _nasa(m, today, X.month_list(X.latest_full_month(today), config.HISTORY_MONTHS),
          int(os.environ.get('NASA_MINUTES', '').strip() or 240))


def auto():
    """DAILY automatic run – intelligence first, no Earth Engine compute needed:
    1 read more contingency plans (Gemini, skipped when all are read)   2 Ideal_Crop_Window
    3 weather (Open-Meteo, 1/7 of the grid per day)                     4 save any satellite months the weekly run finished
    5 NASA MODIS/VIIRS readings (no quota; time-boxed)                  6 Crop_Intelligence_Current
    7 the six index tabs with the crop columns                          8 Ideal_Crop_Window
    Every tab is rebuilt from what is available; a failing source never stops the others."""
    import time
    import pandas as pd, requests
    t0 = time.time()
    from . import current as CUR, extract as X, sheet, tabs as T, weather as Wx, __version__
    cal = m = None
    try:
        cal, m = _read_calendars(int(os.environ.get('LIMIT', '').strip() or 150))
    except BaseException as e:
        print(f'⚠️ calendar reading skipped this run: {type(e).__name__}: {str(e)[:200]}')
    m = m if m is not None else pd.read_csv(config.MASTER_CSV, dtype=str)
    today = _ist_today()
    run_id = _run_id(today)
    ideal_df, mix = _build_ideal(cal, m, today)
    try:
        wcache = Wx.refresh(requests.get, m, today)
    except BaseException as e:
        print(f'⚠️ weather refresh skipped: {type(e).__name__}: {str(e)[:200]}')
        wcache = pd.read_csv(Wx.path(), dtype={'cell': str}) if os.path.exists(Wx.path()) else pd.DataFrame()
    _collect_satellite()
    months = X.month_list(X.latest_full_month(today), config.HISTORY_MONTHS)
    frames = T.load_best(months)
    left = 270 - (time.time() - t0) / 60 - 30           # job limit 300 min; keep 30 min for building and writing the Sheet
    mm = m.assign(lat=m.lat.astype(float), lon=m.lon.astype(float))
    nz = _nasa(mm, today, months, int(min(left, int(os.environ.get('NASA_MINUTES', '').strip() or 180))))
    cl_path = os.path.join(config.DATA_DIR, 'cropland_area.csv')
    npts_path = os.path.join(config.DATA_DIR, 'points_per_tehsil.csv')
    cur_df, rep = CUR.build(ideal_df, mix, m, today, run_id, __version__, weather=Wx.for_tehsils(m, wcache), frames=frames,
                            cropland=pd.read_csv(cl_path, dtype={'tehsil_lgd': str}) if os.path.exists(cl_path) else None,
                            npts=pd.read_csv(npts_path, dtype={'tehsil_lgd': str}) if os.path.exists(npts_path) else None,
                            nasa=nz)
    print('🌾 Crop_Intelligence_Current:', rep)
    if rep['blank_cells']:
        raise SystemExit(f"⛔ {rep['blank_cells']} blank cells in Crop_Intelligence_Current – not written")
    crops = CUR.dominant(cur_df)
    _, sh = connect.sheets(connect.sheet_id(config.SHEET_ID_RAW))
    n = sheet.write_tab(sh, 'Crop_Intelligence_Current', cur_df, freeze_cols=8)
    print(f'✅ Crop_Intelligence_Current: {len(cur_df):,} rows × {len(cur_df.columns)} columns ({n:,} cells)')
    for idx, name in T.TAB_OF.items():
        df = T.build(idx, months, frames, m, run_id, crops=crops, nasa=nz['tabs'])
        n = sheet.write_tab(sh, name, df, freeze_cols=9)
        print(f'✅ {name}: {len(df):,} tehsils | with a latest value: {int(df["Latest Value"].notna().sum()):,} | '
              f'{df["Month Sources"].iloc[0]}')
    n = sheet.write_tab(sh, 'Ideal_Crop_Window', ideal_df, freeze_cols=6)
    print(f'✅ Ideal_Crop_Window: {len(ideal_df):,} rows | 🧾 {run_id}')


def satellite():
    """WEEKLY satellite run (low cost, optional): save finished months, then start the next months that fit the free quota –
    missing months at the 100 m baseline first (newest first), then 30 m upgrades. Never waits; the daily run picks results up.
    Earth Engine trouble (restricted mode, quota) is logged and the run ends cleanly."""
    try:
        ee, X, m, n = _setup()
    except BaseException as e:
        print(f'⚠️ Earth Engine not reachable – nothing started: {type(e).__name__}: {str(e)[:200]}')
        return
    _collect_satellite()
    ops = X.operations(ee)
    months = X.month_list(X.latest_full_month(), config.HISTORY_MONTHS)
    have = lambda ym, s: os.path.exists(X.csv_path(ym, s))

    def state(ym, s):
        c = X.month_state(ops, ym, n, s)[0]
        return 'busy' if any(k in c for k in ('READY', 'RUNNING', 'CANCELLING')) else 'done' if set(c) == {'COMPLETED'} else 'todo'
    cost = {}
    for s in (X.BASE_SCALE, config.SAMPLE_SCALE):
        measured = [X.month_state(ops, ym, n, s)[1] for ym in months]
        measured = [e for e in measured if e > 0]
        cost[s] = max(measured) if measured else None
    used = X.used_this_month(ops)
    take = X.plan_week(months, have, state, cost, used)
    print(f'🛰️ cost per month (EECU-h): {cost} | used this calendar month: {used:.1f} of 120 | starting: {take}')
    for ym, s in take:
        try:
            X.submit(ee, ym, n, s)
        except BaseException as e:
            print(f'⚠️ {ym} {s} m not started: {type(e).__name__}: {str(e)[:200]}')
            break
    base_have = sum(have(ym, X.BASE_SCALE) or have(ym, config.SAMPLE_SCALE) for ym in months)
    fine_have = sum(have(ym, config.SAMPLE_SCALE) for ym in months)
    print(f'📅 months with values: {base_have}/{len(months)} | at 30 m: {fine_have}/{len(months)}')


def probe():
    """v5.7.1: can GitHub reach NASA MODIS/VIIRS, ISRO VEDAS and AIKosh; speed and limits. No Sheet, EE or Gemini use."""
    import requests
    from . import nasa_probe as NP
    rep = NP.run(requests.get, os.path.join(config.DATA_DIR, 'probe'))
    o = rep['ornl']
    pr = o['products']
    print(f"🛰️ NASA ORNL service: status {pr.get('status')}, {pr.get('n_products')} products; ours available: {pr.get('available')}")
    for prod in NP.CANDIDATES:
        i = o.get(prod)
        if not i:
            continue
        d, sa, sb = i['dates'], i.get('subset_all_bands', {}), i.get('subset_one_band', {})
        print(f"   {prod} ({i['about']}): dates {d.get('n_dates')} [{d.get('first')} → {d.get('last')}] | "
              f"bands {len(i['bands'].get('bands', []))} | subset all-bands: status {sa.get('status')}, "
              f"{len(sa.get('bands_returned', []))} bands, {sa.get('pixels_per_record')} px, {sa.get('secs')} s | "
              f"one band: status {sb.get('status')}, {sb.get('secs')} s")
    for k in ('speed_sequential', 'speed_parallel_4'):
        if k in o:
            print(f'⏱️ {k}: {o[k]}')
    if 'estimate' in o:
        print(f"📐 history estimate: {o['estimate']}")
    for name in ('vedas', 'aikosh'):
        for r in rep[name]:
            print(f'🇮🇳 {name}: {r}')
    print('💾 saved data/probe/report.json')


STEPS = {'check': check, 'stats': stats, 'master': master, 'points': points, 'points-status': points_status,
         'extract': extract, 'extract-status': extract_status, 'backfill': backfill, 'cancel': cancel, 'tabs': tabs, 'cropland': cropland, 'sources-probe': sources_probe,
         'calendars': calendars, 'ideal': ideal, 'auto': auto, 'satellite': satellite, 'probe': probe, 'nasa': nasa}


def main(argv=None):
    p = argparse.ArgumentParser(prog='cropintel')
    p.add_argument('step', choices=list(STEPS))
    a = p.parse_args(argv)
    STEPS[a.step]()


if __name__ == '__main__':
    sys.exit(main())
