"""Storage the analyzer needs. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.return_reason_analyzer.domain.ai import Brief
from products.return_reason_analyzer.domain.report import Report
from products.return_reason_analyzer.domain.returns import Return
from products.return_reason_analyzer.domain.searching import FoundBy


class Status(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


class Source(StrEnum):
    """Who gave a return its cause."""

    RULES = "rules"
    AI = "ai"
    PERSON = "person"


@dataclass(frozen=True)
class DatasetInfo:
    id: UUID
    name: str
    status: Status
    return_count: int
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Dataset(DatasetInfo):
    """`run` grows with every change of a cause. `report_run` is the run the report belongs to."""

    run: int
    error: str | None
    report: Report | None
    report_run: int
    meaning: Status  # whether the notes can be searched by meaning
    unread_notes: int  # unclear notes the AI has not read yet
    labelling: bool
    label_run: int
    labelled: int | None  # by the last AI labelling
    label_problems: Sequence[str]
    label_error: str | None
    briefing: bool
    brief_run: int
    brief: Brief | None
    brief_report_run: int | None
    brief_error: str | None


@dataclass(frozen=True)
class SavedReturn:
    id: UUID
    item: Return
    cause: str | None  # None until the first analysis is done
    also: Sequence[str]
    source: Source
    labelled_by: str | None


@dataclass(frozen=True)
class Search:
    id: UUID
    dataset_id: UUID
    query: str
    status: Status
    notice: str | None
    results: Sequence[tuple[SavedReturn, FoundBy]]


class ReturnStore(Protocol):
    async def plan(self) -> str: ...

    # Datasets
    async def lock_storage(self) -> None: ...
    async def stored_returns(self) -> int: ...
    async def add_dataset(
        self, name: str, actor: str, returns: Sequence[Return], sales: Mapping[str, Decimal]
    ) -> UUID:
        """Saved as being worked on, in run 1."""

    async def datasets(self, before: UUID | None, limit: int) -> list[DatasetInfo]: ...
    async def dataset(self, dataset_id: UUID) -> Dataset | None: ...
    async def sales(self, dataset_id: UUID) -> dict[str, Decimal]: ...
    async def delete_dataset(self, dataset_id: UUID) -> bool: ...
    async def start_run(self, dataset_id: UUID) -> int:
        """Makes the report out of date and returns the new run number."""

    async def finish_run(
        self, dataset_id: UUID, run: int, report: Report, causes: Mapping[UUID, tuple[str, Sequence[str]]]
    ) -> bool:
        """Saves the report and first causes, only if this run is still the current one."""

    async def fail_run(self, dataset_id: UUID, run: int, error: str) -> bool: ...

    # Returns
    async def all_returns(self, dataset_id: UUID) -> list[SavedReturn]: ...
    async def returns(
        self, dataset_id: UUID, cause: str | None, sku: str | None, after: UUID | None, limit: int
    ) -> list[SavedReturn]: ...
    async def one_return(self, row_id: UUID) -> tuple[UUID, SavedReturn] | None:
        """The return and its dataset."""

    async def change_cause(self, row_id: UUID, before: str, after: str, actor: str) -> bool:
        """Only if the cause is still `before`."""

    # Meaning
    async def notes_without_embedding(self, dataset_id: UUID, limit: int) -> dict[UUID, str]: ...
    async def save_embeddings(self, vectors: Mapping[UUID, list[float]]) -> None: ...
    async def set_meaning(self, dataset_id: UUID, status: Status) -> None: ...
    async def nearest(self, dataset_id: UUID, vector: list[float], least: float, limit: int) -> list[UUID]: ...

    # AI
    async def start_labelling(self, dataset_id: UUID) -> int | None:
        """Return the new run number, or None if there is no report yet or the AI is at work."""

    async def unread_notes(self, dataset_id: UUID, limit: int) -> dict[str, str]:
        """Notes by return_id that nobody has labelled and the AI has not read."""

    async def finish_labelling(
        self, dataset_id: UUID, run: int, read: Sequence[str], causes: Mapping[str, str], problems: Sequence[str]
    ) -> int | None:
        """How many causes changed, or None if this run is not current. A person's label is never replaced."""

    async def fail_labelling(self, dataset_id: UUID, run: int, error: str) -> bool: ...
    async def start_brief(self, dataset_id: UUID) -> int | None:
        """Return the new run number, or None if there is no report yet or the AI is at work."""

    async def finish_brief(
        self, dataset_id: UUID, run: int, brief: Brief | None, report_run: int | None, error: str | None
    ) -> bool:
        """Only if this run is still the current one. Without a new brief the earlier one stays."""

    # Searches
    async def add_search(self, dataset_id: UUID, query: str, keep: int) -> UUID:
        """Save a search and delete all but the newest `keep` of the dataset."""

    async def search(self, search_id: UUID) -> Search | None: ...
    async def finish_search(
        self, search_id: UUID, status: Status, results: Sequence[tuple[UUID, FoundBy]], notice: str | None
    ) -> bool: ...


class ReturnUnit(Protocol):
    @property
    def store(self) -> ReturnStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class ReturnUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[ReturnUnit]: ...
