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
    assert K.check_season('Kharif', 3, 'Moong')[0] == 'Summer'        # summer pulse sown in March
    assert K.check_season('Kharif', 3, 'Jute') == ('Kharif', '')      # jute / NE crops sown in March are Kharif
    assert K.check_season('Kharif', 6) == ('Kharif', '')
    assert K.check_season('Rabi', 6, 'Maize')[0] == 'Kharif'          # clear contradiction
    assert K.check_season('Rabi', 8, 'Rapeseed & Mustard') == ('Rabi', '')
    assert K.crop_name('Rai & Mustard')[0] == 'Rapeseed & Mustard'
    assert K.crop_name('Paddy (Upland)') == ('Rice', True)
    assert K.crop_name('Dragon fruit') == ('Dragon Fruit', False)
    assert K.crop_names('Chickpea & Lentil') == ['Gram', 'Lentil']
    assert K.crop_names('5: Pulses (soybean/arahar, black gram') == ['Soybean', 'Tur', 'Urad']
    assert K.crop_names('Crop 5: Oilseed (Mustard)') == ['Rapeseed & Mustard']
    assert K.crop_names('grren gram') == ['Moong'] and K.crop_names('Arahar') == ['Tur'] and K.crop_names('Ginger') == []


def test_nearest_plan_prefers_same_state():
    cent = K.centroids(MASTER)
    near = K.nearest_plans(['701'], ['700', '702', '230'], cent)
    assert near['701'][0] == '700' and 50 < near['701'][1] < 120


def _raw(tmp, url, lgd, rows, status='ok', district='x'):
    os.makedirs(tmp / K.RAW_DIR, exist_ok=True)
    (tmp / K.RAW_DIR / (K.slug(url) + '.json')).write_text(json.dumps(
        {'v': K.CACHE_VERSION, 'url': url, 'state': 'x', 'district': district, 'district_lgd': lgd, 'status': status,
         'plan_date': '2014-03-12', 'rows': rows}))


def test_parse_window_words_to_months_and_weeks():
    P = K.parse_window
    assert P('4th week of June - 2nd week of July') == (6, 4, 7, 2)
    assert P('Mid July- early Sept') == (7, 2, 9, 1)
    assert P('15th June to 10th July') == (6, 3, 7, 2)
    assert P('June-July') == (6, 1, 7, 4)
    assert P('Second fortnight of June') == (6, 3, 6, 4)
    assert P('Last week of Oct') == (10, 4, 10, 4)
    assert P('Kharif') is None
    assert P('1 -2nd week of July') == (7, 1, 7, 2) and P('2nd-3rd week of June') == (6, 2, 6, 3)
    assert P('3rdd week of October – 2ndweek of November') == (10, 3, 11, 2)
    assert P('October - 2nd week of November') == (10, 1, 11, 2)


def test_build_uses_own_plans_only_and_parses_text(tmp_path):
    row = {'crop': 'Paddy', 'season': 'Kharif', 'sowing_window_text': '3rd week of June - 2nd week of July', 'page': 5}
    _raw(tmp_path, BASE + 'a.pdf', '700', [row], district='Purba Bardhaman')
    _raw(tmp_path, BASE + 'b.pdf', '230', [dict(row, crop='Greengram', sowing_window_text='March - April')])
    cal, rep = K.build(str(tmp_path), MASTER)
    assert rep['lgd_districts_own_plan'] == 2 and rep['season_relabelled'] == 1
    r = cal[cal.district_lgd == '700'].iloc[0]
    assert (r.crop, r.sowing_start_month, r.sowing_start_week, r.sowing_end_month, r.sowing_end_week) == ('Rice', 6, 3, 7, 2)
    assert set(cal.district_lgd) == {'700', '230'}                       # no far-away filling here any more


