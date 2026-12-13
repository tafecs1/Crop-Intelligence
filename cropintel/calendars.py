"""Phase 6 step 2 – district crop calendars from the ICAR-CRIDA District Agriculture Contingency Plans (all India).

1. plan_index(): the ~645 plan PDFs found by the sources probe → state + district from folder / file name → LGD district code.
2. extract(): for each plan not yet done, download it, find the "sowing window" pages, ask Gemini to copy the table into a fixed
   JSON shape (document words kept in sowing_window_text), validate in code, cache in data/phase6/calendars/raw/. Resumable: a run
   stops at the per-run limit or the first quota error and the next run continues.
3. build(): all cached plans → data/phase6/district_calendar.csv (one row per district × crop × season × farming situation), crop
   names mapped to the official-statistics names, season checked against the months, plus a coverage report.
Every value carries: source URL, plan date, PDF page, the document's own words, and evidence "Official plan (AI-extracted)".
"""
import datetime as dt, json, math, os, re, time
from urllib.parse import unquote
import pandas as pd
from . import crops as C, probe as P

RAW_DIR = 'calendars/raw'

# folder names on the CRIDA site → state names the LGD matcher understands
FOLDER_STATE = {'maharastra': 'Maharashtra', 'rajastan': 'Rajasthan', 'tamilnadu': 'Tamil Nadu', 'orissa': 'Odisha',
                'chattisgarh': 'Chhattisgarh', 'j and k': 'Jammu & Kashmir', 'jk': 'Jammu & Kashmir', 'uttarkhand': 'Uttarakhand',
                'a and n': 'Andaman & Nicobar', 'uttar pradesh': 'Uttar Pradesh', 'madhya pradesh': 'Madhya Pradesh',
                'andhra pradesh': 'Andhra Pradesh', 'west bengal': 'West Bengal', 'himachal pradesh': 'Himachal Pradesh',
                'arunachal pradesh': 'Arunachal Pradesh'}
# plans written before a state split: try the successor state when the district is not found in the old one
SUCCESSOR = {'andhrapradesh': ['Telangana'], 'jammukashmir': ['Ladakh'], 'jammuandkashmir': ['Ladakh']}
FILE_PREFIX_STATE = {'bi': 'Bihar', 'br': 'Bihar'}

# plan district names → LGD district names (normalised), checked against the LGD master on the real 645 plan URLs
CAL_ALIASES = {
    'n and m andaman': 'north and middle andaman', 'east champaran': 'purbi champaran', 'west champaran': 'pashchim champaran',
    'purnea': 'purnia', 'lakhimpur kheri': 'kheri', 'badaun': 'budaun', 'chitrakut': 'chitrakoot', 'koriya': 'korea',
    'janjgir': 'janjgir champa', 'saraikela': 'saraikela kharsawan', 'east singhbhum': 'east singhbum',
    'east sikkim': 'gangtok', 'north sikkim': 'mangan', 'south sikkim': 'namchi', 'west sikkim': 'gyalshing',
    'leh': 'leh ladakh', 'khandawa': 'east nimar', 'khandwa': 'east nimar', 'badwani': 'barwani', 'neemach': 'neemuch',
    'chittor': 'chittorgarh', 'paschim medinapur': 'medinipur west', 'paschim medinipur': 'medinipur west',
    'purba medinipur': 'medinipur east', 'bardhaman': 'purba bardhaman', 'burdwan': 'purba bardhaman',
    'north 24 parganas': '24 paraganas north', 'south 24 parganas': '24 paraganas south', 'malda': 'maldah',
    'dakshin dinajpur': 'dinajpur dakshin', 'uttar dinajpur': 'dinajpur uttar', 'raigarh mh': 'raigad',
    'khurdha': 'khordha', 'nabaranaga': 'nabarangpur', 'nabarangapur': 'nabarangpur', 'balasore': 'baleshwar',
    'sonapur': 'sonepur', 'subarnapur': 'sonepur', 'trivandrum': 'thiruvananthapuram', 'sbs nagar': 'shahid bhagat singh nagar',
    'kutch': 'kachchh', 'dahod': 'dohad', 'mehsana': 'mahesana', 'ahmedabad': 'ahmadabad', 'chickballapur': 'chikkaballapura',
    'chikballapur': 'chikkaballapura', 'thoothukudi': 'tuticorin', 'bijapur kr': 'vijayapura', 'nellore': 'spsr nellore',
    'kadapa': 'y s r', 'cuddapah': 'y s r', 'ysr kadapa': 'y s r', 'siaha': 'saiha'}
