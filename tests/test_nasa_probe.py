import json, os
from cropintel import nasa_probe as NP


class R:
    def __init__(self, status, payload=None, text='', headers=None):
        self.status_code, self._p, self.headers = status, payload, headers or {}
        self.text = text if payload is None else json.dumps(payload)
        self.content = self.text.encode()

    def json(self):
        if self._p is None:
            raise ValueError
        return self._p


DATES = [f'A2026{d:03d}' for d in range(1, 340, 16)]


def fake_get(url, params=None, headers=None, timeout=None):
    if url.endswith('/products'):
        return R(200, {'products': [{'product': p} for p in ('MOD13Q1', 'MOD09A1', 'VNP13A1')]})
    if url.endswith('/bands'):
        return R(200, {'bands': [{'band': '250m_16_days_NDVI'}, {'band': '250m_16_days_EVI'}]})
    if url.endswith('/dates'):
        return R(200, {'dates': [{'modis_date': d, 'calendar_date': d} for d in DATES]})
    if url.endswith('/subset'):
        bands = [params['band']] if params.get('band') else ['250m_16_days_NDVI', '250m_16_days_EVI']
        return R(200, {'scale': '0.0001', 'subset': [{'band': b, 'calendar_date': d, 'data': [5000] * 81}
                                                       for b in bands for d in DATES[-10:]]})
    if 'vedas' in url:
        return R(200, text='<html>NDVI district</html>')
    return R(403, text='forbidden')


def test_probe_report(tmp_path):
    rep = NP.run(fake_get, str(tmp_path), sleep=lambda s: None)
    o = rep['ornl']
    assert o['products']['available']['MOD13Q1'] and not o['products']['available']['MYD13Q1']
    assert o['MOD13Q1']['subset_all_bands']['pixels_per_record'] == 81
    assert o['speed_sequential']['ok'] == len(NP.SPOTS)
    e = o['estimate']
    assert e['all_bands_in_one_call'] and e['calls_per_tehsil_history'] == 5 + 10 and e['days_for_history'] >= 0
    assert rep['vedas'][0]['status'] == 200 and 'ndvi' in rep['vedas'][0]['mentions']
    assert rep['aikosh'][0]['status'] == 403
    assert os.path.exists(tmp_path / 'report.json')


def test_probe_survives_network_errors(tmp_path):
    def broken(*a, **k):
        raise ConnectionError('blocked')
    rep = NP.run(broken, str(tmp_path), sleep=lambda s: None)
    assert rep['ornl']['products']['status'] == 'error' and 'estimate' not in rep['ornl']
