import datetime as dt
import pandas as pd
from cropintel import current as CUR, extract as X, tabs as T, weather as Wx, window as W
from test_calendars import MASTER
from test_window import CAL, MIX
from test_phase4 import frame

TODAY = dt.date(2026, 12, 15)


def _ideal():
    df, _ = W.build(MIX, CAL, MASTER, TODAY, 'RUN-T')
    return df


def test_late_sowing_window_is_noted_not_used():
    cal = pd.concat([CAL, CAL.iloc[[2]].assign(farming_situation='Late sown', sowing_start_month=12, sowing_start_week=2,
                                                sowing_end_month=1, sowing_end_week=2, sowing_window_text='2nd wk Dec - 2nd wk Jan')])
    own = W.own_windows(cal)
    w = own[(own.district_lgd == '230') & (own.crop == 'Wheat')].iloc[0]
    assert W.offsets(11, 2, 12, 1, 'Rabi') == (w.s, w.e) and 'late-sowing window' in w['flags']


def test_state_median_needs_three_plans():
    ow = pd.DataFrame({'state': ['A', 'A', 'B', 'B', 'B'], 'crop': 'Rice', 'season': 'Kharif', 's': [90] * 5, 'e': [120] * 5})
    med = W._medians(ow, ['state', 'crop', 'season'], W.MIN_STATE_PLANS)
    assert ('B', 'Rice', 'Kharif') in med and ('A', 'Rice', 'Kharif') not in med


def test_current_tab_has_no_blanks_and_uses_shares():
    ideal = _ideal()
    npts = pd.DataFrame({'tehsil_lgd': MASTER.tehsil_lgd, 'n_points': 300})
    frames = {'2026-11': (frame('2026-11', {'2': 0.4, '3': 0.2}), 100)}
    wx = {'2': {'rain_30d_mm': 2.0, 'rainy_days_30d': 0, 'longest_dry_spell_d': 30, 'tmax_mean_c': 28.0, 'tmin_mean_c': 12.0,
                'hot_days_35c': 0, 'cold_days_5c': 0, 'rain_next_7d_mm': 0.0, 'period': '15-Nov-2026 to 14-Dec-2026'}}
    df, rep = CUR.build(ideal, MIX, MASTER, TODAY, 'RUN-T', 'test', weather=wx, frames=frames, npts=npts)
    assert rep['blank_cells'] == 0 and list(df.columns) == CUR.HEADER
    assert set(df['Tehsil LGD Code']) == set(MASTER.tehsil_lgd)
    wheat = df[(df.Crop == 'Wheat') & (df['Tehsil LGD Code'] == '2')].iloc[0]       # one tehsil → full district area
    assert wheat['Estimated Crop Area Ha'] == wheat['District Crop Area Ha (Govt/ISRO)']
    assert wheat['Crop Health Status'].startswith('At risk') and 'dry spell' in wheat['Crop Health Status']
    assert 'Observed' in wheat['Evidence Classification'] and '100 m' in wheat['Satellite Signal']
    dom = CUR.dominant(df)
    assert dom['2'][0] == 'Wheat'


def test_weather_summary_and_refresh_round_robin(tmp_path, monkeypatch):
    monkeypatch.setattr(Wx, 'path', lambda: str(tmp_path / 'cells.csv'))
    days = [TODAY - dt.timedelta(days=31 - i) for i in range(38)]
    daily = {'time': [d.isoformat() for d in days], 'precipitation_sum': [0.0] * 25 + [10.0] * 13,
             'temperature_2m_max': [36.0] * 38, 'temperature_2m_min': [10.0] * 38}
    s = Wx.summarise(daily, TODAY)
    assert s['longest_dry_spell_d'] == 24 and s['rainy_days_30d'] == 6 and s['rain_next_7d_mm'] == 70.0

    class Resp:
        status_code = 200
        def __init__(self, n): self.n = n
        def raise_for_status(self): pass
        def json(self): return [{'daily': daily}] * self.n
    calls = []
    def get(url, params, timeout):
        n = len(params['latitude'].split(','))
        calls.append(n)
        return Resp(n)
    cache = Wx.refresh(get, MASTER, TODAY, pause=0, log=lambda *a: None)          # first run: every (new) cell
    assert len(cache) == len(set(Wx.cells_of(MASTER))) and sum(calls) == len(cache)
    calls.clear()
    Wx.refresh(get, MASTER, TODAY + dt.timedelta(days=1), share=7, pause=0, log=lambda *a: None)
    assert sum(calls) == -(-len(cache) // 7)                                      # then one seventh a day
    txt, status = Wx.signal(s, 'Harvest')
    assert 'heavy rain forecast at harvest' in status and '24 d' in txt


def test_weekly_plan_base_first_then_30m_within_budget():
    months = X.month_list('2026-12', 24)
    have = lambda ym, s: (s == 100 and ym >= '2026-06')
    plan = X.plan_week(months, have, lambda ym, s: 'todo', {100: 5.0, 30: 22.0}, used_h=10, max_months=6)
    assert plan[:4] == [('2026-05', 100), ('2026-04', 100), ('2026-03', 100), ('2026-02', 100)] or plan[0][1] == 100
    assert sum(5.0 if s == 100 else 22.0 for _, s in plan) <= 110 and len(plan) <= 6
    first = X.plan_week(months, lambda ym, s: False, lambda ym, s: 'todo', {100: None, 30: None}, used_h=0)
    assert first == [('2026-12', 100)]                                              # unmeasured: one month to measure cost


def test_tabs_take_finest_reading_per_month(tmp_path, monkeypatch):
    months = X.month_list('2026-11', 24)
    frames = {'2026-10': (frame('2026-10', {'1': 0.5}), 100), '2026-11': (frame('2026-11', {'1': 0.6}), 30)}
    df = T.build('NDVI', months, frames, MASTER, 'R', crops={'1': ('Wheat', 'Rabi', 'Tillering')}).set_index('Tehsil LGD Code')
    assert df.loc['1', 'Source / Resolution'] == 'Sentinel-2 30 m' and df.loc['1', 'Month Sources'] == 'Sentinel-2 30 m: 1, Sentinel-2 100 m: 1 month(s)'
    assert df.loc['1', 'Dominant Crop'] == 'Wheat' and df.loc['2', 'Dominant Crop'].startswith('No crop')
