"""Synthetic Alberta residential sales generator.

Mimics what a Pillar 9 (Alberta MLS) sold-listing export would carry, with a
known ground-truth price model: city/neighbourhood base $/sqft, feature
contributions that mirror the engine's adjustment table, a city-level
appreciation trend, and 5% noise. Because the ground truth is known, tests
can verify the engine roughly recovers it.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

from comp_agent import config
from comp_agent.schemas import PropertyType

# (name, lat, lon, price multiplier, sampling weight)
# Low-weight outlying areas (Rocky View, Sturgeon County) exist deliberately
# so thin-comp / rural edge cases occur in the data.
NEIGHBOURHOODS: dict[str, list[tuple[str, float, float, float, int]]] = {
    "Calgary": [
        ("Beltline", 51.039, -114.079, 1.05, 10),
        ("Bridgeland", 51.052, -114.041, 1.08, 8),
        ("Killarney", 51.030, -114.127, 1.10, 8),
        ("Signal Hill", 51.022, -114.166, 1.05, 8),
        ("Tuscany", 51.125, -114.243, 1.00, 9),
        ("Evanston", 51.174, -114.119, 0.95, 9),
        ("Auburn Bay", 50.890, -113.955, 0.98, 9),
        ("Forest Lawn", 51.040, -113.974, 0.80, 7),
        ("Rocky View", 51.220, -114.300, 1.15, 1),
    ],
    "Edmonton": [
        ("Oliver", 53.543, -113.521, 1.00, 9),
        ("Garneau", 53.519, -113.518, 1.05, 8),
        ("Glenora", 53.546, -113.553, 1.15, 7),
        ("Mill Woods", 53.461, -113.428, 0.85, 9),
        ("Terwillegar", 53.452, -113.587, 1.00, 9),
        ("Summerside", 53.418, -113.452, 0.95, 8),
        ("Windermere", 53.428, -113.620, 1.05, 8),
        ("Sturgeon County", 53.800, -113.600, 1.10, 1),
    ],
}

BASE_PPSF: dict[str, dict[PropertyType, float]] = {
    "Calgary": {
        PropertyType.DETACHED: 415.0,
        PropertyType.SEMI_DETACHED: 400.0,
        PropertyType.TOWNHOUSE: 380.0,
        PropertyType.APARTMENT: 340.0,
    },
    "Edmonton": {
        PropertyType.DETACHED: 320.0,
        PropertyType.SEMI_DETACHED: 305.0,
        PropertyType.TOWNHOUSE: 280.0,
        PropertyType.APARTMENT: 245.0,
    },
}

ANNUAL_APPRECIATION = {"Calgary": 0.06, "Edmonton": 0.04}

SQFT_RANGES = {
    PropertyType.DETACHED: (1300, 2600),
    PropertyType.SEMI_DETACHED: (1150, 1750),
    PropertyType.TOWNHOUSE: (1050, 1600),
    PropertyType.APARTMENT: (550, 1100),
}

TYPE_WEIGHTS = [
    (PropertyType.DETACHED, 45),
    (PropertyType.SEMI_DETACHED, 10),
    (PropertyType.TOWNHOUSE, 20),
    (PropertyType.APARTMENT, 25),
]

STREETS = [
    "Maple Way", "Aspen Dr", "Riverbend Rd", "Chinook Gate", "Prairie Ave",
    "Spruce Cres", "Foothills Blvd", "Willow Pl", "Birch Bay", "Summit St",
]


def _sample_sale(rng: random.Random, idx: int, window_start: date, window_days: int) -> dict:
    city = "Calgary" if rng.random() < 0.6 else "Edmonton"
    hoods = NEIGHBOURHOODS[city]
    name, lat, lon, mult, _ = rng.choices(hoods, weights=[h[4] for h in hoods])[0]
    ptype = rng.choices([t for t, _ in TYPE_WEIGHTS], weights=[w for _, w in TYPE_WEIGHTS])[0]

    lo, hi = SQFT_RANGES[ptype]
    sqft = rng.randint(lo, hi)
    beds = max(1, min(5, sqft // 600 + rng.choice([0, 0, 1])))
    baths = max(1.0, beds - rng.choice([0, 1, 1])) + rng.choice([0.0, 0.5])
    year_built = rng.randint(1955, 2024)
    if ptype == PropertyType.APARTMENT:
        garage = rng.choice([0, 1])
        basement = False
    else:
        garage = rng.choice([0, 1, 2, 2, 3])
        basement = rng.random() < 0.5

    sale_offset = rng.randint(0, window_days)
    sale_date = window_start + timedelta(days=sale_offset)
    years_elapsed = sale_offset / 365.0

    price = BASE_PPSF[city][ptype] * mult * sqft
    price += (beds - 3) * config.BEDROOM_VALUE
    price += (baths - 2) * config.BATHROOM_VALUE
    price += garage * config.GARAGE_SPACE_VALUE
    price += config.FINISHED_BASEMENT_VALUE if basement else 0
    age_years = sale_date.year - year_built
    price -= min(age_years * config.AGE_VALUE_PER_YEAR, config.AGE_ADJUSTMENT_CAP + 5_000)
    price *= (1 + ANNUAL_APPRECIATION[city]) ** years_elapsed
    price *= rng.gauss(1.0, 0.05)
    price = max(int(round(price / 500) * 500), 100_000)

    return {
        "id": f"A{idx:07d}",
        "address": f"{rng.randint(10, 9999)} {rng.choice(STREETS)}",
        "city": city,
        "neighbourhood": name,
        "latitude": round(lat + rng.gauss(0, 0.012), 6),
        "longitude": round(lon + rng.gauss(0, 0.012), 6),
        "property_type": ptype.value,
        "beds": beds,
        "baths": baths,
        "sqft": sqft,
        "year_built": year_built,
        "garage_spaces": garage,
        "basement_finished": basement,
        "sale_price": price,
        "sale_date": sale_date.isoformat(),
    }


def generate(n: int = 3000, seed: int = 42, end_date: date | None = None) -> list[dict]:
    rng = random.Random(seed)
    end = end_date or date.today()
    window_days = 730
    window_start = end - timedelta(days=window_days)
    return [_sample_sale(rng, i, window_start, window_days) for i in range(n)]


def write_dataset(path: Path, n: int = 3000, seed: int = 42) -> int:
    sales = generate(n=n, seed=seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sales, indent=1), encoding="utf-8")
    return len(sales)
