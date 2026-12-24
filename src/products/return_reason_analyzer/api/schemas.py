"""Request and response shapes."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.return_reason_analyzer.application.ports import Dataset, SavedReturn, Search, Source, Status
from products.return_reason_analyzer.domain.ai import Brief
from products.return_reason_analyzer.domain.report import Report, cents
from products.return_reason_analyzer.domain.searching import FoundBy

CauseId = Annotated[Text, Field(min_length=1, max_length=50)]


class CauseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    label: str


class DatasetInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    status: Status = Field(description="`working` while the report is being worked out")
    return_count: int
    created_by: str
    created_at: datetime


class DatasetOut(DatasetInfoOut):
    error: str | None
    report: Report | None = Field(description="The latest report. Out of date while the status is `working`")
    meaning: Status = Field(description="Whether search by meaning is ready")
    unread_notes: int = Field(description="Unclear notes that the AI has not read yet")
    labelling: bool = Field(description="True while the AI labels notes")
    labelled: int | None = Field(description="Notes the AI labelled the last time")
    label_problems: list[str] = Field(description="AI labels that failed the checks")
    label_error: str | None
    briefing: bool = Field(description="True while the AI writes a brief")
    brief: Brief | None
    brief_outdated: bool = Field(description="True when the figures changed after the brief was written")
    brief_error: str | None

    @classmethod
    def of(cls, dataset: Dataset) -> DatasetOut:
        changed = dataset.brief is not None and dataset.brief_report_run != dataset.run
        return cls(**vars(dataset), brief_outdated=changed)


class ReturnOut(BaseModel):
    id: UUID
    return_id: str
    sku: str
    product: str
    date: str
    reason: str
    quantity: Decimal
    refund: Decimal | None
    cause: str | None
    also: list[str] = Field(description="Other causes the note mentions")
    source: Source
    labelled_by: str | None
    loss: Decimal
    cost_complete: bool = Field(description="False when costs are missing, so the true loss is higher")

    @classmethod
    def of(cls, saved: SavedReturn) -> ReturnOut:
        item = saved.item
        return cls(**{**vars(item), **vars(saved)}, loss=cents(item.loss), cost_complete=item.cost_complete)


class CauseChange(BaseModel):
    expected: CauseId = Field(description="The cause you saw. If it has changed since, the answer is 409.")
    cause: CauseId


class SearchIn(BaseModel):
    query: Text = Field(min_length=1, max_length=200)


class FoundNote(ReturnOut):
    found_by: FoundBy


class SearchOut(BaseModel):
    id: UUID
    dataset_id: UUID
    query: str
    status: Status
    notice: str | None = Field(description="Set when only matching words were used")
    results: list[FoundNote]

    @classmethod
    def of(cls, search: Search) -> SearchOut:
        found = [FoundNote(**ReturnOut.of(saved).model_dump(), found_by=by) for saved, by in search.results]
        return cls(**{**vars(search), "results": found})
