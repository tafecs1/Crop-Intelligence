"""Phase 6 step 2 – district crop calendars from the ICAR-CRIDA District Agriculture Contingency Plans (all India).

1. plan_index(): the ~645 plan PDFs found by the sources probe → state + district from folder / file name → LGD district code.
2. extract(): for each plan not yet done, download it, find the "sowing window" pages, ask Gemini to copy the table into a fixed
   JSON shape (document words kept in sowing_window_text), validate in code, cache in data/phase6/calendars/raw/. Resumable: a run
   stops at the per-run limit or the first quota error and the next run continues.
3. build(): all cached plans → data/phase6/district_calendar.csv (one row per district × crop × season × farming situation), crop
   names mapped to the official-statistics names, season checked against the months, plus a coverage report.
Every value carries: source URL, plan date, PDF page, the document's own words, and evidence "Official plan (AI-extracted)".
"""
import calendar as _cal, datetime as dt, json, logging, math, os, re, time
from urllib.parse import unquote
import pandas as pd
from . import crops as C, probe as P

RAW_DIR = 'calendars/raw'
CACHE_VERSION = 2          # v1 asked Gemini for week numbers (it returned garbage) – v1 files are read again
BATCH = 4                  # plans per Gemini request (free tier: ~15-20 requests a day per model)
logging.getLogger('pypdf').setLevel(logging.CRITICAL)   # silences the harmless 'Advanced encoding' messages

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
            'rapeseed': 'Rapeseed & Mustard', 'toria': 'Rapeseed & Mustard', 'pulses': 'Other Pulses', 'sunflower': 'Sunflower', 'safflower': 'Safflower',
            'linseed': 'Linseed', 'castor': 'Castorseed', 'niger': 'Nigerseed', 'cotton': 'Cotton', 'sugarcane': 'Sugarcane',
            'jute': 'Jute', 'mesta': 'Mesta', 'tobacco': 'Tobacco', 'potato': 'Potato', 'onion': 'Onion',
            'sannhemp': 'Sannhemp', 'sunhemp': 'Sannhemp', 'sun hemp': 'Sannhemp', 'niger seed': 'Nigerseed', 'castor bean': 'Castorseed',
            'sorghum': 'Jowar', 'cholam': 'Jowar', 'cumbu': 'Bajra', 'korra': 'Small Millets', 'samai': 'Small Millets',
            'cowpea': 'Other Pulses', 'rajmash': 'Other Pulses', 'french bean': 'Other Pulses', 'toria': 'Rapeseed & Mustard', 'pulses': 'Other Pulses', 'guar': 'Guarseed', 'clusterbean': 'Guarseed', 'cluster bean': 'Guarseed'}

CROP_MAP.update({
    'arahar': 'Tur', 'grren gram': 'Moong', 'mash': 'Urad', 'sorgum': 'Jowar', 'ground nut': 'Groundnut', 'sugar cane': 'Sugarcane',
    'raya': 'Rapeseed & Mustard', 'sarson': 'Rapeseed & Mustard', 'mustrued': 'Rapeseed & Mustard', 'musterd': 'Rapeseed & Mustard',
    'rapeseeds': 'Rapeseed & Mustard', 'taramira': 'Rapeseed & Mustard', 'gour': 'Guarseed', 'gaur': 'Guarseed',
    'finger millets': 'Ragi', 'fingermillet': 'Ragi', 'mandua': 'Ragi', 'barnyard millet': 'Small Millets',
    'prosomillet': 'Small Millets', 'proso millet': 'Small Millets', 'little millet': 'Small Millets', 'millet': 'Small Millets',
    'millets': 'Small Millets', 'jhangora': 'Small Millets', 'kangni': 'Small Millets', 'kholar': 'Other Pulses',
    'rajmah': 'Other Pulses', 'moth': 'Other Pulses', 'kulthi': 'Other Pulses', 'mung': 'Moong', 'urid': 'Urad',
    'foxtail': 'Small Millets'})