# names used in more than one state: alias only inside that state
STATE_ONLY = {'raigarh': ('maharashtra', 'raigarh mh'), 'bijapur': ('karnataka', 'bijapur kr')}


def lgd_name(state, district):
    """Plan district → the LGD spelling where a known alias exists (else unchanged)."""
    k = C.norm(district)
    if k in STATE_ONLY and C.state_key(state) == C.state_key(STATE_ONLY[k][0]):
        k = STATE_ONLY[k][1]
    return CAL_ALIASES.get(k, district)

# plan crop names → official statistics names (DES); anything else is kept as written and flagged
CROP_MAP = {'paddy': 'Rice', 'rice': 'Rice', 'wheat': 'Wheat', 'maize': 'Maize', 'barley': 'Barley',
            'sorghum': 'Jowar', 'jowar': 'Jowar', 'pearl millet': 'Bajra', 'bajra': 'Bajra', 'finger millet': 'Ragi', 'ragi': 'Ragi',
            'small millets': 'Small Millets', 'kodo': 'Small Millets', 'kutki': 'Small Millets', 'foxtail millet': 'Small Millets',
            'pigeonpea': 'Tur', 'pigeon pea': 'Tur', 'redgram': 'Tur', 'red gram': 'Tur', 'arhar': 'Tur', 'tur': 'Tur',
            'chickpea': 'Gram', 'bengal gram': 'Gram', 'bengalgram': 'Gram', 'gram': 'Gram',
            'greengram': 'Moong', 'green gram': 'Moong', 'moong': 'Moong', 'mungbean': 'Moong',
            'blackgram': 'Urad', 'black gram': 'Urad', 'urd': 'Urad', 'urad': 'Urad',
            'lentil': 'Lentil', 'masoor': 'Lentil', 'horsegram': 'Other Pulses', 'horse gram': 'Other Pulses', 'cowpea': 'Other Pulses',
            'field pea': 'Other Pulses', 'pea': 'Other Pulses', 'lathyrus': 'Other Pulses', 'moth bean': 'Other Pulses',
            'groundnut': 'Groundnut', 'soybean': 'Soybean', 'soyabean': 'Soybean', 'sesame': 'Sesamum', 'sesamum': 'Sesamum', 'til': 'Sesamum',
            'mustard': 'Rapeseed & Mustard', 'rai and mustard': 'Rapeseed & Mustard', 'rapeseed and mustard': 'Rapeseed & Mustard',
            'rapeseed': 'Rapeseed & Mustard', 'toria': 'Rapeseed & Mustard', 'sunflower': 'Sunflower', 'safflower': 'Safflower',
            'linseed': 'Linseed', 'castor': 'Castorseed', 'niger': 'Nigerseed', 'cotton': 'Cotton', 'sugarcane': 'Sugarcane',
            'jute': 'Jute', 'mesta': 'Mesta', 'tobacco': 'Tobacco', 'guar': 'Guarseed', 'clusterbean': 'Guarseed', 'cluster bean': 'Guarseed'}

# sowing-start months that fit each season (Indian crop calendar, broad)
SEASON_MONTHS = {'Kharif': {4, 5, 6, 7, 8, 9}, 'Rabi': {9, 10, 11, 12, 1, 2}, 'Summer': {1, 2, 3, 4, 5}}

