import datetime as dt, json, math
import numpy as np
import pandas as pd
from cropintel import config, current as CUR, nasa as N, tabs as T, extract as X
from test_calendars import MASTER
from test_window import CAL, MIX
from test_intelligence import _ideal, TODAY

NPX = 81                                   # 9 × 9 window
CROP, FOREST = range(0, 40), range(40, 61)  # the rest is town


def ndvi_of(px, day):
    if px in CROP:                         # two seasons a year, 0.2 … 0.8
        return 0.5 + 0.3 * math.sin(2 * math.pi * day.timetuple().tm_yday / 182.5)
    return 0.85 if px in FOREST else 0.10


class R:
    def __init__(self, status, payload=None):
        self.status_code, self._p, self.headers = status, payload, {}
        self.content = json.dumps(payload).encode() if payload is not None else b''

    def json(self):
        return self._p


class Fake:
    """ORNL-like service: MOD13Q1 and VNP13A1 exist, MYD13Q1 not; per-band answers when band_only=True."""
    BANDS = {'MOD13Q1': ['250m_16_days_red_reflectance', '250m_16_days_NIR_reflectance', '250m_16_days_blue_reflectance',
                         '250m_16_days_pixel_reliability', '250m_16_days_NDVI'],
             'VNP13A1': ['500_m_16_days_red_reflectance', '500_m_16_days_NIR_reflectance', '500_m_16_days_blue_reflectance',
                         '500_m_16_days_green_reflectance', '500_m_16_days_SWIR1_reflectance', '500_m_16_days_SWIR2_reflectance',
                         '500_m_16_days_pixel_reliability']}

    def __init__(self, last=dt.date(2026, 12, 3), band_only=False):
        self.last, self.band_only, self.calls = last, band_only, 0
        d, self.dates = dt.date(2024, 11, 1), []
        while d <= last:
            self.dates.append(d)
            d += dt.timedelta(days=16)

    def md(self, d):
        return f'A{d.year}{d.timetuple().tm_yday:03d}'

    def value(self, band, px, d):
        if 'reliability' in band:
            return 3 if d.month == 7 and px % 2 else 0          # some monsoon cloud
        v = ndvi_of(px, d)
        red = 0.06
        nir = red * (1 + v) / (1 - v)
        b = band.lower()
        refl = red if 'red_' in b else nir if 'nir' in b else 0.04 if 'blue' in b else 0.08 if 'green' in b else 0.20
        return round(refl * 10000)

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls += 1
        prod, what = url.split('/')[-2:]
        if prod not in self.BANDS:
            return R(404)
        if what == 'bands':
            return R(200, {'bands': [{'band': b} for b in self.BANDS[prod]]})
        if what == 'dates':
            return R(200, {'dates': [{'modis_date': self.md(d), 'calendar_date': d.isoformat()} for d in self.dates]})
        s, e = params['startDate'], params['endDate']
        ds = [d for d in self.dates if s <= self.md(d) <= e][:10]
        bands = [params['band']] if 'band' in params else (self.BANDS[prod][:1] if self.band_only else self.BANDS[prod])
        return R(200, {'ncols': 9, 'nrows': 9, 'subset': [
            {'band': b, 'modis_date': self.md(d), 'calendar_date': d.isoformat(), 'data': [self.value(b, p, d) for p in range(NPX)]}
            for b in bands for d in ds]})


def _run(tmp_path, monkeypatch, fake, today=TODAY):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    m = MASTER.assign(lat=MASTER.lat.astype(float), lon=MASTER.lon.astype(float))
    return N.refresh(fake, m, today, minutes=5, workers=2, sleep=lambda s: None)


def test_indices_and_crop_pixels():
    b = {'red': np.array([0.05]), 'nir': np.array([0.30]), 'blue': np.array([0.03]), 'green': np.array([0.08]),
         'swir1': np.array([0.20])}
    i = N.indices(b)
    assert abs(i['NDVI'][0] - 0.25 / 0.35) < 1e-9 and abs(i['NDMI'][0] - 0.1 / 0.5) < 1e-9 and i['NDWI'][0] < 0
    days = [dt.date(2025, 1, 1) + dt.timedelta(days=16 * k) for k in range(40)]
    stack = np.array([[ndvi_of(p, d) for p in range(NPX)] for d in days])
    px, basis = N.crop_pixels(stack)
    assert px == list(CROP) and basis == N.CROP_RULE
    px, basis = N.crop_pixels(np.full((40, 5), 0.85))
    assert len(px) == 5 and 'all land pixels' in basis


