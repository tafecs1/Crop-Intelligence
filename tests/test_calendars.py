import json, os
import pandas as pd
from cropintel import calendars as K, main
from test_phase6 import R, make_pdf

BASE = 'https://www.icar-crida.res.in/'
MASTER = pd.DataFrame([
    # state, district, district_lgd, tehsil_lgd, area_ha, lat, lon
    ('BIHAR', 'Vaishali', '230', '1', '100', '25.7', '85.2'),
    ('BIHAR', 'Purbi Champaran', '214', '2', '100', '26.6', '84.9'),
    ('WEST BENGAL', 'Purba Bardhaman', '700', '3', '100', '23.2', '87.9'),
    ('WEST BENGAL', 'Paschim Bardhaman', '701', '4', '100', '23.6', '87.1'),
    ('WEST BENGAL', 'Medinipur West', '702', '5', '100', '22.4', '87.3'),
    ('MANIPUR', 'Senapati', '800', '6', '100', '25.3', '94.0'),
    ('ANDHRA PRADESH', 'Y.S.R.', '900', '7', '100', '14.5', '78.8'),
    ('TELANGANA', 'Ranga Reddy', '950', '8', '100', '17.3', '78.4'),
], columns=['state', 'district', 'district_lgd', 'tehsil_lgd', 'area_ha', 'lat', 'lon']).assign(tehsil='t', state_lgd='s')


def test_parse_plan_url_cleans_names_and_dates():
    cases = {
        'CP/Bihar/BR36_Vaishali_12.03.2014.pdf': ('Bihar', 'Vaishali'),
        'CP/Chattisgarh/CHH-17-Narayanpur draft plan.pdf': ('Chhattisgarh', 'Narayanpur'),
        'CP/Manipur/MPUR_9_SENAPATI.pdf': ('Manipur', 'SENAPATI'),
        'CP/West Bengal/WestBengal-10-Malda.pdf': ('West Bengal', 'Malda'),
        'CP/Maharastra/Beed 3.pdf': ('Maharashtra', 'Beed'),
        'CP/Gujarat/Kheda  04.105.2011.pdf': ('Gujarat', 'Kheda'),
        'CP/Andhra Pradesh/Kadapa 31 jan.pdf': ('Andhra Pradesh', 'Kadapa'),
        'CP/Assam/Lakhimpur 5.6..pdf': ('Assam', 'Lakhimpur'),
        'CP/West Bengal/North 24 Parganas.pdf': ('West Bengal', 'North 24 Parganas'),
        'CP-2012/statewiseplans/Andhra%20pradesh%20(Pdf)/ANGRAU,%20Hyderabad/AP17 Prakasam 31.1.2011.pdf': ('Andhra Pradesh', 'Prakasam'),
        'CP-2012/statewiseplans/Goa/1North Goa.pdf': ('Goa', 'North Goa'),
        'CP-2012/statewiseplans/Maharastra(Pdf)/MAU,%20Parbhani/Maharashtra 27-Beed-3 1-12-2011.pdf': ('Maharashtra', 'Beed'),
    }
    for path, (st, d) in cases.items():
        s, name, _, upd = K.parse_plan_url(BASE + path.replace(' ', '%20'))
        assert (s, name) == (st, d), path
        assert upd == path.startswith('CP/')
    assert K.parse_plan_url(BASE + 'CP/Bihar/BR36_Vaishali_12.03.2014.pdf')[2].isoformat() == '2014-03-12'


def test_plan_index_aliases_successor_and_one_plan_per_district():
    urls = [BASE + u for u in ['CP/Bihar/BR36_Vaishali_12.03.2014.pdf', 'CP-2012/statewiseplans/Bihar%20(Pdf)/Vaishali.pdf',
                               'CP/Bihar/East%20Champaran.pdf', 'CP/West%20Bengal/Bardhaman.pdf',
                               'CP/West%20Bengal/Paschim%20Medinapur.pdf', 'CP/Manipur/MPUR_9_SENAPATI.pdf',
                               'CP/Andhra%20Pradesh/Kadapa%2031%20jan.pdf', 'CP/Andhra%20Pradesh/RangaReddy.pdf']]
    df = K.plan_index(urls, MASTER)
    got = dict(zip(df.url.str.rsplit('/', n=1).str[-1], df.district_lgd))
    assert got['East%20Champaran.pdf'] == '214' and got['Bardhaman.pdf'] == '700' and got['Paschim%20Medinapur.pdf'] == '702'
    assert got['MPUR_9_SENAPATI.pdf'] == '800' and got['Kadapa%2031%20jan.pdf'] == '900' and got['RangaReddy.pdf'] == '950'
    v = df[df.district_lgd == '230']
    assert len(v) == 2 and v[v.chosen].url.iloc[0].endswith('BR36_Vaishali_12.03.2014.pdf')   # updated folder wins
    assert df.chosen.sum() == 7


