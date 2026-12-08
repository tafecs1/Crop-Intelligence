"""All settings in one place. Secrets come only from environment variables (GitHub secrets); nothing secret is stored here."""
import os

EE_PROJECT    = os.environ.get('EE_PROJECT', '').strip()   # a stray space or newline in the secret breaks asset paths
SHEET_ID_RAW  = os.environ.get('CROP_SHEET_ID', '')
# v5 runs ALL INDIA only (no state filter) – decision of 7-Dec-2026.
RUN_DATE      = os.environ.get('RUN_DATE') or None          # 'YYYY-MM-DD'; None = today (IST)
WORK_DIR      = os.path.abspath(os.environ.get('CROP_WORK_DIR', 'work'))
DATA_DIR      = os.path.abspath(os.environ.get('CROP_DATA_DIR', 'data'))

# The 8 output tabs (names fixed by the Phase 0 spec)
TABS = ['Crop_Intelligence_Current', 'NDVI_MoM', 'EVI_MoM', 'NDWI_MoM', 'NDRE_MoM', 'SAVI_MoM', 'BSI_MoM', 'Ideal_Crop_Window']

# ---- Phase 2: tehsil master + cropland sample points
LGD_URL        = 'https://bharatlas.com/api/dl/admin/subdistricts/LGD_Subdistricts.parquet'   # LGD sub-districts (bharatlas.com)
MASTER_CSV     = os.path.join(DATA_DIR, 'tehsil_master.csv')
POINTS_PER_TEHSIL = 300          # target cropland sample points per tehsil (fewer where cropland is small)
POINT_BATCH    = 200             # tehsils per Earth Engine export task
SIMPLIFY_DEG   = 0.002           # boundary simplification (~200 m) for upload to Earth Engine only
ASSET_ROOT     = f"projects/{EE_PROJECT or 'cropintelligence-517011'}/assets/cropintel"
POINTS_VERSION = 'p1'            # change to regenerate all point sets

# ---- Phase 3: monthly index readings at the sample points
HISTORY_MONTHS = 24              # months kept for the _MoM tabs
SAMPLE_SCALE   = 30              # m; 10 m cost 194 EECU-h per all-India month (8-Dec-2026), 30 m ≈ 1/9 of that
GREEN_NDVI     = 0.30            # a sample point counts as actively cropped in a month when NDVI > this (Phase 5)
CROPLAND_SCALE = 40              # m; one-off WorldCover cropland area per tehsil (Phase 5)
