import pandas as pd
from cropintel import crops as C, cropland as CL, extract as X

MASTER = pd.DataFrame({
    'state': ['SIKKIM', 'DELHI', 'HARYANA', 'HARYANA', 'CHHATTISGARH', 'ANDHRA PRADESH'],
    'state_lgd': ['11', '07', '06', '06', '22', '28'],
    'district': ['Gangtok', 'East', 'Gurugram', 'Karnal', 'Raipur', 'Konaseema'],
    'district_lgd': ['101', '102', '103', '104', '105', '106'],
    'tehsil': list('abcdef'), 'tehsil_lgd': ['1', '2', '3', '4', '5', '6'], 'area_ha': ['1000'] * 6})


def test_match_districts():
    names = pd.DataFrame({'state': ['Sikkim', 'Delhi', 'Haryana', 'Haryana', 'Haryana', 'Andhra Pradesh', 'Goa'],
                          'district': ['East District', 'East', 'Gurgaon', 'Karnaal', 'Nowhere', 'Dr. B.R. Ambedkar Konaseema', 'X']})
    m = C.match_districts(names, MASTER).set_index('district')
    assert m.loc['East District', 'district_lgd'] == '101' and m.loc['East District', 'match'] == 'alias'   # Sikkim only
    assert m.loc['East', 'district_lgd'] == '102' and m.loc['East', 'match'] == 'exact'                     # Delhi untouched
    assert m.loc['Gurgaon', 'district_lgd'] == '103'
    assert m.loc['Karnaal', 'district_lgd'] == '104' and m.loc['Karnaal', 'match'].startswith('fuzzy')
    assert pd.isna(m.loc['Nowhere', 'district_lgd']) and m.loc['X', 'match'].startswith('unmatched')
    assert m.loc['Dr. B.R. Ambedkar Konaseema', 'district_lgd'] == '106'


def state_file():
    rows = []
    for st in ['Haryana', 'Chhattisgarh', 'All India']:
        for crop, season, a in [('Rice', 'Kharif', 10), ('Cotton', 'Kharif', 5), ('Sugarcane', 'Kharif', 5), ('Wheat', 'Rabi', 20),
                                ('Total Food Grains', 'Kharif', 99), ('Rice', 'Total', 10)]:
            r = {'Crop': crop, 'State': st, 'Season': season}
            for y in ['2023-24', '2024-25']:
                r[f'Area-{y}'] = a if y == '2024-25' or crop != 'Cotton' else 7
                r[f'Production-{y}'] = 1
            rows.append(r)
    return pd.DataFrame(rows).to_csv(index=False)


def test_parse_state_file():
    s = C.parse_state_file(state_file())
    assert set(s.state) == {'Haryana', 'Chhattisgarh'} and 'Total Food Grains' not in set(s.crop) and 'Total' not in set(s.season)
    assert s[(s.state == 'Haryana') & (s.crop == 'Rice')].area_ha.item() == 1_000_000 and set(s.year) == {'2024-25'}


def test_build_mix_shares_and_evidence():
    des = pd.DataFrame({'state': ['Haryana', 'Haryana'], 'district': ['Karnal', 'Karnal'], 'crop': ['Rice', 'Wheat'],
                        'season': ['Kharif', 'Rabi'], 'season_group': ['Kharif', 'Rabi'], 'area_ha': [100.0, 200.0], 'year': ['2023-24'] * 2})
    mix, rep = C.build_mix(MASTER, des, C.parse_state_file(state_file()))
    k = mix[(mix.district_lgd == '104') & (mix.season_group == 'Kharif')].set_index('crop')
    assert k.loc['Rice', 'evidence'] == 'Official (district)' and k.loc['Rice', 'area_ha'] == 100
    assert k.loc['Cotton', 'evidence'].startswith('Inferred') and k.loc['Cotton', 'area_ha'] == 50     # 100 × 5/10
    assert abs(k.share.sum() - 1) < 1e-3 and k.loc['Rice', 'share'] == 0.6667                            # sugarcane → Whole Year
    w = mix[(mix.district_lgd == '104') & (mix.season_group == 'Whole Year')].set_index('crop')
    assert w.loc['Sugarcane', 'area_ha'] == 50 and w.loc['Sugarcane', 'share'] == 1                      # 5 × 300/30
    assert 'Wheat' not in set(mix[(mix.district_lgd == '104') & mix.evidence.str.startswith('Inferred')].crop)  # covered crop
    r = mix[mix.district_lgd == '105'].set_index(['season_group', 'crop'])                                # Chhattisgarh: state only
    assert r.loc[('Kharif', 'Rice'), 'evidence'] == 'Official (state level)' and pd.isna(r.loc[('Kharif', 'Rice'), 'area_ha'])
    assert r.loc[('Kharif', 'Rice'), 'share'] == 0.6667 and r.loc[('Rabi', 'Wheat'), 'share'] == 1
    assert rep['des_matched'] == 1 and rep['districts_state_level_only'] >= 1
    g = mix.groupby(['district_lgd', 'season_group']).share.sum()
    assert ((g - 1).abs() < 1e-3).all()


