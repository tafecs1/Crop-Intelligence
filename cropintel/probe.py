"""Phase 6 step 1 – sources probe: which document sources can GitHub reach, and does the Gemini key work?

Nothing here changes the Sheet or uses Earth Engine. Prints a report and saves data/phase6/sources_probe.json, plus one test
extraction (ICAR-CRIDA contingency plan of Vaishali, Bihar) so the AI output can be checked by eye before scaling up.
The Gemini key is read from the GEMINI_API_KEY environment variable (GitHub secret) and never printed.
"""
import base64, json, os, re, time

UA = {'User-Agent': 'Mozilla/5.0 (CropIntel pipeline; research use)'}
GEMINI = 'https://generativelanguage.googleapis.com/v1beta'

# ICAR-CRIDA district contingency plans: file names are irregular, so we look for an index or a folder listing
CRIDA_INDEX = ['https://www.icar-crida.res.in/Crop_Contingency_Plan.html', 'http://agricoop.nic.in/acp.html',
               'https://www.icar-crida.res.in/contingency.html', 'https://www.icar-crida.res.in/CP.html',
               'https://www.icar-crida.res.in/CP/', 'https://www.icar-crida.res.in/CP/Bihar/',
               'https://www.icar-crida.res.in/CP-2012/statewiseplans/', 'https://agriwelfare.gov.in/en/Contingency',
               'https://www.icar-crida.res.in/']
CRIDA_SAMPLE = 'https://www.icar-crida.res.in/CP/Bihar/BR36_Vaishali_28.12.2013.pdf'
# IMD / ICAR district Agromet Advisory bulletins
IMD_PAGES = ['https://imdagrimet.gov.in/AGDistrictBulletin.php',
             'https://icar-crida.res.in/WDU/2026/JULY_2026/NAAS-Bulletin-27-July-2026.pdf','https://mausam.imd.gov.in/imd_latest/contents/agromet/advisory/district_current_en.php',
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
    'Below is the text of pages from an ICAR-CRIDA District Agriculture Contingency Plan (India); tables may be garbled into '
    'lines. Extract ONLY what the document states in section 1.12 '
    '"Sowing window for 5 major field crops" (or the equivalent sowing-window table). One item per crop × season × farming '
    'situation. Copy the sowing window words exactly into sowing_window_text, then give start/end month (1-12) and week of month '
    '(1-4) only as written. If a value is not in the document, leave it out. Do not add crops, dates or advice that are not in the '
    'document. Give the PDF page number (from the --- PDF page N --- markers) where each row is.')


def fetch(get, url, **kw):
    t = time.time()
    try:
        r = get(url, headers=UA, timeout=60, **kw)
        return {'url': url, 'status': r.status_code, 'bytes': len(r.content), 'secs': round(time.time() - t, 1),
                'type': r.headers.get('content-type', '')[:40], '_body': r.content}
    except Exception as e:
        return {'url': url, 'status': 'error', 'error': f'{type(e).__name__}: {str(e)[:120]}'}


def all_links(html_bytes):
    html = html_bytes.decode('utf-8', 'replace')
    return sorted(set(re.findall(r'href=["\']([^"\'#]+)["\']', html, flags=re.I)))


def absolute(base, href):
    from urllib.parse import urljoin
    return urljoin(base, href.replace(' ', '%20'))


def crawl_crida(get, home='https://www.icar-crida.res.in/', limit=40):
    """Follow homepage links that look like contingency-plan or weekly-bulletin pages (one level) and count the
    district plan PDFs (/CP/…pdf) and weekly National Agromet Advisory bulletins (WDU/…NAAS…pdf) each page links to."""
    f = fetch(get, home)
    body = f.pop('_body', b'')
    if f.get('status') != 200:
        return {'home': f, 'pages': []}
    cands = [absolute(home, h) for h in all_links(body) if re.search(r'contingen|/CP|CP-20|WDU|NAAS|agromet', h, re.I)]
    direct_cp = [c for c in cands if re.search(r'/CP/.+\.pdf$', c, re.I)]
    pages = []
    for u in [c for c in cands if not c.lower().endswith('.pdf')][:limit]:
        g = fetch(get, u)
        b = g.pop('_body', b'')
        links = [absolute(u, h) for h in all_links(b)] if g.get('status') == 200 else []
        cp = [l for l in links if re.search(r'/CP[^/]*/.+\.pdf$', l, re.I)]
        naas = [l for l in links if re.search(r'NAAS.*\.pdf$', l, re.I)]
        pages.append({'url': u, 'status': g.get('status'), 'cp_pdfs': len(cp), 'naas_pdfs': len(naas),
                      'examples': (cp or naas)[:2]})
    pages.sort(key=lambda p: -(p['cp_pdfs'] + p['naas_pdfs']))
    return {'home_links_matching': len(cands), 'home_direct_cp_pdfs': len(direct_cp), 'pages': pages[:12]}


def deep_scan(get, start, limit=60):
    """Index page → its same-site sub-pages (e.g. one page per state) → count district plan PDFs (/CP…/….pdf)."""
    from urllib.parse import urlparse
    f = fetch(get, start)
    body = f.pop('_body', b'')
    if f.get('status') != 200:
        return {'url': start, 'status': f.get('status'), 'cp_pdfs': 0}
    host = urlparse(start).netloc
    links = [absolute(start, h) for h in all_links(body)]
    cp = {l for l in links if re.search(r'/CP[^/]*/.+\.pdf$', l, re.I)}
    subs = [l for l in links if urlparse(l).netloc == host and not l.lower().endswith('.pdf') and l != start][:limit]
    for u in subs:
        g = fetch(get, u)
        b = g.pop('_body', b'')
        if g.get('status') == 200:
            cp |= {l for l in (absolute(u, h) for h in all_links(b)) if re.search(r'/CP[^/]*/.+\.pdf$', l, re.I)}
    return {'url': start, 'status': 200, 'subpages_checked': len(subs), 'cp_pdfs': len(cp), 'examples': sorted(cp)[:3],
            '_all': sorted(cp)}


