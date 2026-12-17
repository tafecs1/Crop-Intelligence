"""Weather for every tehsil – Open-Meteo (free, no key; ERA5 reanalysis + national weather models, ~9-25 km).

Tehsil centres are grouped on a 0.25° grid (3,483 cells for all India). Each daily run refreshes one seventh of the cells
(round-robin), so every cell is refreshed once a week with ~10 small requests a day – far inside the free limit. Per cell:
the last 30 days (rain, rainy days, longest dry spell, mean max / min temperature, hot and cold days) and the next 7 days' rain
forecast. Cached in data/weather/cells.csv with the date of each reading.
"""
import datetime as dt, os, time
import numpy as np
import pandas as pd
from . import config

URL = 'https://api.open-meteo.com/v1/forecast'
GRID = 0.25
BATCH = 50                       # locations per request
FIRST_RUN_CAP = 1800             # new cells per day (keeps the first fill well inside Open-Meteo's free daily limit)
SOURCE = 'Open-Meteo (ERA5 reanalysis + weather models), 0.25° grid at the tehsil centre'


def cells_of(master):
    """Tehsil → grid cell id 'lat_lon' (0.25°)."""
    lat = (pd.to_numeric(master.lat) / GRID).round() * GRID
    lon = (pd.to_numeric(master.lon) / GRID).round() * GRID
    return (lat.round(2).astype(str) + '_' + lon.round(2).astype(str)).tolist()


def path():
    return os.path.join(config.DATA_DIR, 'weather', 'cells.csv')


def summarise(daily, today):
    """Open-Meteo 'daily' block for one location → dict of 30-day observations and the 7-day forecast."""
    d = pd.DataFrame({'date': pd.to_datetime(daily['time']).date, 'rain': daily.get('precipitation_sum'),
                      'tmax': daily.get('temperature_2m_max'), 'tmin': daily.get('temperature_2m_min')})
    for c in ('rain', 'tmax', 'tmin'):
        d[c] = pd.to_numeric(d[c], errors='coerce')
    past = d[(d.date < today) & (d.date >= today - dt.timedelta(days=30))]
    fut = d[d.date >= today]
    dry, run = 0, 0
    for r in past.rain.fillna(0):
        run = run + 1 if r < 2.5 else 0                # IMD rainy day = ≥ 2.5 mm
        dry = max(dry, run)
    return {'rain_30d_mm': round(float(past.rain.sum()), 1), 'rainy_days_30d': int((past.rain >= 2.5).sum()),
            'longest_dry_spell_d': dry, 'tmax_mean_c': round(float(past.tmax.mean()), 1),
            'tmin_mean_c': round(float(past.tmin.mean()), 1), 'hot_days_35c': int((past.tmax >= 35).sum()),
            'cold_days_5c': int((past.tmin <= 5).sum()), 'rain_next_7d_mm': round(float(fut.rain.sum()), 1),
            'period': f'{past.date.min():%d-%b-%Y} to {past.date.max():%d-%b-%Y}' if len(past) else '',
            'fetched': today.isoformat()}


