"""Phase 6 step 1 – sources probe: which document sources can GitHub reach, and does the Gemini key work?

Nothing here changes the Sheet or uses Earth Engine. Prints a report and saves data/phase6/sources_probe.json, plus one test
extraction (ICAR-CRIDA contingency plan of Vaishali, Bihar) so the AI output can be checked by eye before scaling up.
The Gemini key is read from the GEMINI_API_KEY environment variable (GitHub secret) and never printed.
"""
import base64, json, os, re, time

UA = {'User-Agent': 'Mozilla/5.0 (CropIntel pipeline; research use)'}
GEMINI = 'https://generativelanguage.googleapis.com/v1beta'

# ICAR-CRIDA district contingency plans: file names are irregular, so we look for an index or a folder listing
CRIDA_INDEX = ['https://www.icar-crida.res.in/contingency.html', 'https://www.icar-crida.res.in/CP.html',
               'https://www.icar-crida.res.in/CP/', 'https://www.icar-crida.res.in/CP/Bihar/',
               'https://www.icar-crida.res.in/CP-2012/statewiseplans/', 'https://agriwelfare.gov.in/en/Contingency',
               'https://www.icar-crida.res.in/']
CRIDA_SAMPLE = 'https://www.icar-crida.res.in/CP/Bihar/BR36_Vaishali_28.12.2013.pdf'
# IMD / ICAR district Agromet Advisory bulletins
IMD_PAGES = ['https://mausam.imd.gov.in/imd_latest/contents/agromet/advisory/district_current_en.php',
             'https://mausam.imd.gov.in/imd_latest/contents/agromet/advisory/englishmain.php',
             'https://mausam.imd.gov.in/imd_latest/contents/agromet/advisory/block_current_en.php',
             'https://imdagrimet.gov.in/cropAdvisory_3.php']

CALENDAR_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'state': {'type': 'STRING'}, 'district': {'type': 'STRING'},
        'crops': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
            'crop': {'type': 'STRING'},
            'season': {'type': 'STRING', 'enum': ['Kharif', 'Rabi', 'Summer', 'Whole Year']},
            'farming_situation': {'type': 'STRING'},
            'sowing_window_text': {'type': 'STRING', 'description': 'exact words from the document'},
            'sowing_start_month': {'type': 'INTEGER'}, 'sowing_start_week': {'type': 'INTEGER'},
            'sowing_end_month': {'type': 'INTEGER'}, 'sowing_end_week': {'type': 'INTEGER'},
            'page': {'type': 'INTEGER'}},
            'required': ['crop', 'season', 'sowing_window_text', 'sowing_start_month', 'sowing_end_month']}}},
    'required': ['state', 'district', 'crops']}

CALENDAR_PROMPT = (
    'This is an ICAR-CRIDA District Agriculture Contingency Plan (India). Extract ONLY what the document states in section 1.12 '
    '"Sowing window for 5 major field crops" (or the equivalent sowing-window table). One item per crop × season × farming '
    'situation. Copy the sowing window words exactly into sowing_window_text, then give start/end month (1-12) and week of month '
    '(1-4) only as written. If a value is not in the document, leave it out. Do not add crops, dates or advice that are not in the '
    'document. Give the PDF page number where the table is.')


def fetch(get, url, **kw):
    t = time.time()
    try:
        r = get(url, headers=UA, timeout=60, **kw)
        return {'url': url, 'status': r.status_code, 'bytes': len(r.content), 'secs': round(time.time() - t, 1),
                'type': r.headers.get('content-type', '')[:40], '_body': r.content}
    except Exception as e:
        return {'url': url, 'status': 'error', 'error': f'{type(e).__name__}: {str(e)[:120]}'}


def pdf_links(html_bytes):
    html = html_bytes.decode('utf-8', 'replace')
    return sorted(set(re.findall(r'href=["\']([^"\']+\.pdf)["\']', html, flags=re.I)))


def pick_model(models):
    """Newest generally available Flash model that supports generateContent (no lite / image / tts / preview variants)."""
    names = [m['name'].split('/')[-1] for m in models if 'generateContent' in m.get('supportedGenerationMethods', [])]
    ok = [n for n in names if 'flash' in n and not re.search(r'lite|image|tts|audio|live|preview|exp|thinking', n)]
    def ver(n):
        m = re.search(r'(\d+(?:\.\d+)?)', n)
        return float(m.group(1)) if m else 0
    return max(ok, key=ver) if ok else None