def test_raigarh_alias_only_in_maharashtra():
    assert K.lgd_name('Maharashtra', 'Raigarh') == 'raigad'
    assert K.lgd_name('Chhattisgarh', 'Raigarh') == 'Raigarh'


def test_check_season_and_crop_names():
    assert K.check_season('Kharif', 3)[0] == 'Summer'
    assert K.check_season('Kharif', 6) == ('Kharif', '')
    assert K.crop_name('Rai & Mustard')[0] == 'Rapeseed & Mustard'
    assert K.crop_name('Paddy (Upland)') == ('Rice', True)
    assert K.crop_name('Dragon fruit') == ('Dragon Fruit', False)


def test_nearest_plan_prefers_same_state():
    cent = K.centroids(MASTER)
    near = K.nearest_plans(['701'], ['700', '702', '230'], cent)
    assert near['701'][0] == '700' and 50 < near['701'][1] < 120


def _raw(tmp, url, lgd, rows, status='ok'):
    os.makedirs(tmp / K.RAW_DIR, exist_ok=True)
    (tmp / K.RAW_DIR / (K.slug(url) + '.json')).write_text(json.dumps(
        {'url': url, 'state': 'x', 'district': 'x', 'district_lgd': lgd, 'status': status, 'plan_date': None, 'rows': rows}))


def test_build_fills_missing_districts_from_nearest_plan(tmp_path):
    row = {'crop': 'Paddy', 'season': 'Kharif', 'sowing_window_text': '3rd week of June', 'sowing_start_month': 6,
           'sowing_end_month': 7, 'page': 5}
    _raw(tmp_path, BASE + 'a.pdf', '700', [row])
    _raw(tmp_path, BASE + 'b.pdf', '230', [dict(row, crop='Greengram', season='Kharif', sowing_window_text='March',
                                                 sowing_start_month=3, sowing_end_month=4)])
    cal, rep = K.build(str(tmp_path), MASTER)
    assert rep['lgd_districts_own_plan'] == 2 and rep['lgd_districts_nearest_plan'] == 6 and rep['season_relabelled'] == 1
    pb = cal[cal.district_lgd == '701'].iloc[0]
    assert pb.crop == 'Rice' and pb.calendar_from_lgd == '700' and pb.evidence.startswith('Inferred – nearest district plan')
    assert (tmp_path / 'district_calendar.csv').exists()


def test_extract_resumes_and_stops_at_daily_quota(tmp_path):
    key = 'SECRET-9'
    pdf = make_pdf(['profile', 'Sowing window for 5 major field crops Rice 3rd week of June'])
    out = {'state': 'Bihar', 'district': 'Vaishali', 'crops': [
        {'crop': 'Rice', 'season': 'Kharif', 'sowing_window_text': '3rd week of June', 'sowing_start_month': 6,
         'sowing_end_month': 7}]}
    calls = {'n': 0}

    def get(url, **k):
        return R(content=pdf)

    def post(url, **k):
        calls['n'] += 1
        if calls['n'] > 2:
            return R(status=429, content=f'RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel key={key}'.encode())
        return R(j={'candidates': [{'content': {'parts': [{'text': json.dumps(out)}]}}], 'usageMetadata': {'totalTokenCount': 5}})

    plans = pd.DataFrame({'url': [BASE + f'CP/Bihar/p{i}.pdf' for i in range(4)], 'state': 'Bihar', 'district': 'Vaishali',
                          'district_lgd': '230', 'plan_date': None})
    import cropintel.probe as P
    P.time.sleep = lambda s: None
    rep = K.extract(get, post, key, 'gemini-x', plans, str(tmp_path), limit=10, pause=0, log=lambda *a: None)
    assert rep['done_now'] == 2 and 'quota' in rep['stopped']
    assert len(os.listdir(tmp_path / K.RAW_DIR)) == 2
    assert key not in ''.join((tmp_path / K.RAW_DIR / f).read_text() for f in os.listdir(tmp_path / K.RAW_DIR))
    calls['n'] = 0
    rep2 = K.extract(get, post, key, 'gemini-x', plans, str(tmp_path), limit=10, pause=0, log=lambda *a: None)
    assert rep2['already_done'] == 2 and rep2['done_now'] == 2


def test_calendars_step_registered():
    assert 'calendars' in main.STEPS