PROMPT = (
    'Below are pages from an ICAR-CRIDA District Agriculture Contingency Plan (India): a PDF of the pages and their extracted text. '
    'Copy ONLY the table "Sowing window for 5 major field crops" (section 1.12 or equivalent). One item per crop × season × farming '
    'situation (e.g. Kharif-Rainfed, Kharif-Irrigated, Rabi-Rainfed, Rabi-Irrigated, Summer; upland/lowland if stated). '
    'Put the farming situation in farming_situation. Copy the sowing window words exactly into sowing_window_text. Give start and end '
    'month (1-12) and the start and end week of month (1-4) exactly as written – when the text gives a range of weeks, give both. '
    'Leave out anything the table does not state; never add crops, dates or advice. Give the PDF page number from the '
    '"--- PDF page N ---" markers.')


# ---------------- plan index ----------------
def parse_plan_url(url):
    """→ (state, district_name, plan_date or None, is_updated_folder) from the CRIDA folder and file name."""
    path = unquote(url).split('res.in/', 1)[-1]
    parts = path.split('/')
    fname = parts[-1][:-4]
    if parts[0].lower() == 'cp':
        folder = parts[1] if len(parts) > 2 else ''
    else:                                             # CP-2012/statewiseplans/<State (Pdf)>/[university]/file.pdf
        folder = parts[2] if len(parts) > 3 else ''
    fk = C.norm(re.sub(r'\(pdf\)', '', folder, flags=re.I).replace('_', ' '))
    state = FOLDER_STATE.get(fk, folder.replace('_', ' ').replace('(Pdf)', '').replace('(pdf)', '').strip()) if folder else ''
    m = re.search(r'(\d{1,2})[.\-](\d{1,2})[.\-](\d{2,4})', fname)
    date = None
    if m:
        d, mo, y = map(int, m.groups())
        y = y + 2000 if y < 100 else y
        try:
            date = dt.date(y, mo, d)
        except ValueError:
            date = None
    name = re.sub(r'[\s_\-]*\d{1,2}[.\-]\d{1,2}[.\-]\d{2,4}.*$', '', fname)          # trailing date and anything after
    name = re.sub(r'\bdraft\s*plan\b', ' ', name, flags=re.I)
    name = re.sub(r'[\s_\-]+\d[\d.\s]*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?)?\s*$', '', name.strip(),
                  flags=re.I)                                                         # Beed 3, Kadapa 31 jan, Lakhimpur 5.6.
    pre = (re.match(r'^\s*([A-Za-z&]+)[\s_\-]*\d+\s*[_\-][\s_\-]*', name) or re.match(r'^\s*([A-Z]{2,6})\d+\s+', name))                   # CHH-17-, MPUR_9_, WestBengal-10-, BR 3 …
    if pre:
        if not state:
            state = FILE_PREFIX_STATE.get(pre.group(1).lower(), '')
        name = name[pre.end():]
    name = re.sub(r'^(tripura|mizoram|meghalaya|nagaland|manipur|sikkim)_', '', name, flags=re.I)
    name = re.sub(r'[_\-]+', ' ', name)
    name = re.sub(r'^\d+(?=[A-Za-z])', '', name)                                  # 1North Goa
    name = re.sub(r'\s+', ' ', name).strip()
    return state, name, date, parts[0].lower() == 'cp'


def plan_index(urls, master):
    rows = [(u,) + parse_plan_url(u) for u in urls]
    df = pd.DataFrame(rows, columns=['url', 'state', 'district', 'plan_date', 'updated_folder'])
    df['district'] = [lgd_name(s, d) for s, d in zip(df.state, df.district)]
    m = C.match_districts(df[['state', 'district']], master)
    # retry unmatched plans in the successor state (old Andhra Pradesh → Telangana, J&K → Ladakh)
    retry = []
    for r in m[m.district_lgd.isna()].itertuples():
        for st in SUCCESSOR.get(C.state_key(r.state), []):
            retry.append((r.state, r.district, st))
    if retry:
        alt = C.match_districts(pd.DataFrame([(st, d) for _, d, st in retry], columns=['state', 'district']), master)
        alt['orig_state'] = [o for o, _, _ in retry]
        for a in alt[alt.district_lgd.notna()].itertuples():
            i = m[(m.state == a.orig_state) & (m.district == a.district)].index
            m.loc[i, ['district_lgd', 'lgd_district', 'match']] = [a.district_lgd, a.lgd_district, f'{a.match} (successor state)']
    df = df.merge(m, on=['state', 'district'], how='left')
    # one plan per LGD district: the updated folder first, then the newest plan date
    df['_rank'] = list(zip(df.updated_folder, df.plan_date.fillna(dt.date(1900, 1, 1))))
    df = df.sort_values('_rank', ascending=False).drop(columns='_rank')
    df['chosen'] = df.district_lgd.notna() & ~df.duplicated('district_lgd')
    return df


