"""Google Sheet writer – one tab at a time, values written RAW so LGD codes stay text."""
import math


def cell(v):
    """None → JSON null: the API skips the cell, so after clear() it stays truly blank (not an empty text that Looker Studio
    would read as text in a number column)."""
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if hasattr(v, 'item'):                       # numpy scalar → plain Python
        v = v.item()
    return v


def write_tab(sh, name, df, chunk=2000, freeze_cols=6):
    """Replace the whole content of tab `name` (created if missing) with df. Returns cells written."""
    rows, cols = len(df) + 1, len(df.columns)
    try:
        ws = sh.worksheet(name)
        ws.clear()
        ws.resize(rows=rows, cols=cols)
    except Exception as e:
        if type(e).__name__ != 'WorksheetNotFound':
            raise
        ws = sh.add_worksheet(title=name, rows=rows, cols=cols)
    values = [list(df.columns)] + [[cell(v) for v in r] for r in df.itertuples(index=False, name=None)]
    for i in range(0, len(values), chunk):
        ws.update(values=values[i:i + chunk], range_name=f'A{i + 1}', value_input_option='RAW')
    ws.freeze(rows=1, cols=freeze_cols)
    return rows * cols
