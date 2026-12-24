"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from foundation.api.dependencies import PrincipalDep
from products.return_reason_analyzer.application.ai_work import AiWork
from products.return_reason_analyzer.application.datasets import MAX_NAME, Datasets
from products.return_reason_analyzer.application.searches import Searches

from .schemas import CauseChange, CauseId, CauseOut, DatasetInfoOut, DatasetOut, ReturnOut, SearchIn, SearchOut, Text

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
After = Annotated[UUID | None, Query(description="Return items that follow this id")]


def build_router(datasets: Datasets, ai: AiWork, searches: Searches, sample: tuple[bytes, bytes]) -> APIRouter:
    router = APIRouter(tags=["Return reason analyzer"])

    @router.get("/causes")
    async def list_causes(_: PrincipalDep) -> list[CauseOut]:
        """The causes a return can have."""
        return [CauseOut.model_validate(c) for c in datasets.book.all]

    @router.get("/datasets")
    async def list_datasets(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[DatasetInfoOut]:
        """Your sets of returns, newest first."""
        return [DatasetInfoOut.model_validate(d) for d in await datasets.list(who.org_id, before, limit)]

    @router.post("/datasets", status_code=202)
    async def add_dataset(
        returns: Annotated[UploadFile, File(description="Columns return_id, sku, reason, and optional costs")],
        who: PrincipalDep,
        sales: Annotated[UploadFile | None, File(description="Columns sku and units_sold")] = None,
        name: Annotated[str, Form(max_length=MAX_NAME)] = "Untitled",
    ) -> DatasetOut:
        """UTF-8 CSV files, up to 5 MB together. The report is worked out in the background: read the set until
        its status is no longer `working`."""
        files = await returns.read(), await sales.read() if sales else b""
        return DatasetOut.of(await datasets.add(who.org_id, who.actor, name, *files))

    @router.post("/datasets/sample", status_code=202)
    async def add_sample(who: PrincipalDep) -> DatasetOut:
        """Returns of an invented shop, to try the product with."""
        return DatasetOut.of(await datasets.add(who.org_id, who.actor, "Example shop", *sample))

    @router.get("/datasets/{dataset_id}")
    async def get_dataset(dataset_id: UUID, who: PrincipalDep) -> DatasetOut:
        """The report of one set: loss per cause, products that stand out, and the state of the AI steps."""
        return DatasetOut.of(await datasets.get(who.org_id, dataset_id))

    @router.delete("/datasets/{dataset_id}", status_code=204)
    async def delete_dataset(dataset_id: UUID, who: PrincipalDep) -> None:
        """Deletes the set with its returns, labels and searches."""
        await datasets.delete(who.org_id, dataset_id)

    @router.get("/datasets/{dataset_id}/returns")
    async def list_returns(
        dataset_id: UUID, who: PrincipalDep, cause: CauseId | None = None,
        sku: Annotated[Text | None, Query(max_length=200)] = None, after: After = None, limit: Limit = 50,
    ) -> list[ReturnOut]:
        """In the order of the file."""
        return [ReturnOut.of(r) for r in await datasets.returns(who.org_id, dataset_id, cause, sku, after, limit)]

    @router.patch("/returns/{row_id}")
    async def change_cause(row_id: UUID, body: CauseChange, who: PrincipalDep) -> ReturnOut:
        """The report is worked out again in the background."""
        return ReturnOut.of(
            await datasets.change_cause(who.org_id, row_id, body.expected, body.cause, who.actor)
        )

    @router.post("/datasets/{dataset_id}/labels", status_code=202)
    async def label_with_ai(dataset_id: UUID, who: PrincipalDep) -> DatasetOut:
        """Sends up to 60 unclear notes to the AI. Read the set until `labelling` is false."""
        return DatasetOut.of(await ai.request_labels(who.org_id, dataset_id))

    @router.post("/datasets/{dataset_id}/brief", status_code=202)
    async def write_brief(dataset_id: UUID, who: PrincipalDep) -> DatasetOut:
        """Sends the main figures to the AI. Read the set until `briefing` is false."""
        return DatasetOut.of(await ai.request_brief(who.org_id, dataset_id))

    @router.post("/datasets/{dataset_id}/searches", status_code=202)
    async def start_search(dataset_id: UUID, body: SearchIn, who: PrincipalDep) -> SearchOut:
        """Finds notes by words and by meaning, in the background."""
        return SearchOut.of(await searches.start(who.org_id, dataset_id, body.query))

    @router.get("/searches/{search_id}")
    async def get_search(search_id: UUID, who: PrincipalDep) -> SearchOut:
        """The notes that were found. Read it until the status is no longer `working`."""
        return SearchOut.of(await searches.get(who.org_id, search_id))

    return router