def is_quota(msg):
    return bool(re.search(r'\b429\b|RESOURCE_EXHAUSTED|quota', msg, re.I))


def is_daily(msg):
    return bool(re.search(r'per\s*day|PerDay|daily', msg, re.I))


def slug(url):
    return re.sub(r'[^A-Za-z0-9]+', '_', unquote(url).split('res.in/', 1)[-1])[-120:].strip('_')


# ---------------- extraction (resumable) ----------------
def extract(get, post, key, model, plans, out_dir, limit=150, pause=4.0, log=print):
    """Plans (rows of plan_index, chosen only) → cached raw JSON per plan. Returns a small report."""
    raw = os.path.join(out_dir, RAW_DIR)
    os.makedirs(raw, exist_ok=True)
    done = {f[:-5] for f in os.listdir(raw) if f.endswith('.json')}
    todo = [p for p in plans.itertuples() if slug(p.url) not in done]
    rep = {'already_done': len(done), 'to_do': len(todo), 'done_now': 0, 'no_table': 0, 'failed': 0, 'stopped': ''}
    for p in todo[:limit]:
        rec = {'url': p.url, 'state': p.state, 'district': p.district, 'district_lgd': p.district_lgd,
               'plan_date': str(p.plan_date) if p.plan_date else None, 'model': model,
               'extracted_on': dt.date.today().isoformat()}
        try:
            r = get(p.url, headers=P.UA, timeout=90)
            if r.status_code != 200 or r.content[:4] != b'%PDF':
                raise RuntimeError(f'download HTTP {r.status_code}')
            text, pages, n_pages = P.sowing_pages(r.content)
            if not text:
                text, pages, n_pages = P.sowing_pages(r.content, pattern=r'sowing\s*(time|period|date)', extra=1)
            rec.update({'pdf_pages': n_pages, 'pages_sent': pages})
            if not text:
                rec['status'] = 'no sowing-window table found'
                rep['no_table'] += 1
            else:
                for attempt in range(3):
                    try:
                        data, usage = P.gemini_json(post, key, model, text[:20000], PROMPT, P.CALENDAR_SCHEMA,
                                                    pdf_part=P.subset_pdf(r.content, pages[:4]))
                        break
                    except RuntimeError as e:                    # per-minute limit: wait and retry; daily limit: stop the run
                        if attempt == 2 or not is_quota(str(e)) or is_daily(str(e)):
                            raise
                        log('   ⏳ Gemini per-minute limit – waiting 60 s')
                        time.sleep(60 if pause else 0)
                kept, bad = P.validate_calendar(data.get('crops', []))
                rec.update({'status': 'ok', 'rows': kept, 'rejected': bad, 'tokens': usage.get('totalTokenCount')})
                rep['done_now'] += 1
        except Exception as e:
            msg = str(e).replace(key, '***')[:300] if key else str(e)[:300]
            if is_quota(msg):
                rep['stopped'] = f'Gemini quota reached after {rep["done_now"]} plans – the next run continues'
                log('⏸️', rep['stopped'])
                break
            rec.update({'status': f'failed: {msg}'})
            rep['failed'] += 1
        with open(os.path.join(raw, slug(p.url) + '.json'), 'w') as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1, default=str)
        if rec.get('status', '').startswith('failed'):                  # failed plans are retried next run
            os.remove(os.path.join(raw, slug(p.url) + '.json'))
        log(f"   {rec.get('status', '')[:40]:40s} {p.state} / {p.district} ({len(rec.get('rows', []))} rows)")
        time.sleep(pause)
    return rep


