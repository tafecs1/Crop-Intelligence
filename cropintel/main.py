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


def main(argv=None):
    p = argparse.ArgumentParser(prog='cropintel')
    p.add_argument('step', choices=['check', 'stats', 'master', 'points', 'points-status'])
    a = p.parse_args(argv)
    {'check': check, 'stats': stats, 'master': master, 'points': points, 'points-status': points_status}[a.step]()


if __name__ == '__main__':
    sys.exit(main())
