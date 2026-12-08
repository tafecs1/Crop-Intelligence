import datetime as dt
import pandas as pd
from cropintel import extract as X, main


def test_months():
    assert X.latest_full_month(dt.date(2026, 12, 8)) == '2026-11'
    assert X.latest_full_month(dt.date(2027, 1, 1)) == '2026-12'
    ms = X.month_list('2026-11', 24)
    assert ms[0] == '2024-12' and ms[-1] == '2026-11' and len(set(ms)) == 24
    assert X.month_bounds('2024-02') == ('2024-02-01', '2024-03-01')
    assert X.task_name('2026-11', 3) == 'cropintel_idx_202611_s30_b003'
    assert X.csv_path('2026-11').endswith('indices/s30/2026-11.csv')


def test_tidy_flags_and_hides_low_coverage():
    npts = pd.DataFrame({'tehsil_lgd': ['1', '2', '3', '4'], 'n_points': [300, 300, 0, 100]})
    row = {f'{i}_{s}': 0.5 for i in X.INDICES for s in X.STATS}
    rows = [dict(row, tehsil_lgd='1', n_clear=280), dict(row, tehsil_lgd='2', n_clear=30)]
    df = X.tidy(rows, npts, '2026-11').set_index('tehsil_lgd')
    assert df.loc['1', 'coverage'] == 'ok' and df.loc['1', 'NDVI_median'] == 0.5
    assert df.loc['2', 'coverage'] == 'low (cloud)' and pd.isna(df.loc['2', 'NDVI_median'])   # 10 % clear → no value
    assert df.loc['3', 'coverage'] == 'no cropland points'
    assert df.loc['4', 'coverage'] == 'low (cloud)' and df.loc['4', 'n_clear'] == 0            # no rows at all
    assert len(df) == 4 and set(df.month) == {'2026-11'}


def test_gate():
    g = X.gate(10)
    assert g['pass'] and g['backfill_months_per_calendar_month'] == 12 and g['share_of_quota'] == '7%'
    assert not X.gate(130)['pass']


class FakeData:
    def __init__(self, ops):
        self.ops = ops

    def listOperations(self):
        return self.ops


class FakeEE:
    def __init__(self, ops):
        self.data = FakeData(ops)


def op(desc, state, eecu=0, created='2026-12-08T00:00:00Z', err=None):
    o = {'metadata': {'description': desc, 'state': state, 'batchEecuUsageSeconds': eecu, 'createTime': created}}
    if err:
        o['error'] = {'message': err}
    return o


def test_operations_states_and_eecu():
    ee = FakeEE([op('cropintel_idx_202611_s30_b000', 'SUCCEEDED', 3600),
                 op('cropintel_idx_202611_s30_b001', 'RUNNING'),
                 op('cropintel_idx_202611_s30_b001', 'FAILED', err='old'),           # older duplicate ignored
                 op('cropintel_points_b000', 'SUCCEEDED', 99999),                # not an index task
                 op('cropintel_idx_202610_s30_b000', 'SUCCEEDED', 1800, created='2026-11-30T00:00:00Z')])
    ops = X.operations(ee)
    counts, eecu_h, failed = X.month_state(ops, '2026-11', 3)
    assert counts == {'COMPLETED': 1, 'RUNNING': 1, 'NOT_STARTED': 1} and eecu_h == 1.0 and failed == []
    assert X.used_this_month(ops, dt.date(2026, 12, 8)) == 1.0


def test_steps_registered():
    assert {'extract', 'extract-status', 'backfill', 'cancel'} <= set(main.STEPS)


def test_cancel_only_our_queued_tasks():
    cancelled = []
    ee = FakeEE([dict(op('cropintel_idx_202611_s30_b005', 'PENDING'), name='o1'),
                 dict(op('cropintel_idx_202611_s30_b006', 'RUNNING'), name='o2'),
                 dict(op('cropintel_idx_202611_s30_b000', 'FAILED'), name='o3'),
                 dict(op('cropintel_points_b000', 'RUNNING'), name='o4')])
    ee.data.cancelOperation = cancelled.append
    assert X.cancel(ee) == 2 and cancelled == ['o1', 'o2']