# ---------------- build the district calendar ----------------
def crop_name(raw):
    k = C.norm(raw).replace(' and ', ' and ')
    k = re.sub(r'\b(kharif|rabi|summer|rainfed|irrigated|hybrid|local|hyv|upland|lowland|medium land)\b', ' ', k)
    k = re.sub(r'\s+', ' ', k).strip()
    if k in CROP_MAP:
        return CROP_MAP[k], True
    for w, v in sorted(CROP_MAP.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf'\b{re.escape(w)}\b', k):
            return v, True
    return str(raw).strip().title(), False


def check_season(season, start_month):
    """Season stated in the plan vs. the sowing months. A clear mismatch (e.g. greengram sown in March listed under Kharif) is
    relabelled from the months and flagged; the plan's own label is kept in season_in_plan."""
    if season in SEASON_MONTHS and start_month in SEASON_MONTHS[season]:
        return season, ''
    if season == 'Whole Year':
        return season, ''
    fits = [s for s, ms in SEASON_MONTHS.items() if start_month in ms]
    if len(fits) == 1:
        return fits[0], f'season relabelled {season} → {fits[0]} from the sowing months'
    return season, f'sowing month {start_month} unusual for {season}'


def centroids(master):
    """Area-weighted tehsil centre of each LGD district → DataFrame district_lgd, state, district, lat, lon."""
    m = master.assign(lat=pd.to_numeric(master.lat, errors='coerce'), lon=pd.to_numeric(master.lon, errors='coerce'),
                      w=pd.to_numeric(master.area_ha, errors='coerce').fillna(1).clip(lower=1)).dropna(subset=['lat', 'lon'])
    g = m.assign(wlat=m.lat * m.w, wlon=m.lon * m.w).groupby('district_lgd')
    out = pd.DataFrame({'lat': g.wlat.sum() / g.w.sum(), 'lon': g.wlon.sum() / g.w.sum()})
    names = master.drop_duplicates('district_lgd').set_index('district_lgd')[['state', 'district']]
    return out.join(names).reset_index()


def km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def nearest_plans(missing, have, cent, same_state_km=150):
    """Each LGD district without a plan → the nearest district that has one: same state first (within same_state_km),
    otherwise the nearest anywhere. Most of these are districts created after the plans were written (e.g. Paschim Bardhaman
    from Bardhaman), so the parent district is usually the nearest. Returns {missing_lgd: (donor_lgd, km)}."""
    c = cent.set_index('district_lgd')
    donors = [d for d in have if d in c.index]
    out = {}
    for d in missing:
        if d not in c.index or not donors:
            continue
        r = c.loc[d]
        dist = sorted((km(r.lat, r.lon, c.at[o, 'lat'], c.at[o, 'lon']), o) for o in donors)
        same = [(k, o) for k, o in dist if c.at[o, 'state'] == r.state and k <= same_state_km]
        k, o = (same or dist)[0]
        out[d] = (o, round(k))
    return out


