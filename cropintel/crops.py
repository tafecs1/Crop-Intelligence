"""Phase 5 (part A) – official crop mix for every LGD district, all crops covered by Govt statistics.

Sources, best first (every row keeps its source and evidence class):
  1. DES district APY, latest complete year per state (food grains: cereals, millets, pulses) – `govstats.py`.
  2. DES district APY, all crops, India Data Portal mirror (oilseeds, sugarcane, cotton, jute …) – average of the latest 3 complete
     years, used only for crops missing from (1); fetched automatically when the portal allows it.
  3. DES state-wise APY, all principal crops 2020-21 … 2024-25 (latest year) – for districts / crops with no district figure.
Horticulture (fruit, vegetables, spices, plantation) is not in these statistics; that area stays "Other crops (unattributed)" later.
District names in DES files are matched to LGD codes by state + normalised name, an alias list of official renames, then a strict
fuzzy match inside the same state. Unmatched names are reported, never guessed.
"""
import difflib, io, os, re
import pandas as pd

LAKH = 100_000
STATE_URL = ('https://www.global-agriculture.com/wp-content/uploads/2025/03/'
             'Crop-Profile_-State-wise-Area-Production-Yield-of-All-Crops-2020-21-to-2024-25.csv')
IDP_RESOURCE = 'ead44f5f-6471-48ec-a488-4b5894302aaa'          # India Data Portal: district crop-wise APY (all crops)
IDP_APIS = ['https://ckandev.indiadataportal.com/api/3/action/resource_show',
            'https://indiadataportal.com/api/3/action/resource_show']
GROUPS = re.compile(r'^(?:total|cereals$|nutri|shree anna|food ?grains|pulses$|oil ?seeds|nine oilseeds)', re.I)
ANNUAL_CROPS = {'Sugarcane'}       # field duration ~10–18 months → stage by crop age, season group "Whole Year"
SEASON_GROUP = {'Kharif': 'Kharif', 'Autumn': 'Kharif', 'Winter': 'Kharif', 'Rabi': 'Rabi', 'Summer': 'Summer',
                'Whole Year': 'Whole Year'}
# official renames / spellings seen between DES and LGD (both directions are normalised before lookup)
ALIASES = {'gurgaon': 'gurugram', 'allahabad': 'prayagraj', 'faizabad': 'ayodhya', 'mewat': 'nuh', 'hoshangabad': 'narmadapuram',
           'sant ravidas nagar': 'bhadohi', 'sant ravidas nagar bhadohi': 'bhadohi', 'kheri': 'lakhimpur kheri',
           'jyotiba phule nagar': 'amroha', 'mahamaya nagar': 'hathras', 'kanshiram nagar': 'kasganj',
           'panchmahals': 'panch mahals', 'dangs': 'dang', 'the dangs': 'dang', 'kachchh': 'kutch',
           'ahmadnagar': 'ahilyanagar', 'ahmednagar': 'ahilyanagar', 'aurangabad mh': 'chhatrapati sambhajinagar',
           'osmanabad': 'dharashiv', 'gulbarga': 'kalaburagi', 'bellary': 'ballari', 'belgaum': 'belagavi',
           'bijapur kr': 'vijayapura', 'shimoga': 'shivamogga', 'tumkur': 'tumakuru', 'mysore': 'mysuru', 'chikmagalur': 'chikkamagaluru',
           'bangalore': 'bengaluru urban', 'bangalore rural': 'bengaluru rural', 'ramanagara': 'bengaluru south',
           'kanchipuram': 'kancheepuram', 'tuticorin': 'thoothukudi', 'nilgiris': 'the nilgiris', 'villupuram': 'viluppuram',
           'baleshwar': 'balasore', 'baleswar': 'balasore', 'keonjhar': 'kendujhar', 'sonepur': 'subarnapur', 'boudh': 'baudh',
           'nabarangpur': 'nabarangapur', 'jagatsinghpur': 'jagatsinghapur', 'anugul': 'angul', 'deogarh': 'debagarh',
           'east singhbhum': 'purbi singhbhum', 'west singhbhum': 'pashchimi singhbhum', 'saraikela kharsawan': 'saraikela kharsawan',
           'darjeeling': 'darjiling', 'hooghly': 'hugli', 'howrah': 'haora', 'purulia': 'puruliya', 'cooch behar': 'koch bihar',
           'north 24 parganas': 'north twenty four parganas', 'south 24 parganas': 'south twenty four parganas',
           'burdwan': 'purba bardhaman', 'medinipur east': 'purba medinipur', 'medinipur west': 'paschim medinipur',
           'kamrup metro': 'kamrup metropolitan', 'marigaon': 'morigaon', 'sibsagar': 'sivasagar', 'kamrup rural': 'kamrup',
           'lahul and spiti': 'lahaul and spiti', 'leh ladakh': 'leh', 'poonch': 'punch', 'rajouri': 'rajauri',
           'shopian': 'shupiyan', 'badgam': 'budgam', 'bandipore': 'bandipora', 'baramulla': 'baramula',
           'sas nagar': 's a s nagar', 'mohali': 's a s nagar', 'nawanshahr': 'shahid bhagat singh nagar', 'ropar': 'rupnagar',
           'ferozepur': 'firozpur', 'muktsar': 'sri muktsar sahib', 'tarn taran': 'tarn taran',
           'rangareddy': 'ranga reddy', 'medchal': 'medchal malkajgiri', 'jagitial': 'jagtial', 'komaram bheem asifabad': 'kumuram bheem asifabad',
           'ysr': 'y s r kadapa', 'kadapa': 'y s r kadapa', 'cuddapah': 'y s r kadapa', 'nellore': 'sri potti sriramulu nellore',
           'spsr nellore': 'sri potti sriramulu nellore', 'anantapur': 'ananthapuramu', 'anantapuramu': 'ananthapuramu',
           'dr b r ambedkar konaseema': 'konaseema', 'west karbi anglong': 'karbi anglong'}
