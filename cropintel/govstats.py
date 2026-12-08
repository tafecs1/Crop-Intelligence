"""Official district crop statistics (DES, Ministry of Agriculture & Farmers Welfare – district APY).

The official portal (data.desagri.gov.in) needs an interactive login, so the pipeline downloads the published district CSV
mirrored at global-agriculture.com ("Source: DA&FW"). Because that is a third-party copy, every download is checked:
schema, units (area in lakh ha), duplicate rows, and state totals (compared with official state figures in Phase 5).
The cleaned file is saved in the repo (data/govstats/) so each run uses a frozen, versioned copy.
"""
import hashlib, io, os, re
import pandas as pd

SOURCES = {   # crop year → URL of the DES district CSV (newest first)
    '2024-25': 'https://www.global-agriculture.com/wp-content/uploads/2025/12/DES-District-Data-For-2024-25.csv',
    '2023-24': 'https://www.global-agriculture.com/wp-content/uploads/2025/03/DES-District-Data-For-2023-24.csv',
}
# The mirror's "All India 2024-25" file holds Punjab only (checked 7 Dec 2026), so 2023-24 is the required all-India
# baseline. Newer years are used state by state, only where they are complete for that state.
BASELINE_YEAR = '2023-24'
# The file covers principal crops only (~7 per district), so ~5,000 rows is normal for all India (2023-24: 32 states,
# 4,933 rows). Completeness = most states present and a national area in the right range.
MIN_STATES, MIN_ROWS, MIN_AREA_LAKH_HA = 28, 3_000, 800
LAKH = 100_000
# crop groups / totals that would double-count individual crops
# ('Shree Anna /Nutri Cereals' = Jowar + Bajra + Ragi + Small Millets – it was double-counted before 8-Dec-2026)
AGGREGATE_RE = re.compile(r'total|food ?grain|^cereals$|coarse cereals|shree anna|nutri|^pulses$|^oil ?seeds$|nine oilseeds|'
                          r'^kharif|^rabi', re.I)
# Season labels are kept as published (Assam/Bengal/Odisha report Autumn/Winter/Summer rice separately – merging them
# into Kharif/Rabi would lose rows). season_group gives the broad Kharif / Rabi / Summer / Whole Year class.
SEASONS = {'kharif': 'Kharif', 'rabi': 'Rabi', 'summer': 'Summer', 'whole year': 'Whole Year', 'autumn': 'Autumn',
           'winter': 'Winter', 'total': 'Total'}
SEASON_GROUP = {'Kharif': 'Kharif', 'Autumn': 'Kharif', 'Winter': 'Kharif', 'Rabi': 'Rabi', 'Summer': 'Summer',
                'Whole Year': 'Whole Year'}


def parse(text, year):
    """Raw DES CSV text → tidy rows: state, district, crop, season, area_ha, production_t, yield_kg_ha, year."""
    df = pd.read_csv(io.StringIO(text))
    df.columns = [c.strip() for c in df.columns]
    need = {'State', 'District', 'Crop', 'Season', f'Area-{year}'}
    missing = need - set(df.columns)
    if missing:
        raise ValueError(f'DES {year}: columns changed – missing {sorted(missing)}; got {list(df.columns)}')
    out = pd.DataFrame({
        'state': df['State'].astype(str).str.strip(), 'district': df['District'].astype(str).str.strip(),
        'crop': df['Crop'].astype(str).str.strip(),
        'season': df['Season'].astype(str).str.strip().str.lower().map(lambda s: SEASONS.get(s, s.title())),
        'area_ha': pd.to_numeric(df[f'Area-{year}'], errors='coerce') * LAKH,
        'production_t': pd.to_numeric(df.get(f'Production-{year}'), errors='coerce') * LAKH,
        'yield_kg_ha': pd.to_numeric(df.get(f'Yield-{year}'), errors='coerce'),
        'year': year})
    out.insert(4, 'season_group', out.season.map(SEASON_GROUP).fillna(out.season))
    out = out[out.season.ne('Total') & ~out.crop.str.contains(AGGREGATE_RE) & ~out.district.str.contains(AGGREGATE_RE)]
    out = out[out.area_ha.gt(0)].drop_duplicates(['state', 'district', 'crop', 'season'])
    return out.reset_index(drop=True)


def summary(df):
    s = df.groupby('state').agg(districts=('district', 'nunique'), crops=('crop', 'nunique'),
                                area_lakh_ha=('area_ha', lambda x: round(x.sum() / LAKH, 2))).reset_index()
    return s.sort_values('area_lakh_ha', ascending=False)


def latest_by_state(frames):
    """{year: df} → one table using, for each state, the newest year that has data for it (year column kept)."""
    out, seen = [], set()
    for year in sorted(frames, reverse=True):
        df = frames[year]
        new = df[~df.state.isin(seen)]
        out.append(new)
        seen |= set(new.state)
    return pd.concat(out, ignore_index=True)


def fetch(out_dir, years=None):
    """Download, check and save each year, then a combined latest-per-state file.
    The baseline year must be all India (else the run fails); other years are kept for the states they cover.
    Returns {name: (path, rows, sha256)}."""
    import requests
    os.makedirs(out_dir, exist_ok=True)
    done, frames = {}, {}
    for year in years or SOURCES:
        try:
            r = requests.get(SOURCES[year], timeout=180, headers={'User-Agent': 'Mozilla/5.0 (CropIntel pipeline)'})
            r.raise_for_status()
            df = parse(r.content.decode('utf-8-sig', errors='replace'), year)
        except Exception as e:
            if year == BASELINE_YEAR:
                raise
            print(f'⚠️ DES {year}: not usable ({e}) – skipped')
            continue
        all_india = (df.state.nunique() >= MIN_STATES and len(df) >= MIN_ROWS
                     and df.area_ha.sum() / LAKH >= MIN_AREA_LAKH_HA)
        if year == BASELINE_YEAR and not all_india:
            raise ValueError(f'DES {year}: only {df.state.nunique()} states / {len(df)} rows / '
                             f'{df.area_ha.sum() / LAKH:,.0f} lakh ha – baseline file looks incomplete')
        path = os.path.join(out_dir, f'des_district_apy_{year}.csv')
        df.to_csv(path, index=False)
        frames[year] = df
        done[year] = (path, len(df), hashlib.sha256(r.content).hexdigest())
        cover = 'all India' if all_india else 'PARTIAL – ' + ', '.join(sorted(df.state.unique()))
        print(f'✅ DES {year} ({cover}): {len(df):,} crop rows · {df.state.nunique()} states · '
              f'{df.district.nunique()} districts · {df.crop.nunique()} crops · area {df.area_ha.sum() / LAKH:,.1f} lakh ha')
    latest = latest_by_state(frames)
    path = os.path.join(out_dir, 'des_district_apy_latest.csv')
    latest.to_csv(path, index=False)
    done['latest'] = (path, len(latest), hashlib.sha256(latest.to_csv(index=False).encode()).hexdigest())
    print(f'✅ Latest per state: {len(latest):,} rows · {latest.state.nunique()} states · years used '
          f'{latest.groupby("year").state.nunique().to_dict()} · area {latest.area_ha.sum() / LAKH:,.1f} lakh ha')
    print(summary(latest).head(40).to_string(index=False))
    return done

