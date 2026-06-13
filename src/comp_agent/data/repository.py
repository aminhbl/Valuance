"""Sales data access layer.

`SalesRepository` is the seam where real data plugs in: a Pillar 9 / MLS
feed, Alberta land-titles transfers, or KV's own closed-deal history would
each be an implementation of this protocol. The engine only ever sees
`SaleRecord`s, so swapping the source touches nothing downstream.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from comp_agent.schemas import PropertyType, SaleRecord


class SalesRepository(Protocol):
    def candidates(self, city: str, property_type: PropertyType) -> list[SaleRecord]:
        """All sales in `city` of `property_type` (coarse pre-filter only)."""
        ...

    def city_sales(self, city: str) -> list[SaleRecord]:
        """All sales in `city`, used for market-trend estimation."""
        ...


class JsonSalesRepository:
    """Backed by the generated JSON dataset; indexes by (city, type)."""

    def __init__(self, records: list[SaleRecord]):
        self._by_city: dict[str, list[SaleRecord]] = {}
        self._by_city_type: dict[tuple[str, PropertyType], list[SaleRecord]] = {}
        for rec in records:
            key = rec.city.lower()
            self._by_city.setdefault(key, []).append(rec)
            self._by_city_type.setdefault((key, rec.property_type), []).append(rec)

    @classmethod
    def from_file(cls, path: Path) -> "JsonSalesRepository":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls([SaleRecord.model_validate(r) for r in raw])

    def candidates(self, city: str, property_type: PropertyType) -> list[SaleRecord]:
        return self._by_city_type.get((city.lower(), property_type), [])

    def city_sales(self, city: str) -> list[SaleRecord]:
        return self._by_city.get(city.lower(), [])
