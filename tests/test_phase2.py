"""Phase 2 tests – synthetic LGD polygons (no network)."""
import geopandas as gpd, pandas as pd
from shapely.geometry import box
from cropintel import tehsils, points, config


def fake_lgd():
    return gpd.GeoDataFrame({
        'stname': ['Tamil  Nadu', 'Tamil Nadu', 'Kerala', 'Kerala', 'Kerala'],
        'dtname': ['Thanjavur', 'Thanjavur', 'Thrissur', 'Thrissur', 'Thrissur'],
        'sdtname': ['Orathanadu', 'Papanasam', 'Chalakudy', 'Chalakudy', 'Nowhere'],
        'state_lgd': [33.0, 33.0, 32.0, 32.0, 32.0], 'dist_lgd': [600.0, 600.0, 580.0, 580.0, 580.0],
        'subdt_lgd': [5701.0, 5702.0, 5501.0, 5501.0, None],
        'geometry': [box(79, 10, 79.2, 10.2), box(79.2, 10, 79.4, 10.2), box(76.2, 10.2, 76.3, 10.3),
                     box(76.3, 10.2, 76.4, 10.3), box(76, 10, 76.1, 10.1)]}, crs=4326)


def test_master_codes_text_dissolve_and_drop():
    m, geo, rep = tehsils.build_master(fake_lgd())
    assert rep['dropped_no_code_or_geometry'] == 1 and rep['duplicate_code_rows'] == 1
    assert list(m.tehsil_lgd) == ['5501', '5701', '5702']          # sorted by state, district, tehsil
    assert m.loc[m.tehsil_lgd == '5501', 'area_ha'].iloc[0] > m.loc[m.tehsil_lgd == '5701', 'area_ha'].iloc[0] / 4
    assert (m.state == 'Tamil Nadu').sum() == 2                    # whitespace cleaned
    assert m.state_lgd.iloc[0] == '32' and m.district_lgd.iloc[0] == '580'


def test_master_gate():
    m, _, _ = tehsils.build_master(fake_lgd())
    assert any('only 3 tehsils' in p for p in tehsils.check_master(m))


def test_point_batches_cover_every_tehsil_once():
    codes = [str(i) for i in range(1, 451)]
    b = points.batches(codes, 200)
    assert [len(x) for x in b] == [200, 200, 50] and sum(b, []) == codes
    assert points.asset_id(7).endswith(f'/points_{config.POINTS_VERSION}_b007')
