"""One returned item and what it cost."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Return:
    """`return_id` is the shop's own number. Costs that the export does not give are None, never zero."""

    return_id: str
    sku: str
    product: str
    date: str
    reason: str
    quantity: Decimal = Decimal(1)
    refund: Decimal | None = None
    unit_cost: Decimal | None = None
    shipping_cost: Decimal | None = None
    handling_cost: Decimal | None = None
    resaleable: bool | None = None

    @property
    def loss(self) -> Decimal:
        """Known loss. A refund is returned revenue, not a loss, so it is reported separately."""
        total = (self.shipping_cost or Decimal(0)) + (self.handling_cost or Decimal(0))
        if self.resaleable is False and self.unit_cost is not None:
            total += self.unit_cost * self.quantity
        return total

    @property
    def cost_complete(self) -> bool:
        if None in (self.shipping_cost, self.handling_cost, self.resaleable):
            return False
        return bool(self.resaleable) or self.unit_cost is not None
