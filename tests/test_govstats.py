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