# sowing-start months that fit each season label (broad; plans from the North-East start Kharif in Feb-Mar)
SEASON_MONTHS = {'Kharif': {2, 3, 4, 5, 6, 7, 8, 9, 10}, 'Rabi': {8, 9, 10, 11, 12, 1, 2, 3}, 'Summer': {11, 12, 1, 2, 3, 4, 5}}
SUMMER_CROPS = {'Moong', 'Urad', 'Groundnut', 'Sesamum', 'Sunflower'}          # Jan-Mar sowing = DES 'Summer' season

PROMPT = (
    'Below are pages from {n} ICAR-CRIDA District Agriculture Contingency Plans (India), each marked "=== PLAN k: district ===", '
    'as PDFs of the pages (in the same order) and their extracted text. For EACH plan copy ONLY the table "Sowing window for 5 '
    'major field crops" (section 1.12 or equivalent). One item per crop × season × farming situation (e.g. Rainfed, Irrigated, '
    'Upland, Lowland – put it in farming_situation, blank if not stated). Copy the crop name and the sowing window words EXACTLY '
    'as printed into crop and sowing_window_text (e.g. "4th week of June - 2nd week of July"). Never convert dates to numbers, '
    'never add crops, dates or advice. page = the PDF page number from the "--- PDF page N ---" markers. Return one entry per plan '
    'with its plan number k; a plan without the table gets an empty crops list.')

SCHEMA = {'type': 'OBJECT', 'properties': {'plans': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
    'k': {'type': 'INTEGER'},
    'crops': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
        'crop': {'type': 'STRING'},
        'season': {'type': 'STRING', 'enum': ['Kharif', 'Rabi', 'Summer', 'Whole Year']},
        'farming_situation': {'type': 'STRING'},
        'sowing_window_text': {'type': 'STRING', 'description': 'exact words from the document'},
        'page': {'type': 'INTEGER'}},
        'required': ['crop', 'season', 'sowing_window_text']}}},
    'required': ['k', 'crops']}}}, 'required': ['plans']}

MONTHS = {m.lower(): i for i, m in enumerate(_cal.month_abbr) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(_cal.month_name) if m})
MONTHS.update({'sept': 9, 'june': 6, 'july': 7})
_MON = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
_Q = {'1st': 1, 'first': 1, 'early': 1, 'beginning': 1, 'start': 1, 'begin': 1, '2nd': 2, 'second': 2, 'mid': 2, 'middle': 2,
      '3rd': 3, 'third': 3, '4th': 4, 'fourth': 4, 'last': 4, 'end': 4, 'late': 4, '5th': 4, 'fifth': 4}