def build(out_dir, master):
    raw = os.path.join(out_dir, RAW_DIR)
    rows, plans = [], []
    for f in sorted(os.listdir(raw)) if os.path.isdir(raw) else []:
        rec = json.load(open(os.path.join(raw, f)))
        plans.append({k: rec.get(k) for k in ('url', 'state', 'district', 'district_lgd', 'status', 'plan_date')} |
                     {'rows': len(rec.get('rows', []))})
        for r in rec.get('rows', []):
            crop, known = crop_name(r['crop'])
            season, note = check_season(r.get('season'), r['sowing_start_month'])
            rows.append({'district_lgd': str(rec['district_lgd']), 'crop': crop, 'crop_in_plan': r['crop'], 'crop_known': known,
                         'season': season, 'season_in_plan': r.get('season'),
                         'farming_situation': r.get('farming_situation', ''),
                         'sowing_start_month': r['sowing_start_month'], 'sowing_start_week': r.get('sowing_start_week'),
                         'sowing_end_month': r['sowing_end_month'], 'sowing_end_week': r.get('sowing_end_week'),
                         'sowing_window_text': r['sowing_window_text'], 'pdf_page': r.get('page'),
                         'plan_date': rec.get('plan_date'), 'source_url': rec['url'], 'flags': note,
                         'evidence': 'Official plan (AI-extracted, ICAR-CRIDA contingency plan)'})
    cal = pd.DataFrame(rows)
    plans = pd.DataFrame(plans)
    lgd_d = master.drop_duplicates('district_lgd')
    have = set(cal.district_lgd) if len(cal) else set()
    filled = {}
    if len(cal):
        cal['calendar_from_lgd'], cal['distance_km'] = cal.district_lgd, 0
        missing = sorted(set(lgd_d.district_lgd.astype(str)) - have)
        filled = nearest_plans(missing, sorted(have), centroids(master))
        name = dict(zip(lgd_d.district_lgd.astype(str), lgd_d.district))
        extra = [cal[cal.district_lgd == donor].assign(
                     district_lgd=d, calendar_from_lgd=donor, distance_km=k,
                     evidence=f'Inferred – nearest district plan ({name.get(donor, donor)}, {k} km)')
                 for d, (donor, k) in filled.items()]
        cal = pd.concat([cal] + extra, ignore_index=True)
        cal.to_csv(os.path.join(out_dir, 'district_calendar.csv'), index=False)
    rep = {'plans_cached': len(plans), 'plans_ok': int((plans.status == 'ok').sum()) if len(plans) else 0,
           'plans_no_table': int(plans.status.astype(str).str.startswith('no ').sum()) if len(plans) else 0,
           'calendar_rows': len(cal), 'lgd_districts_own_plan': len(have), 'lgd_districts_nearest_plan': len(filled),
           'lgd_districts': len(lgd_d),
           'nearest_plan_over_100km': sum(k > 100 for _, k in filled.values()),
           'crops': int(cal.crop.nunique()) if len(cal) else 0,
           'unknown_crop_names': sorted(set(cal[~cal.crop_known].crop_in_plan))[:15] if len(cal) else [],
           'season_relabelled': int(cal[cal.distance_km == 0]['flags'].str.startswith('season relabelled').sum()) if len(cal) else 0}
    return cal, rep


# ---------------- one run (GitHub step "calendars") ----------------
def run(get, post, key, out_dir, master, limit=150, log=print):
    """Plan index → extract up to `limit` new plans with Gemini → rebuild the district calendar. Safe to re-run: done plans are
    cached, so each run continues where the last stopped."""
    urls_file = os.path.join(out_dir, 'crida_plan_urls.txt')
    if not os.path.exists(urls_file):
        raise SystemExit('⛔ data/phase6/crida_plan_urls.txt missing – run the sources-probe step first')
    urls = [u.strip() for u in open(urls_file) if u.strip()]
    idx = plan_index(urls, master)
    idx.to_csv(os.path.join(out_dir, 'plan_index.csv'), index=False)
    chosen = idx[idx.chosen]
    rep = {'plans_listed': len(idx), 'plans_matched_to_lgd': int(idx.district_lgd.notna().sum()), 'plans_used': len(chosen),
           'match_types': idx.match.fillna('unmatched').str.split().str[0].value_counts().to_dict(),
           'unmatched': [f'{s} / {d}' for s, d in idx[idx.district_lgd.isna()][['state', 'district']].itertuples(index=False)][:20]}
    if not key:
        raise SystemExit('⛔ Secret GEMINI_API_KEY is empty')
    model = P.pick_model(P.gemini_models(get, key))
    if not model:
        raise SystemExit('⛔ No Gemini Flash model available for this key')
    rep['model'] = model
    rep['extract'] = extract(get, post, key, model, chosen, out_dir, limit=limit, log=log)
    cal, rep['calendar'] = build(out_dir, master)
    return cal, rep
