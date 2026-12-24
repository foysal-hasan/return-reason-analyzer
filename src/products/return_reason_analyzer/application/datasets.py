"""Adding return files, correcting causes, and the background job that works out the report."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.return_reason_analyzer.domain.causes import CauseBook
from products.return_reason_analyzer.domain.intake import read_returns, read_sales
from products.return_reason_analyzer.domain.report import build_report

from .meaning import INDEX_JOB
from .ports import Dataset, DatasetInfo, ReturnUnit, ReturnUnits, SavedReturn, Status

REPORT_JOB = "return_reasons.report"
MAX_NAME = 120
NO_DATASET = "There is no such set of returns."
GAVE_UP = "The app failed while working out this report. Change a cause to try again, or add the file again."


async def refresh_report(unit: ReturnUnit, org_id: UUID, dataset_id: UUID) -> None:
    run = await unit.store.start_run(dataset_id)
    await unit.jobs.add(REPORT_JOB, {"dataset_id": str(dataset_id), "run": run}, org_id)


class Datasets:
    def __init__(self, units: ReturnUnits, book: CauseBook):
        self._units, self.book = units, book

    async def add(self, org_id: UUID, actor: str, name: str, returns_csv: bytes, sales_csv: bytes) -> Dataset:
        name = " ".join(name.split()) or "Untitled"
        if len(name) > MAX_NAME or "\x00" in name:
            raise InvalidInput(f"Use a name of at most {MAX_NAME} characters.")
        returns = await asyncio.to_thread(read_returns, returns_csv)
        sales = await asyncio.to_thread(read_sales, sales_csv) if sales_csv.strip() else {}
        skus = {r.sku for r in returns}
        async with self._units(org_id) as unit:
            await unit.store.lock_storage()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.stored_returns() + len(returns) > limit:
                raise LimitReached(f"Your plan stores {limit:,} returns. Delete a set or upgrade.")
            dataset_id = await unit.store.add_dataset(
                name, actor, returns, {sku: sold for sku, sold in sales.items() if sku in skus}
            )
            await unit.jobs.add(REPORT_JOB, {"dataset_id": str(dataset_id), "run": 1}, org_id)
            await unit.jobs.add(INDEX_JOB, {"dataset_id": str(dataset_id)}, org_id)
        return await self.get(org_id, dataset_id)

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[DatasetInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.datasets(before, limit)

    async def get(self, org_id: UUID, dataset_id: UUID) -> Dataset:
        async with self._units(org_id) as unit:
            dataset = await unit.store.dataset(dataset_id)
        if dataset is None:
            raise NotFound(NO_DATASET)
        return dataset

    async def delete(self, org_id: UUID, dataset_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_dataset(dataset_id):
                raise NotFound(NO_DATASET)

    async def returns(
        self, org_id: UUID, dataset_id: UUID, cause: str | None, sku: str | None, after: UUID | None, limit: int
    ) -> Sequence[SavedReturn]:
        await self.get(org_id, dataset_id)
        async with self._units(org_id) as unit:
            return await unit.store.returns(dataset_id, cause, sku, after, limit)

    async def change_cause(self, org_id: UUID, row_id: UUID, before: str, after: str, actor: str) -> SavedReturn:
        if after not in self.book:
            raise InvalidInput("There is no such cause.")
        async with self._units(org_id) as unit:
            found = await unit.store.one_return(row_id)
            if found is None:
                raise NotFound("There is no such return.")
            await refresh_report(unit, org_id, found[0])  # First, so every change locks the set before its returns.
            if not await unit.store.change_cause(row_id, before, after, actor):
                raise Conflict("This cause was changed meanwhile. Load the notes again.")
            changed = await unit.store.one_return(row_id)
        if changed is None:
            raise NotFound("There is no such return.")
        return changed[1]

    async def work_out(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            dataset = await unit.store.dataset(dataset_id)
            if dataset is None or dataset.run != run or dataset.status is not Status.WORKING:
                return
            rows, sales = await unit.store.all_returns(dataset_id), await unit.store.sales(dataset_id)
        new = await asyncio.to_thread(self._classify, rows)
        labelled = [(r.item, r.cause or new[r.id][0]) for r in rows]
        report = await asyncio.to_thread(build_report, labelled, sales, self.book)
        async with self._units(org_id) as unit:
            await unit.store.finish_run(dataset_id, run, report, new)

    async def give_up(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_run(dataset_id, run, GAVE_UP)

    def _classify(self, rows: Sequence[SavedReturn]) -> Mapping[UUID, tuple[str, Sequence[str]]]:
        return {r.id: self.book.classify(r.item.reason) for r in rows if r.cause is None}
