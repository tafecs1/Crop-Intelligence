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
    import io
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for t in pages:
        c.drawString(72, 720, t)
        c.showPage()
    c.save()
    return buf.getvalue()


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
