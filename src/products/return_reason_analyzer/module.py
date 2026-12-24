"""Connects the return reason analyzer's parts and hands them to the service."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.ai_work import BRIEF_JOB, LABEL_JOB, PRODUCT, AiWork
from .application.datasets import REPORT_JOB, Datasets
from .application.meaning import INDEX_JOB, Meaning
from .application.searches import SEARCH_JOB, Searches
from .domain.causes import CauseBook
from .infrastructure.store import PostgresReturnUnits

DATA = Path(__file__).parent / "data"


def load_causes() -> CauseBook:
    return CauseBook(json.loads((DATA / "causes.json").read_text(encoding="utf-8"))["causes"])


def create(services: Services) -> ProductModule:
    units, book = PostgresReturnUnits(services.database), load_causes()
    meaning = Meaning(units, services.embedder)
    datasets, ai, searches = Datasets(units, book), AiWork(units, services.model, book), Searches(units, meaning)
    sample = (DATA / "sample_returns.csv").read_bytes(), (DATA / "sample_sales.csv").read_bytes()

    async def report(job: Job) -> None:
        await datasets.work_out(*_target(job), job.payload["run"])

    async def report_failed(job: Job) -> None:
        await datasets.give_up(*_target(job), job.payload["run"])

    async def index(job: Job) -> None:
        await meaning.index(*_target(job))

    async def index_failed(job: Job) -> None:
        await meaning.give_up(*_target(job))

    async def label(job: Job) -> None:
        await ai.label(*_target(job), job.payload["run"])

    async def label_failed(job: Job) -> None:
        await ai.give_up_labels(*_target(job), job.payload["run"])

    async def brief(job: Job) -> None:
        await ai.write_brief(*_target(job), job.payload["run"])

    async def brief_failed(job: Job) -> None:
        await ai.give_up_brief(*_target(job), job.payload["run"])

    async def search(job: Job) -> None:
        await searches.run(*_target(job, "search_id"))

    async def search_failed(job: Job) -> None:
        await searches.give_up(*_target(job, "search_id"))

    return ProductModule(
        slug=PRODUCT,
        name="Return reason analyzer",
        summary="See why products come back, what each cause costs and what to fix first.",
        router=build_router(datasets, ai, searches, sample),
        jobs={REPORT_JOB: report, INDEX_JOB: index, LABEL_JOB: label, BRIEF_JOB: brief, SEARCH_JOB: search},
        failed_jobs={
            REPORT_JOB: report_failed, INDEX_JOB: index_failed, LABEL_JOB: label_failed, BRIEF_JOB: brief_failed,
            SEARCH_JOB: search_failed,
        },
    )


def _target(job: Job, name: str = "dataset_id") -> tuple[UUID, UUID]:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id, UUID(job.payload[name])
