# CropIntel v5 – all-India tehsil crop intelligence

Rebuild (Dec 2026) following the Phase 0 spec (project doc `CropIntel_v5_Phase0_Spec.md`). Old v4 code: branch `Crop-Intel`.
All runs are **all India** (no state filter). No manual data files are needed.

| Phase | Step (Actions → CropIntel v5 → Run workflow) | Output |
|---|---|---|
| 1 Connection check | `check` | Earth Engine + Sheet access confirmed |
| 1 Official crop statistics | `stats` | `data/govstats/des_district_apy_<year>.csv` (DES district APY, checked) |
| 2a Tehsil master | `master` | `data/tehsil_master.csv` (LGD, all India) |
| 2b Cropland sample points | `points`, later `points-status` | Earth Engine assets `cropintel/points_p1_b###` (300 points / tehsil) |
| 3–9 | see spec | next |

Crop area split: official DES district statistics (automatic); CROPGRIDS 2020 only as a fallback.
Secrets: `EE_KEY_JSON`, `EE_PROJECT`, `CROP_SHEET_ID`.
