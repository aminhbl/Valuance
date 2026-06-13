"""Pydantic models shared across the data layer, engine, and agent."""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, Field


class PropertyType(str, Enum):
    DETACHED = "detached"
    SEMI_DETACHED = "semi_detached"
    TOWNHOUSE = "townhouse"
    APARTMENT = "apartment"


class PropertyAttributes(BaseModel):
    """Fields a typical Pillar 9 (Alberta MLS) residential listing carries."""

    city: str
    neighbourhood: str
    latitude: float
    longitude: float
    property_type: PropertyType
    beds: int = Field(ge=0)
    baths: float = Field(gt=0)
    sqft: int = Field(gt=0)
    year_built: int = Field(ge=1880, le=2030)
    garage_spaces: int = Field(default=0, ge=0)
    basement_finished: bool = False


class SubjectProperty(PropertyAttributes):
    address: str


class SaleRecord(PropertyAttributes):
    id: str
    address: str
    sale_price: int = Field(gt=0)
    sale_date: date


class SearchTier(BaseModel):
    radius_km: float
    max_age_days: int
    sqft_band: float  # max |sqft difference| as a fraction of subject sqft


class ScoredComp(BaseModel):
    sale: SaleRecord
    distance_km: float
    age_days: int
    similarity: float  # 0..1, weighted blend of the component scores
    components: dict[str, float]


class Adjustment(BaseModel):
    feature: str
    amount: int  # signed CAD added to the comp's price to make it subject-like
    rationale: str


class FlagSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Flag(BaseModel):
    """A caution raised by the engine, in language an underwriter can act on.

    `code` is stable for programmatic handling; `message` explains what
    happened and why it matters to the valuation.
    """

    code: str
    severity: FlagSeverity
    message: str


class AdjustedComp(BaseModel):
    comp: ScoredComp
    adjustments: list[Adjustment]
    adjusted_price: int
    gross_adjustment_ratio: float  # sum(|adjustments|) / sale_price
    flags: list[Flag] = Field(default_factory=list)


class MarketTrend(BaseModel):
    city: str
    annual_pct: float  # estimated annual price appreciation, e.g. 0.05
    median_ppsf: float
    n_sales: int
    reliable: bool  # False when too few sales to trust the fit


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INSUFFICIENT = "insufficient"


class ValuationResult(BaseModel):
    point_estimate: int | None
    range_low: int | None
    range_high: int | None
    confidence: Confidence
    comps: list[AdjustedComp]
    tier_used: int  # 1-based index into the search ladder
    flags: list[Flag]
    market_trend: MarketTrend | None
