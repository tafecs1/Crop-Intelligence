"""Phase 1 tests – no network, no secrets."""
import json, os, pytest
from cropintel import config, connect


def test_eight_tabs_fixed():
    assert config.TABS == ['Crop_Intelligence_Current', 'NDVI_MoM', 'EVI_MoM', 'NDWI_MoM', 'NDRE_MoM', 'SAVI_MoM', 'BSI_MoM',
                           'Ideal_Crop_Window']


def test_sheet_id_from_link_or_id():
    sid = '1JrhyNcfxv0sPtfJwKAfbi7Ljxd7Z5IMS4FhloZ6RFg0'
    assert connect.sheet_id(f'https://docs.google.com/spreadsheets/d/{sid}/edit?gid=1#gid=1') == sid
    assert connect.sheet_id(f'  {sid} ') == sid


def test_missing_or_bad_key_gives_clear_message(monkeypatch):
    monkeypatch.setenv('EE_KEY_JSON', '')
    with pytest.raises(SystemExit, match='empty'):
        connect.service_account_info()
    monkeypatch.setenv('EE_KEY_JSON', '{"client_email": "x"')
    with pytest.raises(SystemExit, match='not valid JSON'):
        connect.service_account_info()
    monkeypatch.setenv('EE_KEY_JSON', json.dumps({'client_email': 'a@b'}))
    assert connect.service_account_info()['client_email'] == 'a@b'


