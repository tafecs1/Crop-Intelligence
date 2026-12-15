import datetime as dt
import pandas as pd
from cropintel import window as W, reference as R
from test_calendars import MASTER

CAL = pd.DataFrame([
    dict(district_lgd='700', crop='Rice', season='Kharif', farming_situation='Irrigated', sowing_start_month=6, sowing_start_week=3,
         sowing_end_month=7, sowing_end_week=2, sowing_window_text='3rd week of June - 2nd week of July', pdf_page=6,
         plan_date='2014-03-12', plan_district='Bardhaman', source_url='https://x/a.pdf', flags=''),
    dict(district_lgd='700', crop='Rice', season='Kharif', farming_situation='Rainfed', sowing_start_month=7, sowing_start_week=1,
         sowing_end_month=7, sowing_end_week=4, sowing_window_text='July', pdf_page=6, plan_date='2014-03-12',
         plan_district='Bardhaman', source_url='https://x/a.pdf', flags=''),
    dict(district_lgd='230', crop='Wheat', season='Rabi', farming_situation='', sowing_start_month=11, sowing_start_week=2,
         sowing_end_month=12, sowing_end_week=1, sowing_window_text='2nd week Nov - 1st week Dec', pdf_page=7,
         plan_date='2014-03-12', plan_district='Vaishali', source_url='https://x/b.pdf', flags='')])
MIX = pd.DataFrame([
    dict(district_lgd='700', crop='Rice', season='Kharif', area_ha=1000.0, state_area_ha=None, source='DES', evidence='Official (district)'),
    dict(district_lgd='701', crop='Rice', season='Kharif', area_ha=None, state_area_ha=50000.0, source='DES state', evidence='Official (state level)'),
    dict(district_lgd='702', crop='Wheat', season='Rabi', area_ha=500.0, state_area_ha=None, source='DES', evidence='Official (district)'),
    dict(district_lgd='214', crop='Wheat', season='Rabi', area_ha=500.0, state_area_ha=None, source='DES', evidence='Official (district)'),
    dict(district_lgd='214', crop='Sugarcane', season='Kharif', area_ha=50.0, state_area_ha=None, source='DES', evidence='Official (district)'),
    dict(district_lgd='214', crop='Jute', season='Kharif', area_ha=20.0, state_area_ha=None, source='DES', evidence='Official (district)')])


def test_window_never_blank_and_follows_the_chain():
    df, rep = W.build(MIX, CAL, MASTER, dt.date(2026, 12, 15), 'RUN-T')
    assert rep['blank_cells'] == 0 and not df.drop(columns=['Crop Area (ha)']).isna().any().any()
    ev = {(r['District LGD Code'], r.Crop): r['Ideal Window Evidence'] for _, r in df.iterrows()}
    assert ev[('700', 'Rice')].startswith('Official plan')
    assert ev[('701', 'Rice')] == 'Inferred – nearest district plan'           # Purba Bardhaman plan, ~95 km, same state
    assert ev[('702', 'Wheat')].startswith('Inferred – India median')          # only Bihar has a wheat plan
    assert ev[('214', 'Sugarcane')] == 'Reference calendar'
    own = df[(df['District LGD Code'] == '700')].iloc[0]
    assert own['Ideal Sowing Window'] == '15-Jun-2026 to 31-Jul-2026'          # union of irrigated + rainfed rows
    assert 'Irrigated' in own['Farming Situation'] and own['Final Crop Stage (current)'].startswith('Season over')
    wheat = df[(df['District LGD Code'] == '702')].iloc[0]
    assert 'after sowing' in wheat['Final Crop Stage (current)'] and wheat['Days to Harvest'] > 0
    assert df.loc[df['District LGD Code'] == '701', 'Crop Area (ha)'].iloc[0] > 0  # state-level crop gets an estimated area
    assert set(df['District LGD Code']) == set(MASTER.district_lgd)            # uncovered districts get a labelled crop list
    assert 'nearest district' in ' '.join(df.loc[df['District LGD Code'] == '800', 'QC Flags'])


def test_reference_stages_cover_all_buckets_in_order():
    for crop, seasons in R.D.items():
        for season, (a, b) in seasons.items():
            t, src = R.stages(crop, (a + b) // 2)
            assert [x[0] for x in t] == R.BUCKETS, crop
            days = [x[2] for x in t]
            assert days == sorted(days) and days[-1] == (a + b) // 2 and src, crop
            assert R.ref_sowing(crop, season)[0]