def test_extract_batches_plans_and_stops_at_daily_quota(tmp_path):
    key = 'SECRET-9'
    pdf = make_pdf(['profile', 'Sowing window for 5 major field crops Rice 3rd week of June'])
    calls = {'n': 0}

    def get(url, **k):
        return R(content=pdf)

    def post(url, **k):
        calls['n'] += 1
        assert len(k['json']['contents'][0]['parts']) == 4                   # 3 PDFs + text in one request
        if calls['n'] > 1:
            return R(status=429, content=f'RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel key={key}'.encode())
        out = {'plans': [{'k': i, 'crops': [{'crop': 'Rice', 'season': 'Kharif', 'sowing_window_text': '3rd week of June - July'}]}
                         for i in (1, 2, 3)]}
        return R(j={'candidates': [{'content': {'parts': [{'text': json.dumps(out)}]}}], 'usageMetadata': {'totalTokenCount': 9}})

    plans = pd.DataFrame({'url': [BASE + f'CP/Bihar/p{i}.pdf' for i in range(6)], 'state': 'Bihar', 'district': 'Vaishali',
                          'district_lgd': '230', 'plan_date': None})
    import cropintel.probe as P
    P.time.sleep = lambda s: None
    rep = K.extract(get, post, key, 'gemini-x', plans, str(tmp_path), limit=10, pause=0, log=lambda *a: None, batch=3)
    assert rep['done_now'] == 3 and rep['requests'] == 1 and 'quota' in rep['stopped']
    files = os.listdir(tmp_path / K.RAW_DIR)
    assert len(files) == 3 and key not in ''.join((tmp_path / K.RAW_DIR / f).read_text() for f in files)
    rec = json.loads((tmp_path / K.RAW_DIR / files[0]).read_text())
    assert rec['rows'][0]['window'] == [6, 3, 7, 4]
    calls['n'] = 0
    rep2 = K.extract(get, post, key, 'gemini-x', plans, str(tmp_path), limit=10, pause=0, log=lambda *a: None, batch=3)
    assert rep2['already_done'] == 3 and rep2['done_now'] == 3


def test_v1_cache_is_read_again(tmp_path):
    os.makedirs(tmp_path / K.RAW_DIR)
    (tmp_path / K.RAW_DIR / 'old.json').write_text(json.dumps({'url': 'u', 'rows': []}))
    assert K._done(str(tmp_path / K.RAW_DIR)) == set()


def test_calendars_step_registered():
    assert {'calendars', 'ideal', 'auto'} <= set(main.STEPS)


def test_switches_to_lite_model_when_flash_quota_is_used_up(tmp_path):
    pdf = make_pdf(['profile', 'Sowing window for 5 major field crops Rice 3rd week of June to 2nd week of July'])
    used = []

    def post(url, **k):
        used.append(url.split('/models/')[1].split(':')[0])
        if 'lite' not in url:
            return R(status=429, content=b'RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier')
        out = {'plans': [{'k': 1, 'crops': [{'crop': 'Rice', 'season': 'Kharif',
                                              'sowing_window_text': '3rd week of June to 2nd week of July'}]}]}
        return R(j={'candidates': [{'content': {'parts': [{'text': json.dumps(out)}]}}], 'usageMetadata': {}})

    plans = pd.DataFrame({'url': [BASE + 'CP/Bihar/a.pdf'], 'state': 'Bihar', 'district': 'Vaishali', 'district_lgd': '230',
                          'plan_date': None})
    rep = K.extract(lambda u, **k: R(content=pdf), post, 'k', ['flash-9', 'flash-9-lite'], plans, str(tmp_path), pause=0,
                    log=lambda *a: None)
    assert used == ['flash-9', 'flash-9-lite'] and rep['by_model'] == {'flash-9-lite': 1}
    assert rep['rows_verified_in_pdf_text'] == 1                     # the copied words exist in the PDF text


def test_in_text_check():
    page = 'Sowing window Rice (Kharif) 4th week of June - 2nd week of July Wheat 2nd week of Nov'
    assert K.in_text('4th week of June - 2nd week of July', page)
    assert not K.in_text('1st week of August', page)
    assert K.crop_name('Pulses')[0] == 'Other Pulses'
