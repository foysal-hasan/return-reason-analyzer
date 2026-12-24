"""Reads and checks uploaded returns and sales. Uploads are untrusted, so everything is bounded."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from decimal import Decimal

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table

from .returns import Return

MAX_ROWS = 10_000
MAX_NAME, MAX_REASON = 200, 5000  # characters
MAX_NUMBER, MAX_DECIMALS = Decimal(10) ** 9, 6
YES, NO = {"yes", "y", "true", "1"}, {"no", "n", "false", "0"}
MONEY = ("refund", "unit_cost", "shipping_cost", "handling_cost")
NUMBER = re.compile(r"\d+(,\d{3})*(\.\d+)?|\.\d+")


def read_returns(data: bytes) -> list[Return]:
    """Needs return_id, sku and reason. Cost columns, date, product and quantity are optional."""
    rows = _rows(data, {"return_id", "sku", "reason"}, "returns")
    found = [_return(row, number) for number, row in rows]
    repeated = [key for key, n in Counter(r.return_id for r in found).items() if n > 1]
    if repeated:
        raise InvalidInput(f"return_id must be unique. Repeated: {', '.join(repeated[:5])}.")
    return found


def read_sales(data: bytes) -> dict[str, Decimal]:
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)
    for number, row in _rows(data, {"sku", "units_sold"}, "sales"):
        totals[row["sku"]] += _number(row["units_sold"], f"Row {number} units_sold") or 0
    return dict(totals)


def _rows(data: bytes, required: set[str], what: str) -> list[tuple[int, dict[str, str]]]:
    """Rows with their number in the file. Empty rows are left out."""
    columns, rows = read_table(data, f"The {what} file")
    names = {column: column.replace(" ", "_") for column in columns}
    if len(columns) == 1 and ";" in "".join(columns):
        raise InvalidInput(f"The {what} file has semicolons between its columns. Save it with commas.")
    if missing := required - set(names.values()):
        raise InvalidInput(f"The {what} file needs these columns: {', '.join(sorted(missing))}.")
    found = []
    for number, row in enumerate(rows, 2):
        if not any(row.values()):
            continue
        if any("\x00" in value for value in row.values()):
            raise InvalidInput(f"Row {number} of the {what} file is not plain text.")
        found.append((number, {names[column]: value for column, value in row.items()}))
        if len(found) > MAX_ROWS:
            raise InvalidInput(f"The {what} file has more than {MAX_ROWS:,} rows. Split it by period.")
    if not found:
        raise InvalidInput(f"The {what} file has no rows.")
    return found


def _return(row: Mapping[str, str], number: int) -> Return:
    if not row["return_id"] or not row["sku"]:
        raise InvalidInput(f"Row {number}: return_id and sku cannot be empty.")
    names = {k: row.get(k, "") for k in ("return_id", "sku", "product", "date")}
    for column, value in names.items():
        if len(value) > MAX_NAME:
            raise InvalidInput(f"Row {number}: {column} is longer than {MAX_NAME} characters.")
    if len(row["reason"]) > MAX_REASON:
        raise InvalidInput(f"Row {number}: reason is longer than {MAX_REASON:,} characters.")
    resale = row.get("resaleable", "").lower()
    if resale and resale not in YES | NO:
        raise InvalidInput(f"Row {number}: resaleable must be yes, no or empty.")
    quantity = _number(row.get("quantity", ""), f"Row {number} quantity")
    return Return(
        return_id=row["return_id"], sku=row["sku"], product=names["product"] or row["sku"], date=names["date"],
        reason=row["reason"], quantity=Decimal(1) if quantity is None else quantity,
        resaleable=resale in YES if resale else None,
        **{column: _number(row.get(column, ""), f"Row {number} {column}") for column in MONEY},
    )


def _number(value: str, where: str) -> Decimal | None:
    if not value:
        return None
    cleaned = re.sub(r"[$€£\s]", "", value)
    if not NUMBER.fullmatch(cleaned):
        raise InvalidInput(f"{where}: “{value[:40]}” is not a number. Use a point for decimals.")
    number = Decimal(cleaned.replace(",", ""))
    if number > MAX_NUMBER:
        raise InvalidInput(f"{where}: “{value[:40]}” is too large.")
    return number if len(cleaned.partition(".")[2]) <= MAX_DECIMALS else round(number, MAX_DECIMALS)
