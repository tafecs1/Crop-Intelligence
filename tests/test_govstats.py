from cropintel import govstats

RAW = '''"State","District","Crop","Season","Area-2024-25","Production-2024-25","Yield-2024-25"
"Punjab","Amritsar","Rice","Kharif","1.82","6.27","3438.00"
"Punjab","Amritsar","Rice","Total","1.82","6.27","3438.00"
"Punjab","Amritsar","Wheat","Rabi","1.86","9.67","5188.00"
"Punjab","Amritsar","Maize","Kharif","0.00","0.01","4579.00"
"Punjab","Amritsar","Nutri/Coarse Cereals","Kharif","0.00","0.01","4579.00"
"Punjab","Amritsar","Total Foodgrains","Kharif","3.68","15.9","0"
"Punjab","Amritsar","Rice","Kharif","1.82","6.27","3438.00"
'''


def test_parse_units_aggregates_duplicates():
    df = govstats.parse(RAW, '2024-25')
    assert list(df.crop) == ['Rice', 'Wheat']                       # Total season, groups, zero area and duplicates removed
    assert df.loc[df.crop == 'Rice', 'area_ha'].item() == 182_000   # 1.82 lakh ha → ha
    assert set(df.season) == {'Kharif', 'Rabi'}


def test_changed_columns_fail_loudly():
    import pytest
    with pytest.raises(ValueError, match='columns changed'):
        govstats.parse('"State","District","Crop","Season","Area"\n"A","B","C","Kharif","1"\n', '2024-25')


def test_latest_by_state_prefers_newer_year_only_where_present():
    import pandas as pd
    old = pd.DataFrame({'state': ['Punjab', 'Bihar'], 'district': ['A', 'B'], 'crop': ['Rice', 'Rice'],
                        'season': ['Kharif'] * 2, 'area_ha': [1.0, 2.0], 'year': ['2023-24'] * 2})
    new = pd.DataFrame({'state': ['Punjab'], 'district': ['A'], 'crop': ['Rice'], 'season': ['Kharif'],
                        'area_ha': [5.0], 'year': ['2024-25']})
    out = govstats.latest_by_state({'2023-24': old, '2024-25': new})
    assert dict(zip(out.state, out.year)) == {'Punjab': '2024-25', 'Bihar': '2023-24'}
    assert out.loc[out.state == 'Punjab', 'area_ha'].item() == 5.0


def test_assam_rice_seasons_are_not_merged():
    raw = ('"State","District","Crop","Season","Area-2023-24","Production-2023-24","Yield-2023-24"\n'
           '"Assam","Nagaon","Rice","Autumn","0.10","0.2","2000"\n'
           '"Assam","Nagaon","Rice","Winter","0.90","2.0","2200"\n'
           '"Assam","Nagaon","Rice","Summer","0.30","0.9","3000"\n')
    df = govstats.parse(raw, '2023-24')
    assert len(df) == 3 and round(df.area_ha.sum()) == 130_000
    assert list(df.season_group) == ['Kharif', 'Kharif', 'Summer']


def test_millet_group_is_not_double_counted():
    raw = ('"State","District","Crop","Season","Area-2023-24","Production-2023-24","Yield-2023-24"\n'
           '"Karnataka","Tumakuru","Ragi","Kharif","1.00","1","1"\n'
           '"Karnataka","Tumakuru","Shree Anna /Nutri Cereals","Kharif","1.20","1","1"\n'
           '"Karnataka","Tumakuru","Nutri/Coarse Cereals","Kharif","1.50","1","1"\n')
    assert list(govstats.parse(raw, '2023-24').crop) == ['Ragi']
