"""What each cause costs, which products stand out, and what to do about it."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

from .causes import UNKNOWN, CauseBook
from .returns import Return
from .themes import MAX_NOTES, group_notes

MIN_HITS = 3
CHANCE = 0.05  # that a report without any real difference shows one hotspot or more
MAX_HOTSPOTS, MAX_THEMES, MAX_EXAMPLE = 100, 5, 300
CENT = Decimal("0.01")

type Labelled = tuple[Return, str]  # a return and its cause


class ProductCost(BaseModel):
    product: str
    cost: Decimal


class ThemeOut(BaseModel):
    terms: list[str]
    count: int
    example: str


class Hotspot(BaseModel):
    sku: str
    product: str
    cause: str
    label: str
    count: int
    of: int = Field(description="All returns of this product")
    share: float
    elsewhere: float = Field(description="Share of the cause among all other products")
    cost: Decimal
    return_rate: float | None = Field(description="Returned units per unit sold; null without sales")


class CauseReport(BaseModel):
    id: str
    label: str
    count: int
    cost: Decimal
    share: float = Field(description="Share of the total loss")
    average: Decimal
    owner: str | None
    fixes: list[str]
    top_products: list[ProductCost]
    themes: list[ThemeOut] = Field(description=f"Similar notes, from the first {MAX_NOTES:,} of this cause")


class Report(BaseModel):
    returns: int
    loss: Decimal
    refunds: Decimal
    incomplete_costs: int = Field(description="Returns that lack cost data, so the true loss is higher")
    unclassified: int
    first_date: date | None
    last_date: date | None
    causes: list[CauseReport]
    hotspots: list[Hotspot]


def build_report(rows: Sequence[Labelled], sales: Mapping[str, Decimal], book: CauseBook) -> Report:
    groups: defaultdict[str, list[Return]] = defaultdict(list)
    for item, cause in rows:
        groups[cause].append(item)
    total = sum((r.loss for r, _ in rows), Decimal(0))
    dates = [d for r, _ in rows if (d := _iso_date(r.date))]
    causes = [_cause(cause, items, total, book) for cause, items in groups.items()]
    return Report(
        returns=len(rows),
        loss=cents(total),
        refunds=cents(sum((r.refund or Decimal(0) for r, _ in rows), Decimal(0))),
        incomplete_costs=sum(not r.cost_complete for r, _ in rows),
        unclassified=len(groups.get(UNKNOWN, [])),
        first_date=min(dates, default=None),
        last_date=max(dates, default=None),
        causes=sorted(causes, key=lambda c: (-c.cost, -c.count, c.id)),
        hotspots=find_hotspots(rows, sales, book),
    )


def _cause(cause_id: str, items: Sequence[Return], total: Decimal, book: CauseBook) -> CauseReport:
    cause = book[cause_id]
    cost = sum((r.loss for r in items), Decimal(0))
    per_product: defaultdict[str, Decimal] = defaultdict(Decimal)
    for item in items:
        per_product[item.product] += item.loss
    top = sorted(per_product.items(), key=lambda pair: -pair[1])[:3]
    themes = group_notes([(r.return_id, r.reason) for r in items])[:MAX_THEMES]
    return CauseReport(
        id=cause.id, label=cause.label, count=len(items), cost=cents(cost),
        share=round(float(cost / total), 4) if total else 0, average=cents(cost / len(items)),
        owner=cause.owner, fixes=list(cause.fixes),
        top_products=[ProductCost(product=p, cost=cents(c)) for p, c in top],
        themes=[ThemeOut(terms=t.terms, count=t.count, example=t.example[:MAX_EXAMPLE]) for t in themes],
    )


def find_hotspots(rows: Sequence[Labelled], sales: Mapping[str, Decimal], book: CauseBook) -> list[Hotspot]:
    """Products where one cause is clearly more common than among the other products. Every product is compared for
    every cause, so the evidence each one needs grows with the number of comparisons."""
    per_sku = Counter(r.sku for r, _ in rows)
    per_cause = Counter(cause for _, cause in rows)
    units: defaultdict[str, Decimal] = defaultdict(Decimal)
    pairs: defaultdict[tuple[str, str], list[Return]] = defaultdict(list)
    for item, cause in rows:
        units[item.sku] += item.quantity
        pairs[item.sku, cause].append(item)
    least = CHANCE / (len(per_sku) * len(per_cause.keys() - {UNKNOWN}) or 1)
    found = []
    for (sku, cause), items in pairs.items():
        hits, returned = len(items), per_sku[sku]
        others = len(rows) - returned
        if cause == UNKNOWN or hits < MIN_HITS or not others:
            continue
        if chance_of(hits, returned, per_cause[cause], len(rows)) > least:
            continue
        elsewhere = (per_cause[cause] - hits) / others
        sold = sales.get(sku)
        found.append(
            Hotspot(
                sku=sku, product=items[0].product, cause=cause, label=book[cause].label, count=hits, of=returned,
                share=round(hits / returned, 3), elsewhere=round(elsewhere, 3),
                cost=cents(sum((r.loss for r in items), Decimal(0))),
                return_rate=round(float(units[sku] / sold), 4) if sold else None,
            )
        )
    return sorted(found, key=lambda h: -h.cost)[:MAX_HOTSPOTS]


def chance_of(hits: int, returned: int, with_cause: int, everything: int) -> float:
    """How likely `hits` or more are when the cause has nothing to do with the product (Fisher's exact test)."""
    others = everything - returned
    ways = _log_ways(everything, with_cause)
    return sum(
        math.exp(_log_ways(returned, n) + _log_ways(others, with_cause - n) - ways)
        for n in range(max(hits, with_cause - others), min(returned, with_cause) + 1)
    )


def _log_ways(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _iso_date(text: str) -> date | None:
    """Other formats, such as 3/7/2026, could mean two days, so they are not used for the period."""
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, ROUND_HALF_UP)