def test_refresh_history_then_upkeep(tmp_path, monkeypatch):
    rep = _run(tmp_path, monkeypatch, Fake())
    assert rep['vi_product'] == 'MOD13Q1' and rep['water_product'] == 'VNP13A1'
    assert rep['products']['MOD13Q1']['history_done_today'] == len(MASTER)
    assert rep['products']['MYD13Q1'] == 'not available from the service'
    pix = N.load_pixels('MOD13Q1')
    assert pix['1'][0] == list(CROP)
    assert N.load_state()['modes']['MOD13Q1'] == 'all'
    f2 = Fake(last=dt.date(2026, 12, 19))                           # one new composite
    rep2 = _run(tmp_path, monkeypatch, f2, today=dt.date(2026, 12, 21))
    assert rep2['products']['MOD13Q1']['upkeep_done'] == len(MASTER) and rep2['products']['MOD13Q1']['history_done_today'] == 0
    assert f2.calls < len(MASTER) * 2 * 2 + 10                       # one subset call per tehsil and product (+ info)
    obs = N.load_obs('MOD13Q1')
    assert obs.groupby('tehsil_lgd').date.max().eq('2026-12-09').all()


def test_band_by_band_mode(tmp_path, monkeypatch):
    rep = _run(tmp_path, monkeypatch, Fake(band_only=True))
    assert N.load_state()['modes']['MOD13Q1'] == 'band' and rep['products']['MOD13Q1']['history_done_today'] == len(MASTER)


class FakeModisEnded(Fake):
    def __call__(self, url, params=None, headers=None, timeout=None):
        r = super().__call__(url, params, headers, timeout)
        if url.endswith('MOD13Q1/dates'):                        # Terra stopped delivering in September
            r._p['dates'] = [x for x in r._p['dates'] if x['calendar_date'] < '2026-09-01']
        return r


def test_ended_product_falls_back_to_viirs(tmp_path, monkeypatch):
    rep = _run(tmp_path, monkeypatch, FakeModisEnded())
    assert rep['vi_product'] == 'VNP13A1' and 'MOD13Q1' not in rep['products']
    assert rep['products']['VNP13A1']['history_done_today'] == len(MASTER)


def test_tabs_and_current_use_nasa(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch, Fake())
    months = X.month_list('2026-11', 24)
    fr = N.monthly('MOD13Q1', months)
    assert '2026-11' in fr and fr['2026-11'].NDVI_median.notna().all()
    nz = [('NASA MODIS Terra 250 m', fr), ('NASA VIIRS 500 m', N.monthly('VNP13A1', months))]
    ndvi = T.build('NDVI', months, {}, MASTER, 'R', nasa=nz).set_index('Tehsil LGD Code')
    assert ndvi.loc['1', 'Source / Resolution'] == 'NASA MODIS Terra 250 m' and ndvi.loc['1', 'Valid Months (out of 24)'] >= 20
    assert ndvi.loc['1', 'Cropland Sample Points'] == len(CROP)
    ndwi = T.build('NDWI', months, {}, MASTER, 'R', nasa=nz).set_index('Tehsil LGD Code')
    assert ndwi.loc['1', 'Source / Resolution'] == 'NASA VIIRS 500 m'
    ndre = T.build('NDRE', months, {}, MASTER, 'R', nasa=nz).set_index('Tehsil LGD Code')
    assert ndre.loc['1', 'Latest Value'] is None and 'red-edge' in ndre.loc['1', 'QC Flags']
    vi, wa = N.latest('MOD13Q1'), N.latest('VNP13A1')
    assert 'change_45d' in vi['1'] and 'vs_last_year' in vi['1']
    df, rep = CUR.build(_ideal(), MIX, MASTER, TODAY, 'RUN-T', 'test', frames={},
                        nasa={'vi': vi, 'water': wa, 'monthly': {'1': ['0.50 (Nov-26)']}})
    assert rep['blank_cells'] == 0
    r = df[df['Tehsil LGD Code'] == '1'].iloc[0]
    assert isinstance(r['NDVI'], float) and isinstance(r['NDMI'], float) and r['NDRE (red-edge)'] == CUR.NO_NDRE
    assert 'NASA MODIS' in r['S2 Scenes / S1 Scenes'] and 'NASA VIIRS' in r['S2 Scenes / S1 Scenes']
    assert r['NDVI Trend (monthly, oldest to latest)'].split(' (')[0] in ('Rising', 'Falling', 'Stable')
