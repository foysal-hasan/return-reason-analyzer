"""The background jobs that ask the AI to label unclear notes and to write a brief."""

from __future__ import annotations

from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, LimitReached, NotFound, Unavailable
from products.return_reason_analyzer.domain.ai import (
    BATCH,
    BRIEF_INSTRUCTIONS,
    LABEL_INSTRUCTIONS,
    Draft,
    Labels,
    brief_prompt,
    check_brief,
    check_labels,
    label_prompt,
)
from products.return_reason_analyzer.domain.causes import CauseBook

from .datasets import NO_DATASET, refresh_report
from .ports import Dataset, ReturnUnits

PRODUCT = "return-reason-analyzer"
LABEL_JOB, BRIEF_JOB = "return_reasons.label", "return_reasons.brief"
BUSY = "The report is not ready yet, or the AI is already working on it."
GAVE_UP = "The app failed during this AI step."


class AiWork:
    def __init__(self, units: ReturnUnits, model: LanguageModel, book: CauseBook):
        self._units, self._model, self._book = units, model, book

    async def request_labels(self, org_id: UUID, dataset_id: UUID) -> Dataset:
        async with self._units(org_id) as unit:
            before = await unit.store.dataset(dataset_id)
            if before is None:
                raise NotFound(NO_DATASET)
            if before.report and not before.unread_notes:
                raise Conflict("The AI has read every unclear note already.")
            run = await unit.store.start_labelling(dataset_id)
            if run is None:
                raise Conflict(BUSY)
            await unit.jobs.add(LABEL_JOB, {"dataset_id": str(dataset_id), "run": run}, org_id)
        return await self._get(org_id, dataset_id)

    async def label(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            dataset, plan = await unit.store.dataset(dataset_id), await unit.store.plan()
            if dataset is None or not dataset.labelling or dataset.label_run != run:
                return
            notes = await unit.store.unread_notes(dataset_id, BATCH)
        try:
            answer = Labels(labels=[])
            if notes:
                answer = await self._model.structured(
                    org_id=org_id, plan=plan, product=PRODUCT, system=LABEL_INSTRUCTIONS,
                    prompt=label_prompt(notes, self._book), schema=Labels,
                )
        except (LimitReached, Unavailable) as e:
            await self._fail_labels(org_id, dataset_id, run, e.message)
            return
        causes, problems = check_labels(answer, notes, self._book)
        async with self._units(org_id) as unit:
            if await unit.store.finish_labelling(dataset_id, run, list(notes), causes, problems):
                await refresh_report(unit, org_id, dataset_id)

    async def give_up_labels(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        await self._fail_labels(org_id, dataset_id, run, GAVE_UP)

    async def request_brief(self, org_id: UUID, dataset_id: UUID) -> Dataset:
        await self._get(org_id, dataset_id)
        async with self._units(org_id) as unit:
            run = await unit.store.start_brief(dataset_id)
            if run is None:
                raise Conflict(BUSY)
            await unit.jobs.add(BRIEF_JOB, {"dataset_id": str(dataset_id), "run": run}, org_id)
        return await self._get(org_id, dataset_id)

    async def write_brief(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            dataset, plan = await unit.store.dataset(dataset_id), await unit.store.plan()
        if dataset is None or dataset.report is None or not dataset.briefing or dataset.brief_run != run:
            return
        prompt = brief_prompt(dataset.report)
        brief, error = None, None
        try:
            draft = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=BRIEF_INSTRUCTIONS, prompt=prompt, schema=Draft
            )
            brief = check_brief(draft, prompt)
        except (LimitReached, Unavailable) as e:
            error = e.message
        async with self._units(org_id) as unit:
            await unit.store.finish_brief(dataset_id, run, brief, dataset.report_run, error)

    async def give_up_brief(self, org_id: UUID, dataset_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_brief(dataset_id, run, None, None, GAVE_UP)

    async def _fail_labels(self, org_id: UUID, dataset_id: UUID, run: int, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_labelling(dataset_id, run, error)

    async def _get(self, org_id: UUID, dataset_id: UUID) -> Dataset:
        async with self._units(org_id) as unit:
            dataset = await unit.store.dataset(dataset_id)
        if dataset is None:
            raise NotFound(NO_DATASET)
        return dataset
