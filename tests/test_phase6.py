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


def test_run_end_to_end_with_fakes_never_leaks_key(tmp_path):
    key = 'SECRET-123'
    pdf = b'%PDF-1.4 fake'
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
        return R(status=404)

    def post(url, **k):
        assert k['json']['generationConfig']['responseMimeType'] == 'application/json'
        return R(j={'candidates': [{'content': {'parts': [{'text': json.dumps(out)}]}}], 'usageMetadata': {'totalTokenCount': 900}})

    rep = probe.run(get, post, str(tmp_path), key)
    assert rep['gemini']['ok'] and rep['gemini']['rows_kept'] == 1 and rep['crida_sample']['is_pdf']
    assert any(f.get('pdf_links') == 1 for f in rep['crida_index'])
    assert key not in (tmp_path / 'sources_probe.json').read_text()

    def bad_post(url, **k):
        raise RuntimeError(f'boom {url} key={key}')
    rep = probe.run(get, bad_post, str(tmp_path), key)
    assert not rep['gemini']['ok'] and key not in json.dumps(rep)


def test_step_registered():
    assert 'sources-probe' in main.STEPS