def pdf_links(html_bytes):
    html = html_bytes.decode('utf-8', 'replace')
    return sorted(set(re.findall(r'href=["\']([^"\']+\.pdf)["\']', html, flags=re.I)))


def pick_model(models, lite=False):
    """Newest generally available Flash (or Flash-Lite) model that supports generateContent (no image / tts / preview)."""
    names = [m['name'].split('/')[-1] for m in models if 'generateContent' in m.get('supportedGenerationMethods', [])]
    ok = [n for n in names if 'flash' in n and (('lite' in n) == lite)
          and not re.search(r'image|tts|audio|live|preview|exp|thinking', n)]
    def ver(n):
        m = re.search(r'(\d+(?:\.\d+)?)', n)
        return float(m.group(1)) if m else 0
    return max(ok, key=ver) if ok else None


def gemini_models(get, key):
    r = get(f'{GEMINI}/models', params={'key': key, 'pageSize': 200}, timeout=60)
    r.raise_for_status()
    return r.json().get('models', [])


def sowing_pages(pdf_bytes, pattern=r'sowing\s*window', extra=1):
    """Text of the pages that hold the sowing-window table (+ the next page), with page numbers. Sending a few pages of text
    instead of the whole PDF keeps each Gemini call small and fast (the whole 20-page PDF timed out at 180 s)."""
    import io
    from pypdf import PdfReader
    pages = [(i + 1, (p.extract_text() or '')) for i, p in enumerate(PdfReader(io.BytesIO(pdf_bytes)).pages)]
    hits = [n for n, t in pages if re.search(pattern, t, re.I)]
    keep = sorted({k for n in hits for k in range(n, n + 1 + extra) if k <= len(pages)})
    return ''.join(f'\n--- PDF page {n} ---\n{pages[n - 1][1]}' for n in keep), keep, len(pages)


def subset_pdf(pdf_bytes, pages):
    """A small PDF with only the given 1-based pages (keeps the table layout for Gemini to read)."""
    import io
    from pypdf import PdfReader, PdfWriter
    r, w = PdfReader(io.BytesIO(pdf_bytes)), PdfWriter()
    for n in pages:
        w.add_page(r.pages[n - 1])
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def gemini_json(post, key, model, text, prompt, schema, timeout=300, pdf_part=None, max_tokens=8192):
    pdfs = pdf_part if isinstance(pdf_part, (list, tuple)) else ([pdf_part] if pdf_part else [])
    parts = [{'inline_data': {'mime_type': 'application/pdf', 'data': base64.b64encode(p).decode()}} for p in pdfs]
    base = {'contents': [{'parts': parts + [{'text': prompt + '\n\nDOCUMENT TEXT (same pages):\n' + text}]}],
            'generationConfig': {'temperature': 0, 'responseMimeType': 'application/json', 'responseSchema': schema,
                                 'maxOutputTokens': max_tokens}}
    attempts = [dict(base, generationConfig=dict(base['generationConfig'], thinkingConfig={'thinkingBudget': 0})), base, base]
    last = ''
    for body in attempts:
        try:
            r = post(f'{GEMINI}/models/{model}:generateContent', params={'key': key}, json=body, timeout=timeout)
        except Exception as e:                                  # timeout / connection – retry once more
            last = f'{type(e).__name__}'
            continue
        if r.status_code == 200:
            break
        last = f'Gemini HTTP {r.status_code}: {r.text[:1500]}'
        if r.status_code not in (400, 429, 500, 503):
            raise RuntimeError(last)
        if r.status_code == 429:                                # quota: let the caller decide (wait or switch model)
            raise RuntimeError(last)
        time.sleep(20 if r.status_code == 503 else 5)
    else:
        raise RuntimeError(last or 'Gemini call failed')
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
    rep['crida_crawl'] = crawl_crida(get)
    rep['crida_deep'] = []
    for u in CRIDA_INDEX[:2]:
        d = deep_scan(get, u)
        allp = d.pop('_all', [])
        if allp:
            os.makedirs(out_dir, exist_ok=True)
            with open(os.path.join(out_dir, 'crida_plan_urls.txt'), 'w') as fh:
                fh.write('\n'.join(allp))
        rep['crida_deep'].append(d)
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
                text, pages, n_pages = sowing_pages(pdf)
                g.update({'pdf_pages': n_pages, 'pages_sent': pages, 'chars_sent': len(text)})
                if not text:
                    raise RuntimeError('no "sowing window" page found in the PDF text')
                data, usage = gemini_json(post, key, model, text, CALENDAR_PROMPT, CALENDAR_SCHEMA,
                                          pdf_part=subset_pdf(pdf, pages))
                kept, bad = validate_calendar(data.get('crops', []))
                g.update({'test_district': f"{data.get('district')}, {data.get('state')}", 'rows_kept': len(kept),
                          'rows_rejected': len(bad), 'tokens': usage.get('totalTokenCount'),
                          'kept': [f"{r['crop']} | {r['season']} | {r.get('farming_situation', '')} | {r['sowing_window_text']}"
                                   for r in kept],
                          'rejected': [f"{r.get('crop')} | {r.get('sowing_window_text')} | {r['rejected_because']}" for r in bad]})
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
