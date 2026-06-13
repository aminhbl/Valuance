"""Single source of truth for every valuation knob.

All dollar figures and thresholds the engine uses live here so KV's lending
team can review and tune the model without touching engine code. The values
below are defensible Alberta-residential starting points; in production each
would be calibrated against historical appraisals per market (DECISIONS.md
covers how).
"""

from comp_agent.schemas import SearchTier

# --- Search fallback ladder ---------------------------------------------
# Start strict; widen only when the strict tier can't produce MIN_COMPS.
# Each widening is recorded in the result flags and lowers max confidence.
SEARCH_LADDER: list[SearchTier] = [
    SearchTier(radius_km=2.0, max_age_days=180, sqft_band=0.20),
    SearchTier(radius_km=5.0, max_age_days=270, sqft_band=0.25),
    SearchTier(radius_km=10.0, max_age_days=365, sqft_band=0.35),
]
MIN_COMPS = 3  # below this, the valuation is INSUFFICIENT -> manual review
TARGET_COMPS = 8  # keep the N most similar comps per tier

# --- Similarity weights (must sum to 1.0) --------------------------------
# Location and size dominate, matching how appraisers rank comparables.
SIMILARITY_WEIGHTS: dict[str, float] = {
    "distance": 0.25,
    "recency": 0.15,
    "sqft": 0.20,
    "beds": 0.10,
    "baths": 0.05,
    "year_built": 0.10,
    "garage": 0.05,
    "basement": 0.05,
    "neighbourhood": 0.05,
}

# --- Adjustment table (CAD) ----------------------------------------------
# Marginal contribution of each feature difference, comp -> subject.
BEDROOM_VALUE = 12_000
BATHROOM_VALUE = 9_000
GARAGE_SPACE_VALUE = 14_000
FINISHED_BASEMENT_VALUE = 28_000
AGE_VALUE_PER_YEAR = 600  # newer build premium per year of age difference
AGE_ADJUSTMENT_CAP = 25_000
# A marginal square foot is worth less than the average one (the average
# embeds land + fixed components). 0.5x median $/sqft is a standard heuristic.
MARGINAL_PPSF_FRACTION = 0.5
# Appraisal rule of thumb: a comp needing >25% gross adjustment is weak.
MAX_GROSS_ADJUSTMENT_RATIO = 0.25

# --- Outlier handling -----------------------------------------------------
OUTLIER_MIN_SAMPLE = 5  # only trim when we have enough comps to spare
OUTLIER_MAD_THRESHOLD = 2.5  # modified z-score cutoff on adjusted prices

# --- Reconciliation -------------------------------------------------------
MIN_RANGE_HALF_WIDTH_PCT = 0.025  # never report a range tighter than +/-2.5%

# --- Confidence thresholds ------------------------------------------------
HIGH_MIN_COMPS = 5
HIGH_MIN_SIMILARITY = 0.70
HIGH_MAX_SPREAD_CV = 0.08  # coefficient of variation of adjusted prices
HIGH_MAX_GROSS_ADJ = 0.15
LOW_MAX_COMPS = 3
LOW_SPREAD_CV = 0.15
LOW_GROSS_ADJ = 0.25

# --- Market trend ----------------------------------------------------------
TREND_MIN_SALES = 30  # below this, treat the fitted trend as unreliable