def refresh(get, master, today, share=7, log=print, pause=1.0):
    """Refresh the cells due today (1/share of all, oldest first) and return the full cache. Network trouble keeps the old cache."""
    ids = sorted(set(cells_of(master)))
    old = pd.read_csv(path(), dtype={'cell': str}) if os.path.exists(path()) else pd.DataFrame(columns=['cell', 'fetched'])
    age = dict(zip(old.cell, old.fetched))
    never = [c for c in ids if c not in age]
    due = never[:FIRST_RUN_CAP]                     # new cells first (first two days fill the whole grid) …
    if len(due) < -(-len(ids) // share):            # … then the oldest readings, one seventh of the grid a day
        due += sorted((c for c in ids if c in age), key=lambda c: age[c])[:-(-len(ids) // share) - len(due)]
    rows, failed = {}, 0
    for i in range(0, len(due), BATCH):
        part = due[i:i + BATCH]
        params = {'latitude': ','.join(c.split('_')[0] for c in part), 'longitude': ','.join(c.split('_')[1] for c in part),
                  'daily': 'precipitation_sum,temperature_2m_max,temperature_2m_min', 'past_days': 31, 'forecast_days': 7,
                  'timezone': 'Asia/Kolkata'}
        for attempt in range(3):
            try:
                r = get(URL, params=params, timeout=60)
                if r.status_code == 429:
                    time.sleep(60 if pause else 0)
                    continue
                r.raise_for_status()
                js = r.json()
                js = js if isinstance(js, list) else [js]
                for c, one in zip(part, js):
                    rows[c] = {'cell': c, **summarise(one['daily'], today)}
                break
            except Exception as e:
                if attempt == 2:
                    failed += len(part)
                    log(f'   weather batch failed ({type(e).__name__}) – kept the previous reading for {len(part)} cells')
        time.sleep(pause)
    new = pd.DataFrame(rows.values())
    out = pd.concat([old[~old.cell.isin(new.cell)] if len(new) else old, new], ignore_index=True) if len(old) else new
    if len(out):
        os.makedirs(os.path.dirname(path()), exist_ok=True)
        out.to_csv(path(), index=False)
    log(f'🌦️ weather: {len(rows)} cells refreshed today, {failed} failed, {len(out)}/{len(ids)} cells cached')
    return out


def for_tehsils(master, cache):
    """Tehsil LGD code → weather dict (empty dict if the cell was never fetched)."""
    look = cache.set_index('cell').to_dict('index') if len(cache) else {}
    return {str(t): look.get(c, {}) for t, c in zip(master.tehsil_lgd, cells_of(master))}


def signal(w, bucket):
    """Plain-language weather signal + weather-based crop risk for the crop's current stage."""
    if not w or w.get('rain_30d_mm') is None or (isinstance(w.get('rain_30d_mm'), float) and np.isnan(w['rain_30d_mm'])):
        return 'Weather reading pending (refreshed within 7 days)', 'Not assessed yet (weather reading pending)'
    rain, dry, hot, cold = w['rain_30d_mm'], int(w['longest_dry_spell_d']), int(w['hot_days_35c']), int(w['cold_days_5c'])
    nxt = w['rain_next_7d_mm']
    txt = (f"{rain:.0f} mm rain in 30 days ({int(w['rainy_days_30d'])} rainy days), longest dry spell {dry} d, "
           f"max {w['tmax_mean_c']:.0f} °C / min {w['tmin_mean_c']:.0f} °C; next 7 days {nxt:.0f} mm forecast")
    growing = bucket in ('Germination', 'Vegetative', 'Flowering', 'Grain Fill/Maturity')
    risks = []
    if growing and dry >= 21 and nxt < 10:
        risks.append('moisture stress risk (dry spell ≥ 21 days, little rain forecast – irrigate if possible)')
    if bucket in ('Flowering', 'Grain Fill/Maturity') and hot >= 5:
        risks.append(f'heat stress risk at {bucket.lower()} ({hot} days ≥ 35 °C)')
    if growing and cold >= 5:
        risks.append(f'cold stress risk ({cold} nights ≤ 5 °C)')
    if bucket in ('Harvest', 'Grain Fill/Maturity') and nxt >= 50:
        risks.append(f'heavy rain forecast at harvest ({nxt:.0f} mm in 7 days)')
    if bucket in ('Sowing', 'Land Prep') and rain < 10 and nxt < 10:
        risks.append('dry soil for sowing (little rain in 30 days and none forecast)')
    status = ('At risk – ' + '; '.join(risks)) if risks else ('Normal (no weather stress for this stage)' if growing or
                                                             bucket in ('Sowing', 'Land Prep', 'Harvest') else 'Not in field (off-season)')
    return txt, status