def _week_of_day(d):
    return min(4, (int(d) - 1) // 7 + 1)


def parse_window(text):
    """Sowing-window words → (start month, start week, end month, end week) or None. Code, not AI, turns the words into
    numbers. Handles '4th week of June - 2nd week of July', 'Mid July- early Sept', 'June 15 - July 15', '15th June to 10th
    July', 'June-July', 'Last week of Oct', 'Oct 2nd FN', 'second fortnight of June', 'up to 15th July'."""
    t = ' ' + str(text).lower().replace('–', '-').replace('—', '-').replace('fortnight', 'fn')
    t = re.sub(r'(\d)\s*(st|nd|rd|th)[a-z]*\s*(?=week|wk|fn)', r'\1\2 ', t)          # '3rdd week', '2ndweek'
    hits = []                                     # (month, first week, last week)
    for m in re.finditer(_MON + r'\b', t):
        key = m.group(1)
        mon = MONTHS.get(key) or MONTHS.get(key[:3])
        if not mon:
            continue
        before, after = t[max(0, m.start() - 24):m.start()], t[m.end():m.end() + 16]
        rng = None
        two = re.search(r'(?<![0-9])([1-4])(?:st|nd|rd|th)?\s*(?:-|to|&|and)\s*([1-5])(?:st|nd|rd|th)?\s*(?:week|wk)s?[\s\-]*(?:of|in)?'
                        r'[\s\-]*$', before)                                       # '2nd-3rd week of June', '1 -2nd week of July'
        fnb = re.search(r'(?<![0-9])(1st|2nd|first|second|i|ii)[\s\-]*fn[\s\-]*(?:of|in)?[\s\-]*$', before)
        fna = re.match(r'[\s,\-]*(1st|2nd|first|second|i|ii)[\s\-]*fn', after)
        q = re.search(r'(?<![0-9a-z])(1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth|last|mid|middle|early|beginning|begin|start|'
                      r'end|late)[\s\-]*(?:week|wk|half)?[\s\-]*(?:of|in)?[\s\-]*$', before)
        dd = re.search(r'(?<![0-9])(\d{1,2})(?:st|nd|rd|th)?[\s\-]*(?:of)?[\s\-]*$', before)
        da = re.match(r'[\s,\-]*(\d{1,2})(?:st|nd|rd|th)?\b', after)
        qa = re.match(r'[\s,\-]*(1st|2nd|3rd|4th|last|first|second|third|fourth)[\s\-]*(?:week|wk)(?![\s\-]*(?:of|in)\b)', after)
        if two:
            rng = (int(two.group(1)), min(4, int(two.group(2))))
        elif fnb or fna:
            g = (fnb or fna).group(1)
            rng = (1, 2) if g in ('1st', 'first', 'i') else (3, 4)
        elif q:
            w = _Q[q.group(1)]
            rng = (2, 3) if q.group(1) in ('mid', 'middle') else (w, w)
        elif dd and 1 <= int(dd.group(1)) <= 31:
            rng = (_week_of_day(dd.group(1)),) * 2
        elif qa:
            rng = (_Q[qa.group(1)],) * 2
        elif da and 1 <= int(da.group(1)) <= 31:
            rng = (_week_of_day(da.group(1)),) * 2
        hits.append((mon, rng))
    if not hits:
        return None
    (sm, r0), (em, r1) = hits[0], hits[-1]
    sw = r0[0] if r0 else 1
    ew = r1[1] if r1 else 4
    if len(hits) == 1 and re.search(r'\b(up ?to|till|until|before|by)\b', t):
        sw = 1
    return sm, sw, em, ew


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


# ---------------- extraction (resumable, batched) ----------------
def _done(raw):
    out = set()
    for f in os.listdir(raw):
        if f.endswith('.json'):
            try:
                rec = json.load(open(os.path.join(raw, f)))
                if rec.get('v') == CACHE_VERSION and not (rec.get('status', '').startswith('no sowing-window table')
                                                          and not rec.get('image_read_tried')):
                    out.add(f[:-5])                    # 'no table' plans get one more try, reading the page images
            except Exception:
                pass
    return out


def _call(post, key, model, items, log, pause):
    """items: [(k, district, text, pdf_subset)] → {k: crops list}. Per-minute limit → wait and retry; anything else raises."""
    text = ''.join(f'\n=== PLAN {k}: {d} ===\n{t[:15000]}' for k, d, t, _ in items)
    for attempt in range(3):
        try:
            data, usage = P.gemini_json(post, key, model, text, PROMPT.format(n=len(items)), SCHEMA,
                                        pdf_part=[p for *_, p in items], max_tokens=8192)
            return {int(x.get('k', -1)): x.get('crops', []) for x in data.get('plans', [])}, usage
        except RuntimeError as e:
            if attempt == 2 or not is_quota(str(e)) or is_daily(str(e)):
                raise
            log('   ⏳ Gemini per-minute limit – waiting 60 s')
            time.sleep(60 if pause else 0)


def extract(get, post, key, model, plans, out_dir, limit=150, pause=4.0, log=print, batch=BATCH):
    """Plans (rows of plan_index, chosen only) → cached raw JSON per plan (resumable). Returns a small report."""
    raw = os.path.join(out_dir, RAW_DIR)
    os.makedirs(raw, exist_ok=True)
    done = _done(raw)
    todo = [p for p in plans.itertuples() if slug(p.url) not in done]
    rep = {'already_done': len(done), 'to_do': len(todo), 'done_now': 0, 'no_table': 0, 'failed': 0, 'requests': 0, 'stopped': '',
           'by_model': {}, 'rows_verified_in_pdf_text': 0, 'rows_not_found_in_text': 0}
    models = list(model) if isinstance(model, (list, tuple)) else [model]
    queue = todo[:limit]
    i = 0
    while i < len(queue):
        group, items = [], []
        while i < len(queue) and len(items) < batch:          # download until `batch` plans with a table are ready
            p = queue[i]
            i += 1
            rec = {'v': CACHE_VERSION, 'url': p.url, 'state': p.state, 'district': p.district, 'district_lgd': p.district_lgd,
                   'plan_date': str(p.plan_date) if p.plan_date else None, 'model': model, 'extracted_on': dt.date.today().isoformat()}
            try:
                r = get(p.url, headers=P.UA, timeout=120)
                if r.status_code != 200 or r.content[:4] != b'%PDF':
                    raise RuntimeError(f'download HTTP {r.status_code}')
                text, pages, n_pages = P.sowing_pages(r.content)
                if not text:
                    text, pages, n_pages = P.sowing_pages(r.content, pattern=r'sowing\s*(time|period|date)', extra=1)
                if not text and n_pages >= 3:          # scanned plan / other heading: section 1.12 sits on pages 3-8 – send images
                    pages = list(range(3, min(n_pages, 8) + 1))
                    text = ''.join(f'\n--- PDF page {n} ---\n(no text layer – read the page image)' for n in pages)
                    rec['image_read_tried'] = True
                rec.update({'pdf_pages': n_pages, 'pages_sent': pages[:6]})
                if not text:
                    rec.update(status='no sowing-window table found', rows=[], image_read_tried=True)
                    _save(raw, p.url, rec)
                    rep['no_table'] += 1
                    log(f'   no table   {p.state} / {p.district}')
                    continue
                group.append((p, rec))
                items.append((len(items) + 1, p.district, text, P.subset_pdf(r.content, pages[:6] if rec.get('image_read_tried') else pages[:4])))
            except Exception as e:
                rep['failed'] += 1
                log(f'   failed     {p.state} / {p.district}: {_clean(e, key)[:80]} (retried next run)')
        if not items:
            continue
        got, busy = None, 0
        while models:
            m = models[0]
            try:
                got, usage = _call(post, key, m, items, log, pause)
                rep['requests'] += 1
                rep['by_model'][m] = rep['by_model'].get(m, 0) + len(items)
                break
            except Exception as e:
                msg = _clean(e, key)
                if is_quota(msg) or re.search(r'HTTP 503|Timeout|overloaded|UNAVAILABLE', msg):
                    why = 'daily quota reached' if is_quota(msg) else 'busy / timed out'
                    if is_quota(msg) or len(models) > 1:
                        models.pop(0)
                        log(f'   ↪️ {m}: {why}' + (f' – switching to {models[0]}' if models else ''))
                    else:
                        busy += 1
                        if busy > 2:                     # last model still busy after 2 retries: leave the batch for the next run
                            log(f'   ↪️ {m}: {why} – batch left for the next run')
                            break
                        log(f'   ↪️ {m}: {why} – retrying in 60 s')
                        time.sleep(60 if pause else 0)
                    continue
                log(f'   failed     batch of {len(items)}: {msg[:120]} (retried next run)')
                break
        if got is None:
            if not models:
                rep['stopped'] = f'Gemini daily quota reached on all models after {rep["done_now"]} plans – the next run continues'
                log('⏸️', rep['stopped'])
                break
            rep['failed'] += len(items)
            continue
        for (k, _, ptext, _), (p, rec) in zip(items, group):
            rows, bad = [], []
            for c in got.get(k, []):
                w = parse_window(c.get('sowing_window_text', ''))
                if w and str(c.get('crop', '')).strip():
                    ok = in_text(c.get('sowing_window_text', ''), ptext) and in_text(c['crop'], ptext)
                    rep['rows_verified_in_pdf_text' if ok else 'rows_not_found_in_text'] += 1
                    rows.append({**c, 'window': list(w), 'verified_in_text': ok})
                else:
                    bad.append({**c, 'rejected_because': 'no month in sowing_window_text'})
            rec.update(model=m, status='ok' if rows else 'no rows in table', rows=rows, rejected=bad,
                       tokens=round(usage.get('totalTokenCount', 0) / len(items)))
            _save(raw, p.url, rec)
            rep['done_now'] += 1
            log(f'   ok         {p.state} / {p.district} ({len(rows)} rows)')
        time.sleep(pause)
    return rep


def _tokens(t):
    return re.findall(r'[a-z]{3,}|\d+', str(t).lower())


def in_text(value, page_text):
    """True when every word / number of the AI-copied value appears in the PDF's own text layer (exact-copy check).
    Scanned pages have no text layer – those rows are kept but marked unverified."""
    have = set(_tokens(page_text))
    need = [w for w in _tokens(value) if w not in ('and', 'the', 'week', 'wk')]
    return bool(need) and all(w in have or w[:3] in {h[:3] for h in have if len(h) >= 3} for w in need)


def _clean(e, key):
    m = f'{type(e).__name__}: {e}'
    return m.replace(key, '***') if key else m


def _save(raw, url, rec):
    with open(os.path.join(raw, slug(url) + '.json'), 'w') as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=1, default=str)


