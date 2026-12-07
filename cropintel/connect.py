"""Connections: Earth Engine and Google Sheets, both with the service-account key in EE_KEY_JSON."""
import json, os, re

SCOPES = ['https://www.googleapis.com/auth/spreadsheets', 'https://www.googleapis.com/auth/drive']


def service_account_info():
    raw = os.environ.get('EE_KEY_JSON', '')
    if not raw.strip():
        raise SystemExit('⛔ Secret EE_KEY_JSON is empty – add the service-account JSON key in GitHub → Settings → Secrets → Actions.')
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise SystemExit(f'⛔ EE_KEY_JSON is not valid JSON ({e.msg}) – paste the whole key file, from {{ to }}.')


def sheet_id(raw):
    m = re.search(r'/d/([A-Za-z0-9_-]+)', raw or '')
    return m.group(1) if m else (raw or '').strip()


def earth_engine(project):
    import ee
    info = service_account_info()
    ee.Initialize(ee.ServiceAccountCredentials(info['client_email'], key_data=json.dumps(info)),
                  project=project or info.get('project_id'))
    ee.Number(1).getInfo()                       # tiny round-trip: proves the key, project and API work (≈ zero quota)
    return info['client_email']


def sheets(sid):
    import gspread
    from google.oauth2.service_account import Credentials
    info = service_account_info()
    gc = gspread.authorize(Credentials.from_service_account_info(info, scopes=SCOPES))
    try:
        sh = gc.open_by_key(sid)
        sh.batch_update({'requests': [{'updateSpreadsheetProperties': {'properties': {'title': sh.title}, 'fields': 'title'}}]})
    except Exception as e:                       # real write test: re-saves the title (no visible change)
        raise SystemExit(f"⛔ {info['client_email']} cannot edit the Sheet ({str(e)[:160]}). Share the Sheet with it as Editor.")
    return gc, sh
