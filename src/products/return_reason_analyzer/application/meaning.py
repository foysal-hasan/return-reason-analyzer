"""Search by meaning needs an embedding of every note. When that fails, search uses words only."""

from __future__ import annotations

from uuid import UUID

import structlog

from foundation.application.ports import Embedder
from products.return_reason_analyzer.domain.searching import MIN_SIMILARITY

from .ports import ReturnUnits, Status

log = structlog.get_logger()
INDEX_JOB = "return_reasons.index"
BATCH = 32  # Small, so other customers' texts get their turn between batches.
MAX_NOTE = 2000
CANDIDATES = 50


class Meaning:
    def __init__(self, units: ReturnUnits, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def index(self, org_id: UUID, dataset_id: UUID) -> None:
        """Saves each batch, so a repeated job continues where the last one stopped."""
        while True:
            async with self._units(org_id) as unit:
                waiting = await unit.store.notes_without_embedding(dataset_id, BATCH)
                if not waiting:
                    await unit.store.set_meaning(dataset_id, Status.READY)
                    return
            vectors = await self._embedder.embed([note[:MAX_NOTE] for note in waiting.values()])
            async with self._units(org_id) as unit:
                await unit.store.save_embeddings(dict(zip(waiting, vectors, strict=True)))

    async def give_up(self, org_id: UUID, dataset_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.set_meaning(dataset_id, Status.FAILED)

    async def nearest(self, org_id: UUID, dataset_id: UUID, query: str) -> list[UUID] | None:
        """None when the query could not be compared by meaning."""
        try:
            [vector] = await self._embedder.embed([query])
        except Exception:
            log.exception("embedding_failed")
            return None
        async with self._units(org_id) as unit:
            return await unit.store.nearest(dataset_id, vector, MIN_SIMILARITY, CANDIDATES)