def test_parse_idp_recent_complete_years():
    rows = []
    for y in [2017, 2018, 2019, 2020]:
        for d in (['101', '104'] if y < 2020 else ['104']):                # 2020 incomplete → excluded
            rows.append({'year': y, 'state_name': 'Haryana', 'district_name': 'Karnal', 'district_code': d, 'season': 'Kharif ',
                         'crop_name': 'Sugarcane', 'area': 30, 'area_unit': 'Hectare'})
    g = C.parse_idp(pd.DataFrame(rows))
    assert set(g.district_code) == {'101', '104'} and g.area_ha.max() == 30 and g.year.iloc[0] == '2017-2019 avg'


def test_fetch_idp_falls_back_with_note():
    def boom(*a, **k):
        raise OSError('blocked')
    df, note = C.fetch_idp(boom)
    assert df is None and 'not reachable' in note


def test_cropland_tidy():
    df = CL.tidy([{'tehsil_lgd': '1', 'cropland_ha': 400.04}, {'tehsil_lgd': '2', 'cropland_ha': 2000}], MASTER)
    d = df.set_index('tehsil_lgd')
    assert d.loc['1', 'cropland_share'] == 0.4 and d.loc['2', 'cropland_share'] == 1 and d.loc['3', 'cropland_ha'] == 0


def test_green_share_kept_and_hidden_when_cloudy():
    npts = pd.DataFrame({'tehsil_lgd': ['1', '2'], 'n_points': [300, 300]})
    row = {f'{i}_{s}': 0.5 for i in X.INDICES for s in X.STATS}
    df = X.tidy([dict(row, tehsil_lgd='1', n_clear=200, green_share=0.62), dict(row, tehsil_lgd='2', n_clear=10, green_share=0.9)],
                npts, '2026-12').set_index('tehsil_lgd')
    assert df.loc['1', 'green_share'] == 0.62 and pd.isna(df.loc['2', 'green_share'])


def test_idp_code_used_only_when_name_agrees():
    des = pd.DataFrame({'state': ['Haryana'], 'district': ['Karnal'], 'crop': ['Rice'], 'season': ['Kharif'],
                        'season_group': ['Kharif'], 'area_ha': [100.0], 'year': ['2023-24']})
    idp = pd.DataFrame({'state': ['Haryana', 'Haryana'], 'district': ['Karnal', 'Gurgaon'], 'district_code': ['104', '104'],
                        'crop': ['Sugarcane', 'Cotton'], 'season': ['Kharif'] * 2, 'season_group': ['Kharif'] * 2,
                        'area_ha': [10.0, 99.0], 'year': ['2017-2019 avg'] * 2})
    mix, _ = C.build_mix(MASTER, des, C.parse_state_file(state_file()), idp)
    sc = mix[(mix.crop == 'Sugarcane') & (mix.evidence.str.contains('older'))]
    ct = mix[(mix.crop == 'Cotton') & (mix.evidence.str.contains('older'))]
    assert sc.district_lgd.tolist() == ['104']                 # code 104 + name Karnal agree
    assert ct.district_lgd.tolist() == ['103']                 # code 104 but name Gurgaon → matched by name to Gurugram


def test_covered_crop_missing_in_a_district_is_not_inferred_and_totals_hold():
    m = pd.DataFrame({'state': ['HARYANA'] * 2, 'state_lgd': ['6'] * 2, 'district': ['Karnal', 'Hisar'], 'district_lgd': ['104', '106'],
                      'tehsil': ['A', 'B'], 'tehsil_lgd': ['1', '2']})
    des = pd.DataFrame({'state': ['Haryana'] * 3, 'district': ['Karnal', 'Karnal', 'Hisar'], 'crop': ['Rice', 'Maize', 'Rice'],
                        'season': ['Kharif'] * 3, 'season_group': ['Kharif'] * 3, 'area_ha': [6e5, 1e5, 3e5], 'year': ['2023-24'] * 3})
    sf = pd.DataFrame({'state': ['Haryana'] * 3, 'crop': ['Rice', 'Maize', 'Cotton'], 'season': ['Kharif'] * 3,
                       'season_group': ['Kharif'] * 3, 'area_ha': [9e5, 1e5, 5e5], 'year': ['2023-24'] * 3})
    mix, _ = C.build_mix(m, des, sf)
    assert not ((mix.district_lgd == '106') & (mix.crop == 'Maize')).any()                 # Hisar reports no maize → none invented
    chk = C.national_check(mix, sf, m)
    assert (chk.check == 'ok').all() and chk.loc['Cotton', 'ratio'] == 1.0
