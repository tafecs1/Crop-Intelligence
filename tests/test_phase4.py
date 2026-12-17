import pandas as pd
from cropintel import tabs as T, sheet, extract as X

MASTER = pd.DataFrame({'state': ['S'] * 3, 'state_lgd': ['09'] * 3, 'district': ['D'] * 3, 'district_lgd': ['101'] * 3,
                       'tehsil': ['A', 'B', 'C'], 'tehsil_lgd': ['00123', '2', '3']})


def frame(ym, vals, cov=None):
    rows = []
    for code, v in vals.items():
        r = {'tehsil_lgd': code, 'month': ym, 'n_points': 300, 'n_clear': 250, 'clear_share': 0.83,
             'coverage': (cov or {}).get(code, 'ok'), 'scale_m': 30}
        r.update({f'{i}_{s}': v for i in X.INDICES for s in X.STATS})
        rows.append(r)
    return pd.DataFrame(rows)


def test_build_values_mom_yoy_and_blanks():
    months = X.month_list('2026-11', 24)
    frames = {'2025-11': frame('2025-11', {'00123': 0.40}),
              '2026-10': frame('2026-10', {'00123': 0.50, '2': 0.30}),
              '2026-11': frame('2026-11', {'00123': 0.60, '2': None}, cov={'2': 'low (cloud)'})}
    df = T.build('NDVI', months, frames, MASTER, 'RUN-X', 30).set_index('Tehsil LGD Code')
    assert len(df.columns) == 6 + 3 + 9 + 24 + 23 + 7 - 1  # ids + crop columns + summary + values + MoM + tail, minus index
    a = df.loc['00123']
    assert a['Latest Value'] == 0.6 and a['Latest MoM %'] == 20.0 and a['YoY % (latest month vs same month last year)'] == 50.0
    assert a['Valid Months (out of 24)'] == 3 and a['Nov-2026 MoM %'] == 20.0 and pd.isna(a['Sep-2026 Value'])
    b = df.loc['2']                                     # latest month cloudy → blank, latest value falls back to Oct
    assert pd.isna(b['Nov-2026 Value']) and b['Latest Month'] == 'Oct-2026' and 'low (cloud)' in b['QC Flags']
    c = df.loc['3']                                     # never measured
    assert c['Latest Month'] == 'No measured month' and c['Valid Months (out of 24)'] == 0
    assert df.loc['00123', 'State LGD Code'] == '09'    # codes stay text


def test_bsi_trend_inverted():
    rising = [None] * 18 + [0.1, 0.1, 0.1, 0.2, 0.2, 0.2]
    assert T.trend(rising, invert=False) == 'Improving' and T.trend(rising, invert=True) == 'Declining'
    assert T.trend([None] * 23 + [0.3], False).startswith('Insufficient')


class FakeWS:
    def __init__(self):
        self.calls = []

    def clear(self): pass
    def resize(self, rows, cols): self.size = (rows, cols)
    def freeze(self, rows, cols): pass
    def update(self, values, range_name, value_input_option): self.calls.append((range_name, len(values), value_input_option))


class FakeSheet:
    def __init__(self):
        self.ws = FakeWS()

    def worksheet(self, name):
        return self.ws


def test_write_tab_chunks_raw():
    df = pd.DataFrame({'Tehsil LGD Code': [str(i) for i in range(4500)], 'v': [float('nan')] * 4500})
    sh = FakeSheet()
    n = sheet.write_tab(sh, 'NDVI_MoM', df, chunk=2000)
    assert n == 4501 * 2 and [c[0] for c in sh.ws.calls] == ['A1', 'A2001', 'A4001'] and sh.ws.calls[0][2] == 'RAW'
    assert sheet.cell(float('nan')) is None and sheet.cell(None) is None
