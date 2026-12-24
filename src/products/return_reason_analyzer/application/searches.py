"""Searching the notes. The query needs an embedding, so this is a background job too."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, NotFound
from products.return_reason_analyzer.domain.searching import search_notes

from .datasets import NO_DATASET
from .meaning import Meaning
from .ports import ReturnUnits, Search, Status

SEARCH_JOB = "return_reasons.search"
KEPT = 20  # searches per set of returns
NOTICES = {
    Status.WORKING: "Search by meaning is still being prepared, so only matching words were used.",
    Status.FAILED: "Search by meaning could not be prepared for these returns, so only matching words were used.",
}
WORDS_ONLY = "Only matching words were used, because search by meaning failed."


class Searches:
    def __init__(self, units: ReturnUnits, meaning: Meaning):
        self._units, self._meaning = units, meaning

    async def start(self, org_id: UUID, dataset_id: UUID, query: str) -> Search:
        query = query.strip()
        if not query:
            raise InvalidInput("Write what to look for.")
        async with self._units(org_id) as unit:
            dataset = await unit.store.dataset(dataset_id)
            if dataset is None:
                raise NotFound(NO_DATASET)
            if dataset.report is None:
                raise Conflict("These returns are not ready yet.")
            search_id = await unit.store.add_search(dataset_id, query, KEPT)
            await unit.jobs.add(SEARCH_JOB, {"search_id": str(search_id)}, org_id)
        return await self.get(org_id, search_id)

    async def get(self, org_id: UUID, search_id: UUID) -> Search:
        async with self._units(org_id) as unit:
            search = await unit.store.search(search_id)
        if search is None:
            raise NotFound("There is no such search.")
        return search

    async def run(self, org_id: UUID, search_id: UUID) -> None:
        async with self._units(org_id) as unit:
            search = await unit.store.search(search_id)
            if search is None or search.status is not Status.WORKING:
                return
            dataset = await unit.store.dataset(search.dataset_id)
            rows = await unit.store.all_returns(search.dataset_id)
        if dataset is None:
            return
        close: list[UUID] | None = []
        notice = NOTICES.get(dataset.meaning)
        if notice is None:
            close = await self._meaning.nearest(org_id, search.dataset_id, search.query)
            notice = WORDS_ONLY if close is None else None
        notes = {r.id: r.item.reason for r in rows}
        found = await asyncio.to_thread(search_notes, search.query, notes, close or [])
        async with self._units(org_id) as unit:
            await unit.store.finish_search(search_id, Status.READY, found, notice)

    async def give_up(self, org_id: UUID, search_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_search(search_id, Status.FAILED, [], "The app failed while searching. Try again.")