def gemini_models(get, key):
    r = get(f'{GEMINI}/models', params={'key': key, 'pageSize': 200}, timeout=60)
    r.raise_for_status()
    return r.json().get('models', [])


def gemini_pdf_json(post, key, model, pdf_bytes, prompt, schema):
    body = {'contents': [{'parts': [{'inline_data': {'mime_type': 'application/pdf',
                                                     'data': base64.b64encode(pdf_bytes).decode()}},
                                    {'text': prompt}]}],
            'generationConfig': {'temperature': 0, 'responseMimeType': 'application/json', 'responseSchema': schema}}
    r = post(f'{GEMINI}/models/{model}:generateContent', params={'key': key}, json=body, timeout=180)
    if r.status_code != 200:
        raise RuntimeError(f'Gemini HTTP {r.status_code}: {r.text[:300]}')
    j = r.json()
    text = j['candidates'][0]['content']['parts'][0]['text']
    usage = j.get('usageMetadata', {})
    return json.loads(text), usage


def validate_calendar(rows):
    """Code-side checks on AI-extracted rows: months 1-12, weeks 1-4, non-empty source text. Returns (kept, rejected)."""
    kept, bad = [], []
    for r in rows:
        problems = []
        for k in ('sowing_start_month', 'sowing_end_month'):
            if not isinstance(r.get(k), int) or not 1 <= r[k] <= 12:
                problems.append(f'{k}={r.get(k)}')
        for k in ('sowing_start_week', 'sowing_end_week'):
            if r.get(k) is not None and not (isinstance(r[k], int) and 1 <= r[k] <= 5):
                problems.append(f'{k}={r.get(k)}')
        if not str(r.get('sowing_window_text', '')).strip():
            problems.append('no source text')
        (bad if problems else kept).append({**r, 'rejected_because': '; '.join(problems)} if problems else r)
    return kept, bad


def run(get, post, out_dir, key):
    rep = {'crida_index': [], 'imd': [], 'crida_sample': None, 'gemini': None}
    for u in CRIDA_INDEX:
        f = fetch(get, u)
        body = f.pop('_body', b'')
        if f.get('status') == 200:
            f['pdf_links'] = len(pdf_links(body))
            f['examples'] = pdf_links(body)[:3]
        rep['crida_index'].append(f)
    for u in IMD_PAGES:
        f = fetch(get, u)
        body = f.pop('_body', b'')
        if f.get('status') == 200:
            f['pdf_links'] = len(pdf_links(body))
            f['mentions_district'] = len(re.findall(rb'district', body, flags=re.I))
        rep['imd'].append(f)
    s = fetch(get, CRIDA_SAMPLE)
    pdf = s.pop('_body', b'')
    s['is_pdf'] = pdf[:4] == b'%PDF'
    rep['crida_sample'] = s
    if not key:
        rep['gemini'] = {'ok': False, 'note': 'GEMINI_API_KEY secret is empty or missing'}
    else:
        try:
            model = pick_model(gemini_models(get, key))
            g = {'ok': True, 'model': model}
            if model and s['is_pdf']:
                data, usage = gemini_pdf_json(post, key, model, pdf, CALENDAR_PROMPT, CALENDAR_SCHEMA)
                kept, bad = validate_calendar(data.get('crops', []))
                g.update({'test_district': f"{data.get('district')}, {data.get('state')}", 'rows_kept': len(kept),
                          'rows_rejected': len(bad), 'tokens': usage.get('totalTokenCount')})
                os.makedirs(out_dir, exist_ok=True)
                with open(os.path.join(out_dir, 'test_calendar_vaishali.json'), 'w') as fh:
                    json.dump({'source': CRIDA_SAMPLE, 'model': model, 'extracted': data, 'kept': kept, 'rejected': bad},
                              fh, indent=1, ensure_ascii=False)
            rep['gemini'] = g
        except Exception as e:
            msg = str(e).replace(key, '***')                     # never echo the key
            rep['gemini'] = {'ok': False, 'error': msg[:300]}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'sources_probe.json'), 'w') as fh:
        json.dump(rep, fh, indent=1)
    return rep