# aliases valid only inside one state. Sikkim: DES still reports the four pre-2021 districts; each is mapped to the LGD district that
# holds the old headquarters (Pakyong and Soreng, carved out in 2021, have no separate figures and take the state proportions).
STATE_ALIASES = {'sikkim': {'east': 'gangtok', 'north': 'mangan', 'south': 'namchi', 'west': 'gyalshing'}}


# ---------------- name normalisation ----------------
def norm(s):
    s = str(s).lower().replace('&', ' and ')
    s = re.sub(r'\(.*?\)', ' ', s)
    s = re.sub(r'[^a-z0-9 ]', ' ', s)
    s = re.sub(r'\b(the|district|islands?|union territory|of)\b', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def state_key(s):
    k = norm(s).replace(' and ', ' ').replace(' ', '')
    if 'dadra' in k or 'daman' in k:
        return 'dnhdd'
    return {'orissa': 'odisha', 'pondicherry': 'puducherry', 'uttaranchal': 'uttarakhand', 'nctdelhi': 'delhi'}.get(k, k)


def district_key(s, state=None):
    k = norm(s)
    return STATE_ALIASES.get(state_key(state) if state else '', {}).get(k) or ALIASES.get(k, k)


def match_districts(names, master):
    """names: DataFrame [state, district] from a DES file. Returns names + district_lgd, lgd_district, match ('exact' | 'alias' |
    'fuzzy 0.xx' | 'unmatched')."""
    lgd = master[['state', 'district', 'district_lgd']].drop_duplicates('district_lgd').copy()
    lgd['sk'], lgd['dk'] = lgd.state.map(state_key), lgd.district.map(norm)
    by_state = {sk: g for sk, g in lgd.groupby('sk')}
    out = []
    for st, di in names[['state', 'district']].drop_duplicates().itertuples(index=False):
        g = by_state.get(state_key(st))
        res = (None, None, 'unmatched (state not in LGD)')
        if g is not None:
            raw, key = norm(di), district_key(di, st)
            hit = g[g.dk == raw]
            how = 'exact'
            if hit.empty:
                hit, how = g[g.dk == key], 'alias'
            if hit.empty:
                cand = difflib.get_close_matches(key, list(g.dk), n=2, cutoff=0.86)
                if cand and (len(cand) == 1 or difflib.SequenceMatcher(None, key, cand[0]).ratio()
                             - difflib.SequenceMatcher(None, key, cand[1]).ratio() > 0.05):
                    hit = g[g.dk == cand[0]]
                    how = f'fuzzy {difflib.SequenceMatcher(None, key, cand[0]).ratio():.2f}'
            res = (hit.district_lgd.iloc[0], hit.district.iloc[0], how) if len(hit) == 1 else (None, None, 'unmatched')
        out.append((st, di) + res)
    return pd.DataFrame(out, columns=['state', 'district', 'district_lgd', 'lgd_district', 'match'])


# ---------------- state-wise all crops ----------------
def parse_state_file(text):
    """Wide state file (Crop, State, Season, Area-YYYY-YY …) → tidy latest-year rows: state, crop, season, season_group,
    area_ha, year. Group totals and 'Total' seasons dropped."""
    df = pd.read_csv(io.StringIO(text))
    df.columns = [c.strip() for c in df.columns]
    years = sorted(c[5:] for c in df.columns if c.startswith('Area-'))
    if not {'Crop', 'State', 'Season'} <= set(df.columns) or not years:
        raise ValueError(f'state file columns changed: {list(df.columns)[:8]}')
    rows = []
    for y in reversed(years):                                  # newest year with a value, per state × crop × season
        sub = df[['Crop', 'State', 'Season', f'Area-{y}']].rename(columns={f'Area-{y}': 'a'})
        sub = sub.assign(a=pd.to_numeric(sub.a, errors='coerce'), year=y)
        rows.append(sub[sub.a > 0])
    df = pd.concat(rows).drop_duplicates(['Crop', 'State', 'Season'])
    df = df[(df.Season.str.strip() != 'Total') & ~df.Crop.str.strip().str.contains(GROUPS)
            & ~df.State.str.strip().isin(['All India', 'Others'])]
    out = pd.DataFrame({'state': df.State.str.strip(), 'crop': df.Crop.str.strip(), 'season': df.Season.str.strip(),
                        'area_ha': df.a * LAKH, 'year': df.year})
    out['season_group'] = out.season.map(SEASON_GROUP).fillna(out.season)
    out.loc[out.crop.isin(ANNUAL_CROPS), 'season_group'] = 'Whole Year'     # e.g. sugarcane is reported under "Kharif"
    # 'Jute & Mesta' is the sum of Jute and Mesta – keep it only where a state reports no separate figures
    sep = set(out[out.crop.isin(['Jute', 'Mesta'])].state)
    out = out[~(out.crop.eq('Jute & Mesta') & out.state.isin(sep))]
    return out.reset_index(drop=True)


# ---------------- India Data Portal: district, all crops ----------------
def parse_idp(df, n_years=3):
    """IDP district APY (long) → average area of the latest n complete years per LGD district × crop × season."""
    need = {'year', 'state_name', 'district_name', 'district_code', 'season', 'crop_name', 'area', 'area_unit'}
    if not need <= set(df.columns):
        raise ValueError(f'IDP columns changed: {sorted(df.columns)[:12]}')
    df = df.copy()
    df['area'] = pd.to_numeric(df.area, errors='coerce')
    unit = df.area_unit.astype(str).str.lower()
    df.loc[unit.str.contains('lakh'), 'area'] *= LAKH
    df.loc[unit.str.contains('thousand|000'), 'area'] *= 1000
    df['year'] = df.year.astype(str).str[:4].astype(int)
    cover = df.groupby('year').district_code.nunique()
    good = sorted(cover[cover >= 0.8 * cover.max()].index)[-n_years:]          # complete years only
    df = df[df.year.isin(good) & df.area.gt(0) & ~df.crop_name.astype(str).str.contains(GROUPS)]
    df['season'] = df.season.astype(str).str.strip().str.title()
    g = (df.groupby(['state_name', 'district_name', 'district_code', 'crop_name', 'season']).area.sum() / len(good)).reset_index()
    g = g.rename(columns={'state_name': 'state', 'district_name': 'district', 'crop_name': 'crop', 'area': 'area_ha'})
    g['year'] = f'{good[0]}-{good[-1]} avg' if good else ''
    g['season_group'] = g.season.map(SEASON_GROUP).fillna(g.season)
    return g


def fetch_idp(get):
    """Try the portal's API for the resource URL, download and parse. Returns (DataFrame or None, note)."""
    for api in IDP_APIS:
        try:
            meta = get(api, params={'id': IDP_RESOURCE}, timeout=60).json()
            url = meta['result']['url']
            r = get(url, timeout=600)
            r.raise_for_status()
            return parse_idp(pd.read_csv(io.BytesIO(r.content), low_memory=False)), f'India Data Portal ({url.split("/")[-1]})'
        except Exception as e:
            note = f'{api.split("/")[2]}: {str(e)[:120]}'
    return None, f'India Data Portal not reachable – {note}'


# ---------------- crop mix ----------------
def build_mix(master, des, state_df, idp=None):
    """One row per LGD district × season_group × crop with area_ha (official) and share within the district-season.
    Returns (mix, report)."""
    lgd_d = master[['state', 'district', 'district_lgd']].drop_duplicates('district_lgd')
    rep = {}
    # 1. DES district food grains
    m1 = match_districts(des, master)
    rep['des_districts'] = len(m1)
    rep['des_matched'] = int(m1.district_lgd.notna().sum())
    rep['des_unmatched'] = m1[m1.district_lgd.isna()][['state', 'district']].values.tolist()
    d1 = des.merge(m1[['state', 'district', 'district_lgd']], on=['state', 'district']).dropna(subset=['district_lgd'])
    d1 = (d1.groupby(['district_lgd', 'crop', 'season', 'season_group', 'year'], as_index=False).area_ha.sum()   # 2 DES names → 1 LGD
          .assign(source=lambda x: 'DES district APY ' + x.year.astype(str), evidence='Official (district)'))
    parts = [d1[['district_lgd', 'crop', 'season', 'season_group', 'area_ha', 'source', 'evidence']]]
    have = set(zip(d1.district_lgd, d1.crop.str.lower()))
    # 2. IDP district all crops – only crops the latest file does not have for that district
    if idp is not None and len(idp):
        # the portal's district_code is used only when its name agrees with the LGD name for that code (Census and LGD
        # codes overlap numerically, so a bare code join could silently attach a district to the wrong one)
        name_of = dict(zip(master.district_lgd.astype(str), master.district.map(district_key)))
        idp = idp.assign(district_code=idp.district_code.astype(str).str.replace(r'\.0$', '', regex=True))
        ok = [difflib.SequenceMatcher(None, district_key(n, s), name_of.get(c, '')).ratio() >= 0.8
              for c, n, s in zip(idp.district_code, idp.district, idp.state)]
        by_code = idp[ok].assign(district_lgd=lambda x: x.district_code)
        rest = idp[[not o for o in ok]]
        if len(rest):
            mm = match_districts(rest, master)
            rest = rest.merge(mm[['state', 'district', 'district_lgd']], on=['state', 'district']).dropna(subset=['district_lgd'])
        d2 = pd.concat([by_code, rest])
        d2 = d2[[(c, k.lower()) not in have for c, k in zip(d2.district_lgd, d2.crop)]]
        d2 = d2.assign(source=lambda x: 'DES district APY via India Data Portal, ' + x.year.astype(str), evidence='Official (district, older years)')
        parts.append(d2[['district_lgd', 'crop', 'season', 'season_group', 'area_ha', 'source', 'evidence']])
        rep['idp_districts'] = int(d2.district_lgd.nunique())
    mix = pd.concat(parts, ignore_index=True)
    # 3. state file. (a) Crops the district file never covers (oilseeds, sugarcane, cotton, jute …): district area =
    #    state area of the crop × the district's share of the state's covered-crop area in that season (all seasons for
    #    Whole-Year crops) – Inferred. A crop the district file DOES cover but a district lacks is genuinely not reported
    #    there and is never inferred (fixed 8-Dec-2026: inferring those inflated maize / bajra / soybean totals by 30–55 %).
    #    (b) Districts with no district figures at all (e.g. Chhattisgarh, Jharkhand, newer districts): state proportions only.
    mix['district_lgd'] = mix.district_lgd.astype(str)
    st = state_df.assign(sk=state_df.state.map(state_key))
    lgd_d = lgd_d.assign(sk=lgd_d.state.map(state_key), district_lgd=lgd_d.district_lgd.astype(str))
    sk_of = dict(zip(lgd_d.district_lgd, lgd_d.sk))
    covered = set(mix.crop.str.lower())                                  # crops the district statistics report
    st_cov = st[st.crop.str.lower().isin(covered)]
    st_new = st[~st.crop.str.lower().isin(covered)]
    state_cov_season = st_cov.groupby(['sk', 'season_group']).area_ha.sum().to_dict()
    state_cov_all = st_cov.groupby('sk').area_ha.sum().to_dict()
    dist_season = mix.groupby(['district_lgd', 'season_group']).area_ha.sum().to_dict()
    dist_all = mix.groupby('district_lgd').area_ha.sum().to_dict()
    extra = []
    for d in mix.district_lgd.unique():
        sk = sk_of.get(d)
        for r in st_new[st_new.sk == sk].itertuples():
            if r.season_group == 'Whole Year':
                num, den = dist_all.get(d, 0), state_cov_all.get(sk, 0)
            else:
                num, den = dist_season.get((d, r.season_group), 0), state_cov_season.get((sk, r.season_group), 0)
            if num > 0 and den > 0:
                extra.append((d, r.crop, r.season, r.season_group, r.area_ha * num / den,
                              f'DES state-wise APY {r.year}, district share of state area', 'Inferred (state crop area × district share)'))
    mix = pd.concat([mix, pd.DataFrame(extra, columns=['district_lgd', 'crop', 'season', 'season_group', 'area_ha', 'source',
                                                       'evidence'])], ignore_index=True)
    no_district_data = set(lgd_d.district_lgd) - set(mix.district_lgd)
    s_only = lgd_d[lgd_d.district_lgd.isin(no_district_data)].merge(st[['sk', 'crop', 'season', 'season_group', 'area_ha', 'year']],
                                                                    on='sk')
    s_only = s_only.assign(state_area_ha=s_only.area_ha, area_ha=None, source='DES state-wise APY ' + s_only.year.astype(str),
                           evidence='Official (state level)')
    mix = pd.concat([mix, s_only[['district_lgd', 'crop', 'season', 'season_group', 'area_ha', 'state_area_ha', 'source',
                                  'evidence']]], ignore_index=True)
    # share of each crop within district × season group (state proportions where the district has no figures)
    w = mix.area_ha.fillna(mix.get('state_area_ha'))
    mix['share'] = (w / w.groupby([mix.district_lgd, mix.season_group]).transform('sum')).round(4)
    mix['share_basis'] = mix.area_ha.notna().map({True: 'district area (official or inferred)', False: 'state official proportions'})
    mix['area_ha'] = pd.to_numeric(mix.area_ha).round(1)
    rep['lgd_districts'] = len(lgd_d)
    rep['districts_with_district_figures'] = len(set(lgd_d.district_lgd) - no_district_data)
    rep['districts_state_level_only'] = len(no_district_data)
    rep['crops'] = int(mix.crop.nunique())
    return mix.sort_values(['district_lgd', 'season_group', 'share'], ascending=[True, True, False]), rep


def national_check(mix, state_df, master):
    """Self-consistency gate: per crop, sum of district areas vs the official state totals of the same states.
    Inferred allocation must not create or lose area (±10 %)."""
    sk_of = dict(zip(master.district_lgd.astype(str), master.state.map(state_key)))
    dmix = mix.dropna(subset=['area_ha'])
    states = {sk_of.get(d) for d in dmix.district_lgd}
    ref = state_df[state_df.state.map(state_key).isin(states)].groupby('crop').area_ha.sum()
    got = dmix.groupby('crop').area_ha.sum()
    t = pd.DataFrame({'districts_lakh_ha': got.div(LAKH).round(1), 'state_official_lakh_ha': ref.div(LAKH).round(1)}).dropna()
    t = t[t.state_official_lakh_ha > 0]
    t['ratio'] = (t.districts_lakh_ha / t.state_official_lakh_ha).round(2)
    t['check'] = t.ratio.between(0.9, 1.1).map({True: 'ok', False: 'CHECK'})
    return t.sort_values('state_official_lakh_ha', ascending=False)


def coverage_report(mix):
    """Area by crop (district figures only) – printed by the stats step so totals can be compared with national figures."""
    a = mix.dropna(subset=['area_ha']).groupby('crop').area_ha.sum().div(LAKH).round(1).sort_values(ascending=False)
    return a


def run(master, des, data_dir, get):
    """Fetch the extra official sources, build the district crop mix, save it. Returns (mix, report)."""
    r = get(STATE_URL, timeout=180, headers={'User-Agent': 'Mozilla/5.0 (CropIntel pipeline)'})
    r.raise_for_status()
    state_df = parse_state_file(r.content.decode('utf-8-sig', errors='replace'))
    if state_df.state.nunique() < 28 or 'Sugarcane' not in set(state_df.crop):
        raise ValueError(f'state-wise file looks incomplete: {state_df.state.nunique()} states, crops {sorted(state_df.crop.unique())[:10]}')
    out = os.path.join(data_dir, 'govstats')
    state_df.to_csv(os.path.join(out, 'des_state_allcrops_latest.csv'), index=False)
    idp, note = fetch_idp(lambda u, **k: get(u, headers={'User-Agent': 'Mozilla/5.0 (CropIntel pipeline)'}, **k))
    if idp is not None:
        idp.to_csv(os.path.join(out, 'idp_district_allcrops_avg.csv'), index=False)
    mix, rep = build_mix(master, des, state_df, idp)
    rep['state_file'] = f'{state_df.state.nunique()} states, {state_df.crop.nunique()} crops, years {sorted(state_df.year.unique())}'
    rep['district_all_crops_source'] = note
    mix.to_csv(os.path.join(out, 'crop_mix_district.csv'), index=False)
    chk = national_check(mix, state_df, master)
    rep['national_check'] = f"{int((chk.check == 'ok').sum())} of {len(chk)} crops within ±10 % of the official state totals"
    print('🧮 district sums vs official state totals (same states):')
    print(chk.to_string())
    return mix, rep
