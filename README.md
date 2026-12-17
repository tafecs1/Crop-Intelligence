# CropIntel v5 – all-India tehsil crop intelligence

Writes 8 tabs to the Google Sheet for every LGD tehsil / district in India. **Intelligence first** (official statistics, ICAR-CRIDA
plans, published crop stage tables, weather); **satellite optional** – it checks and refines, it is never required.
Old v4 code: branch `Crop-Intel`. Secrets: `EE_KEY_JSON`, `EE_PROJECT`, `CROP_SHEET_ID`, `GEMINI_API_KEY`.

## Automatic runs (nothing to click)
| When | Step | What it does |
|---|---|---|
| Every day 03:17 IST | `auto` | reads more contingency plans (Gemini, until all 646 are read) → Ideal_Crop_Window → weather (Open-Meteo, 1/7 of India a day) → saves satellite months the weekly run finished → **NASA MODIS/VIIRS readings (no quota, time-boxed)** → Crop_Intelligence_Current → the six index tabs. All 8 tabs rewritten. |
| Every Sunday 02:13 IST | `satellite` | starts the next satellite months that fit 80 % of the free Earth Engine quota: missing months at the low-cost 100 m baseline first, then 30 m upgrades. Never waits; the next daily run puts the results in the Sheet. |

## Where every tab comes from
| Tab | Main source (intelligence) | Satellite (optional upgrade) |
|---|---|---|
| Ideal_Crop_Window | district's own ICAR-CRIDA plan → nearest plan (≤150 km, same state) → state median (≥3 plans) → India median → reference calendar; durations + stage tables from published sources | observed sowing dates (when available) |
| Crop_Intelligence_Current | DES district crop list and area × tehsil share; calendar sowing date + stage table; Open-Meteo weather → weather signal, crop-stage risk, insight | newest reading (NASA composite or Sentinel-2 month): greenness vs the expected range for the stage, NDVI/EVI/NDWI/NDMI, 45-day trend, vs last year; NDRE only from Sentinel-2 |
| NDVI…BSI _MoM | crop columns (dominant crop, season, stage) | measured monthly values; one source per row for the whole series – NASA MODIS 250 m (NDVI, EVI, SAVI) / VIIRS 500 m (NDWI, BSI) or Sentinel-2 (30 m > 100 m > 10 m), whichever has more months (Sentinel-2 wins a tie). NDRE: Sentinel-2 only |

## One-time / manual steps (Actions → CropIntel v5 → Run workflow)
| Step | When | Output |
|---|---|---|
| `check` | after changing secrets | Earth Engine + Sheet access confirmed |
| `stats` | when DES publishes a new year | `data/govstats/` official crop statistics + crop mix |
| `master`, `points`, `points-status` | done (Dec 2026) | tehsil master, cropland sample points |
| `nasa` | optional | NASA history fill only, up to 4 h, no Sheet write (speeds up the first fill) |
| `cropland` | once, from 1 Jan 2027 | `data/cropland_area.csv` – WorldCover cropland per tehsil (better tehsil area split) |
| `ideal` | any time | rewrites Ideal_Crop_Window only |
| `calendars` | optional | reads plans without writing the Sheet |
| `extract`, `backfill`, `extract-status`, `cancel`, `tabs` | rarely | manual satellite control (the weekly `satellite` step replaces them) |

## One-off: `probe` (v5.7.1)
Checks whether GitHub can reach the no-quota satellite data services: NASA ORNL MODIS/VIIRS web service, ISRO VEDAS and IndiaAI AIKosh.
It measures speed and limits and estimates how many days the 24-month NASA history will take.
It does not touch the Sheet, Earth Engine or Gemini, takes about 5 minutes, and saves `data/probe/report.json`.
Actions → CropIntel v5 → Run workflow → step `probe`.

## NASA satellite readings (v5.8.0, no Earth Engine quota)
- Source: NASA ORNL DAAC MODIS/VIIRS web service. MOD13Q1 (Terra MODIS 250 m, 16-day) gives NDVI, EVI, SAVI; VNP13A1 (VIIRS 500 m) gives NDWI, NDMI, BSI.
  Indices are computed from each product's own surface reflectance, keeping only pixels its own quality flag marks good.
- Where: a 4 × 4 km window at each tehsil's reference point, using only **crop-like pixels** (pixels whose own 24-month greenness rises and falls like a crop).
  The pixel list is fixed once per tehsil.
- History (24 months) fills round-robin within each daily run's time budget, about a week for all of India. Progress is logged and stored in `data/nasa/service.json`.
- Once history is in, upkeep only fetches new 16-day composites (minutes a day).
- If Terra MODIS stops delivering (newest image older than 48 days), the step switches to Aqua MODIS, then VIIRS, automatically.
- Optional settings (environment variables): `NASA_MINUTES` (daily budget, default 180), `NASA_WORKERS` (parallel calls, default 4).
- Index tabs: the column `Scale (m)` is now **`Source / Resolution`**.