# ---------------- build the district calendar ----------------
def _key(raw):
    k = re.sub(r'^\s*(crop\s*)?\d+\s*[:.)-]\s*', '', str(raw), flags=re.I)              # 'Crop 5: Ginger', '4: Millet'
    k = C.norm(re.sub(r'[()\[\]]', ' ', k))                                              # keep words inside brackets
    k = re.sub(r'\b(kharif|rabi|summer|spring|rainfed|irrigated|hybrid|local|hyv|upland|lowland|medium land|crops?|i e|f)\b', ' ', k)
    return re.sub(r'\s+', ' ', k).strip()


def crop_names(raw):
    """Plan crop name → list of DES crops it names, in order ('Chickpea/Lentil' → Gram, Lentil; 'Maize/Jowar/Bajra' → three).
    Empty list when it names no DES field crop (horticulture, a generic 'oilseeds')."""
    k = _key(raw)
    if k in CROP_MAP:
        return [CROP_MAP[k]]
    found, taken = [], [False] * len(k)
    for w, v in sorted(CROP_MAP.items(), key=lambda kv: -len(kv[0])):
        for m in re.finditer(rf'\b{re.escape(w)}\b', k):
            if not any(taken[m.start():m.end()]):
                taken[m.start():m.end()] = [True] * (m.end() - m.start())
                found.append((m.start(), v, w))
    specific = [x for x in found if x[2] not in ('pulses', 'millet', 'millets')]
    out = []                                          # 'Pulses (soybean/arahar, black gram)' → the named crops only
    for _, v, _ in sorted(specific or found):
        if v not in out:
            out.append(v)
    return out


