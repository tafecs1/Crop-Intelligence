"""Official district crop statistics (DES, Ministry of Agriculture & Farmers Welfare – district APY).

The official portal (data.desagri.gov.in) needs an interactive login, so the pipeline downloads the published district CSV
mirrored at global-agriculture.com ("Source: DA&FW"). Because that is a third-party copy, every download is checked:
schema, units (area in lakh ha), duplicate rows, and state totals (compared with official state figures in Phase 5).
The cleaned file is saved in the repo (data/govstats/) so each run uses a frozen, versioned copy.
"""
import hashlib, io, os, re
import pandas as pd

SOURCES = {   # crop year → URL of the DES district CSV
    '2024-25': 'https://www.global-agriculture.com/wp-content/uploads/2025/12/DES-District-Data-For-2024-25.csv',
    '2023-24': 'https://www.global-agriculture.com/wp-content/uploads/2025/03/DES-District-Data-For-2023-24.csv',
}
LAKH = 100_000
# crop groups / totals that would double-count individual crops
AGGREGATE_RE = re.compile(r'total|food ?grain|^cereals$|coarse cereals|^pulses$|^oilseeds$|nine oilseeds|^kharif|^rabi', re.I)
SEASONS = {'kharif': 'Kharif', 'rabi': 'Rabi', 'summer': 'Summer', 'whole year': 'Whole Year', 'autumn': 'Kharif',
           'winter': 'Rabi', 'total': 'Total'}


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
    out = out[out.season.ne('Total') & ~out.crop.str.contains(AGGREGATE_RE) & ~out.district.str.contains(AGGREGATE_RE)]
    out = out[out.area_ha.gt(0)].drop_duplicates(['state', 'district', 'crop', 'season'])
    return out.reset_index(drop=True)


def summary(df):
    s = df.groupby('state').agg(districts=('district', 'nunique'), crops=('crop', 'nunique'),
                                area_lakh_ha=('area_ha', lambda x: round(x.sum() / LAKH, 2))).reset_index()
    return s.sort_values('area_lakh_ha', ascending=False)


def fetch(out_dir, years=None):
    """Download, check and save each year. Returns {year: (path, rows, sha256)}. Raises if a file fails its checks."""
    import requests
    os.makedirs(out_dir, exist_ok=True)
    done = {}
    for year in years or SOURCES:
        r = requests.get(SOURCES[year], timeout=180, headers={'User-Agent': 'Mozilla/5.0 (CropIntel pipeline)'})
        r.raise_for_status()
        df = parse(r.content.decode('utf-8-sig', errors='replace'), year)
        if df.state.nunique() < 25 or len(df) < 10_000:
            raise ValueError(f'DES {year}: only {df.state.nunique()} states / {len(df)} rows – file looks incomplete')
        path = os.path.join(out_dir, f'des_district_apy_{year}.csv')
        df.to_csv(path, index=False)
        done[year] = (path, len(df), hashlib.sha256(r.content).hexdigest())
        print(f'✅ DES {year}: {len(df):,} crop rows · {df.state.nunique()} states · {df.district.nunique()} districts · '
              f'{df.crop.nunique()} crops · total area {df.area_ha.sum() / LAKH:,.1f} lakh ha')
        print(summary(df).head(40).to_string(index=False))
    return done
