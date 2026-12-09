import json
from cropintel import probe, main


class R:
    def __init__(self, status=200, content=b'', j=None, headers=None):
        self.status_code, self.content, self._j, self.headers = status, content, j, headers or {}
        self.text = content.decode('utf-8', 'replace')

    def json(self):
        return self._j

    def raise_for_status(self):
        if self.status_code != 200:
            raise RuntimeError(self.status_code)


def test_pick_model_prefers_newest_plain_flash():
    ms = [{'name': f'models/{n}', 'supportedGenerationMethods': ['generateContent']} for n in
          ['gemini-2.5-flash', 'gemini-3.5-flash', 'gemini-3.5-flash-lite', 'gemini-3.8-flash-preview', 'gemini-3.5-pro',
           'gemini-3.5-flash-image']]
    assert probe.pick_model(ms) == 'gemini-3.5-flash'


def test_validate_calendar_rejects_bad_months():
    kept, bad = probe.validate_calendar([
        {'crop': 'Rice', 'season': 'Kharif', 'sowing_window_text': '3rd week of June', 'sowing_start_month': 6,
         'sowing_start_week': 3, 'sowing_end_month': 7},
        {'crop': 'Wheat', 'season': 'Rabi', 'sowing_window_text': 'Nov', 'sowing_start_month': 13, 'sowing_end_month': 12},
        {'crop': 'Gram', 'season': 'Rabi', 'sowing_window_text': '', 'sowing_start_month': 10, 'sowing_end_month': 11}])
    assert [k['crop'] for k in kept] == ['Rice'] and len(bad) == 2 and 'sowing_start_month=13' in bad[0]['rejected_because']


def make_pdf(pages):
    """Tiny hand-built PDF (one text line per page) – no extra test dependency."""
    objs = ['<< /Type /Catalog /Pages 2 0 R >>', None, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    kids = []
    for t in pages:
        stream = f'BT /F1 12 Tf 72 720 Td ({t}) Tj ET'
        objs.append(f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream')
        objs.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> '
                    f'/Contents {len(objs)} 0 R >>')
        kids.append(f'{len(objs)} 0 R')
    objs[1] = f'<< /Type /Pages /Kids [{" ".join(kids)}] /Count {len(kids)} >>'
    out, offs = '%PDF-1.4\n', []
    for i, o in enumerate(objs, 1):
        offs.append(len(out.encode()))
        out += f'{i} 0 obj\n{o}\nendobj\n'
    x = len(out.encode())
    out += f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n' + ''.join(f'{o:010d} 00000 n \n' for o in offs)
    out += f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n'
    return out.encode()


def test_sowing_pages_finds_table_and_next_page():
    pdf = make_pdf(['District profile', '1.12 Sowing window for 5 major field crops Rice 3rd week of June', 'continued Wheat',
                    'Contingency measures'])
    text, pages, n = probe.sowing_pages(pdf)
    assert pages == [2, 3] and n == 4 and 'PDF page 2' in text and 'Rice 3rd week of June' in text


def test_run_end_to_end_with_fakes_never_leaks_key(tmp_path):
    key = 'SECRET-123'
    pdf = make_pdf(['profile', 'Sowing window for 5 major field crops: Rice 3rd week of June'])
    out = {'state': 'Bihar', 'district': 'Vaishali', 'crops': [
        {'crop': 'Rice', 'season': 'Kharif', 'sowing_window_text': '3rd week of June', 'sowing_start_month': 6,
         'sowing_end_month': 6}]}

    def get(url, **k):
        if url.endswith('/models'):
            return R(j={'models': [{'name': 'models/gemini-3.5-flash', 'supportedGenerationMethods': ['generateContent']}]})
        if url.endswith('.pdf'):
            return R(content=pdf)
        if 'Bihar/' in url:
            return R(content=b'<a href="BR36_Vaishali.pdf">x</a>')
        if url == 'https://www.icar-crida.res.in/':
            return R(content=b'<a href="contingency_plans.html">Contingency plans</a><a href="jobs.pdf">j</a>')
        if url.endswith('contingency_plans.html'):
            return R(content=b'<a href="CP/Bihar/BR36 Vaishali.pdf">a</a><a href="CP/Bihar/BR27_Patna.pdf">b</a>')
        return R(status=404)

    def post(url, **k):
        assert k['json']['generationConfig']['responseMimeType'] == 'application/json'
        return R(j={'candidates': [{'content': {'parts': [{'text': json.dumps(out)}]}}], 'usageMetadata': {'totalTokenCount': 900}})

    rep = probe.run(get, post, str(tmp_path), key)
    assert rep['gemini']['ok'] and rep['gemini']['rows_kept'] == 1 and rep['crida_sample']['is_pdf']
    assert any(f.get('pdf_links') == 1 for f in rep['crida_index'])
    top = rep['crida_crawl']['pages'][0]
    assert top['cp_pdfs'] == 2 and any(e.endswith('CP/Bihar/BR36%20Vaishali.pdf') for e in top['examples'])
    assert rep['gemini']['pages_sent'] == [2]
    assert key not in (tmp_path / 'sources_probe.json').read_text()

    def bad_post(url, **k):
        raise RuntimeError(f'boom {url} key={key}')
    rep = probe.run(get, bad_post, str(tmp_path), key)
    assert not rep['gemini']['ok'] and key not in json.dumps(rep)


def test_step_registered():
    assert 'sources-probe' in main.STEPS


def test_deep_scan_follows_state_pages():
    def get(url, **k):
        if url.endswith('Crop_Contingency_Plan.html'):
            return R(content=b'<a href="cp_bihar.html">Bihar</a><a href="https://other.site/x.html">x</a>')
        if url.endswith('cp_bihar.html'):
            return R(content=b'<a href="CP/Bihar/BR36 Vaishali.pdf">V</a><a href="CP/Bihar/BR27_Patna.pdf">P</a>')
        return R(status=404)
    d = probe.deep_scan(get, 'https://www.icar-crida.res.in/Crop_Contingency_Plan.html')
    assert d['cp_pdfs'] == 2 and d['subpages_checked'] == 1 and len(d['_all']) == 2


def test_subset_pdf_keeps_only_requested_pages():
    import io
    from pypdf import PdfReader
    pdf = make_pdf(['a', 'b sowing window', 'c', 'd'])
    sub = probe.subset_pdf(pdf, [2, 3])
    r = PdfReader(io.BytesIO(sub))
    assert len(r.pages) == 2 and 'sowing window' in r.pages[0].extract_text()