def crop_name(raw):
    names = crop_names(raw)
    return (names[0], True) if names else (str(raw).strip().title(), False)


def check_season(season, start_month, crop=''):
    """Keeps the plan's own season label unless the sowing months clearly contradict it (e.g. 'Rabi' sown in June), or a classic
    summer pulse / oilseed listed as 'Kharif' is sown Jan-Mar (DES reports those under 'Summer'). Changes are flagged."""
    if season == 'Whole Year':
        return season, ''
    if crop in SUMMER_CROPS and season == 'Kharif' and start_month in (1, 2, 3):
        return 'Summer', f'season relabelled Kharif → Summer (sown month {start_month})'
    if season in SEASON_MONTHS and start_month in SEASON_MONTHS[season]:
        return season, ''
    to = 'Kharif' if start_month in (4, 5, 6, 7, 8, 9) else 'Rabi' if start_month in (10, 11, 12) else 'Summer'
    return to, f'season relabelled {season} → {to} from the sowing months'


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
    """Cached plans → data/phase6/district_calendar.csv: the district's OWN plan rows only (one row per crop × season × farming
    situation). Gaps are filled later, row by row, by window.py (nearest plan → state → India → reference)."""
    raw = os.path.join(out_dir, RAW_DIR)
    rows, plans = [], []
    for f in sorted(os.listdir(raw)) if os.path.isdir(raw) else []:
        rec = json.load(open(os.path.join(raw, f)))
        plans.append({k: rec.get(k) for k in ('url', 'state', 'district', 'district_lgd', 'status', 'plan_date', 'v')} |
                     {'rows': len(rec.get('rows', []))})
        items = rec.get('rows', []) + ([] if rec.get('v') == CACHE_VERSION else rec.get('rejected', []))   # v1: salvage the text
        for r in items:
            w = parse_window(r.get('sowing_window_text', '')) or r.get('window')   # re-parsed each build: parser fixes apply to cached plans
            if not w or not str(r.get('crop', '')).strip():
                continue
            sm, sw, em, ew = w
            names = crop_names(r['crop'])
            for crop, known in ([(c, True) for c in names] or [(str(r['crop']).strip().title(), False)]):
                season, note = ('Whole Year', '') if crop == 'Sugarcane' else check_season(r.get('season'), sm, crop)
                span = ((em - sm) % 12) * 30 + (ew - sw) * 7
                notes = [note]
                if span > 100 and crop != 'Sugarcane':
                    notes.append(f'long sowing window in plan (~{span} days)')
                if len(names) > 1:
                    notes.append(f"plan gives one window for {' / '.join(names)}")
                if not r.get('verified_in_text', True):
                    notes.append('window words not found in PDF text layer (scanned page?) – read from page image')
                rows.append({'district_lgd': str(rec['district_lgd']), 'crop': crop, 'crop_in_plan': r['crop'], 'crop_known': known,
                             'season': season, 'season_in_plan': r.get('season'),
                             'farming_situation': (r.get('farming_situation') or '').strip(),
                             'sowing_start_month': sm, 'sowing_start_week': sw, 'sowing_end_month': em, 'sowing_end_week': ew,
                             'sowing_window_text': r['sowing_window_text'], 'pdf_page': r.get('page'),
                             'plan_date': rec.get('plan_date'), 'plan_district': rec.get('district'), 'source_url': rec['url'],
                             'flags': '; '.join(x for x in notes if x),
                             'evidence': 'Official plan (AI-read, dates parsed in code)'})
    cal = pd.DataFrame(rows).drop_duplicates() if rows else pd.DataFrame(rows)
    plans = pd.DataFrame(plans)
    if len(cal):
        cal.to_csv(os.path.join(out_dir, 'district_calendar.csv'), index=False)
    lgd_d = master.drop_duplicates('district_lgd')
    rep = {'plans_cached': len(plans),
           'plans_with_rows': int((plans.rows > 0).sum()) if len(plans) else 0,
           'plans_no_table': int(plans.status.astype(str).str.startswith('no ').sum()) if len(plans) else 0,
           'plans_to_reread_v1': int((plans.v != CACHE_VERSION).sum()) if len(plans) else 0,
           'calendar_rows': len(cal), 'lgd_districts_own_plan': int(cal.district_lgd.nunique()) if len(cal) else 0,
           'lgd_districts': len(lgd_d), 'crops': int(cal.crop.nunique()) if len(cal) else 0,
           'unknown_crop_names': sorted(set(cal[~cal.crop_known].crop_in_plan))[:15] if len(cal) else [],
           'season_relabelled': int(cal['flags'].str.startswith('season relabelled').sum()) if len(cal) else 0}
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
    raw = os.path.join(out_dir, RAW_DIR)
    os.makedirs(raw, exist_ok=True)
    pending = sum(slug(u) not in _done(raw) for u in chosen.url)
    if pending == 0 or limit <= 0:
        rep['model'] = 'not needed'
        rep['extract'] = {'already_done': len(chosen) - pending, 'to_do': pending, 'done_now': 0, 'stopped': 'nothing to read'}
    else:
        if not key:
            raise SystemExit('⛔ Secret GEMINI_API_KEY is empty')
        ms = P.gemini_models(get, key)
        model = [x for x in (P.pick_model(ms), P.pick_model(ms, lite=True)) if x]
        if not model:
            raise SystemExit('⛔ No Gemini Flash model available for this key')
        rep['model'] = ' → '.join(model)
        rep['extract'] = extract(get, post, key, model, chosen, out_dir, limit=limit, log=log)
    cal, rep['calendar'] = build(out_dir, master)
    return cal, rep
