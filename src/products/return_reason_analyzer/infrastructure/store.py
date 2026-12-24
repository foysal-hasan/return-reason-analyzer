"""Returns in Postgres. Every query names `org_id`, and row-level security enforces it again."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from pgvector import Vector
from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.return_reason_analyzer.application.ports import (
    Dataset,
    DatasetInfo,
    SavedReturn,
    Search,
    Source,
    Status,
)
from products.return_reason_analyzer.domain.ai import Brief
from products.return_reason_analyzer.domain.causes import UNKNOWN
from products.return_reason_analyzer.domain.report import Report
from products.return_reason_analyzer.domain.returns import Return
from products.return_reason_analyzer.domain.searching import FoundBy

INFO = "id, name, status, return_count, created_by, created_at"
DETAILS = """run, error, report, report_run, meaning, labelling, label_run, labelled, label_problems, label_error,
    briefing, brief_run, brief, brief_report_run, brief_error"""
ITEM = """return_id, sku, product, date, reason, quantity, refund, unit_cost, shipping_cost, handling_cost,
    resaleable"""
RETURN = f"id, {ITEM}, cause, also, source, labelled_by"
UNREAD = "cause = 'unclassified' AND source = 'rules' AND NOT ai_read AND reason <> ''"


class PostgresReturns(OrganizationStore):
    async def _new_id(self, sql: str, **values: object) -> UUID:
        row = await self._one(sql, **values)
        assert row is not None  # noqa: S101
        return row["id"]

    async def _change(self, sql: str, **values: object) -> int:
        return (await self._db.execute(sql, {"org": self._org, **values})).rowcount

    # Datasets

    async def lock_storage(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('return_reasons:' || %(org)s::text, 0))")

    async def stored_returns(self) -> int:
        row = await self._one(
            "SELECT coalesce(sum(return_count), 0)::int AS n FROM return_reasons_datasets WHERE org_id = %(org)s"
        )
        return row["n"] if row else 0

    async def add_dataset(
        self, name: str, actor: str, returns: Sequence[Return], sales: Mapping[str, Decimal]
    ) -> UUID:
        dataset_id = await self._new_id(
            """INSERT INTO return_reasons_datasets (org_id, name, created_by, return_count, sales)
               VALUES (%(org)s, %(name)s, %(actor)s, %(count)s, %(sales)s) RETURNING id""",
            name=name, actor=actor, count=len(returns), sales=Jsonb({sku: str(sold) for sku, sold in sales.items()}),
        )
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                f"""INSERT INTO return_reasons_returns (org_id, dataset_id, {ITEM})
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",  # noqa: S608
                [
                    (
                        self._org, dataset_id, r.return_id, r.sku, r.product, r.date, r.reason, r.quantity, r.refund,
                        r.unit_cost, r.shipping_cost, r.handling_cost, r.resaleable,
                    )
                    for r in returns
                ],
            )
        return dataset_id

    async def datasets(self, before: UUID | None, limit: int) -> list[DatasetInfo]:
        rows = await self._all(
            f"""SELECT {INFO} FROM return_reasons_datasets WHERE org_id = %(org)s
                AND (%(before)s::uuid IS NULL OR id < %(before)s) ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [DatasetInfo(**_with_status(r)) for r in rows]

    async def dataset(self, dataset_id: UUID) -> Dataset | None:
        row = await self._one(
            f"""SELECT {INFO}, {DETAILS},
                       (SELECT count(*) FROM return_reasons_returns
                        WHERE org_id = %(org)s AND dataset_id = %(id)s AND {UNREAD}) AS unread_notes
                FROM return_reasons_datasets WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=dataset_id,
        )
        if row is None:
            return None
        values: Row = _with_status(row) | {
            "report": Report.model_validate(row["report"]) if row["report"] else None,
            "brief": Brief.model_validate(row["brief"]) if row["brief"] else None,
            "meaning": Status(row["meaning"]),
        }
        return Dataset(**values)

    async def sales(self, dataset_id: UUID) -> dict[str, Decimal]:
        row = await self._one(
            "SELECT sales FROM return_reasons_datasets WHERE org_id = %(org)s AND id = %(id)s", id=dataset_id
        )
        return {sku: Decimal(sold) for sku, sold in row["sales"].items()} if row else {}

    async def delete_dataset(self, dataset_id: UUID) -> bool:
        return await self._change(
            "DELETE FROM return_reasons_datasets WHERE org_id = %(org)s AND id = %(id)s", id=dataset_id
        ) > 0

    async def start_run(self, dataset_id: UUID) -> int:
        row = await self._one(
            """UPDATE return_reasons_datasets SET status = 'working', run = run + 1, error = NULL
               WHERE org_id = %(org)s AND id = %(id)s RETURNING run""",
            id=dataset_id,
        )
        return row["run"] if row else 0

    async def finish_run(
        self, dataset_id: UUID, run: int, report: Report, causes: Mapping[UUID, tuple[str, Sequence[str]]]
    ) -> bool:
        if not await self._change(
            """UPDATE return_reasons_datasets SET status = 'ready', report = %(report)s, report_run = run
               WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND status = 'working'""",
            id=dataset_id, run=run, report=Jsonb(report.model_dump(mode="json")),
        ):
            return False
        await self._change(
            """UPDATE return_reasons_returns r SET cause = v.cause, also = string_to_array(v.also, ' ')
               FROM unnest(%(ids)s::uuid[], %(causes)s::text[], %(also)s::text[]) AS v (id, cause, also)
               WHERE r.org_id = %(org)s AND r.id = v.id AND r.cause IS NULL""",
            ids=list(causes), causes=[main for main, _ in causes.values()],
            also=[" ".join(also) for _, also in causes.values()],
        )
        return True

    async def fail_run(self, dataset_id: UUID, run: int, error: str) -> bool:
        return await self._change(
            """UPDATE return_reasons_datasets SET status = 'failed', error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND status = 'working'""",
            id=dataset_id, run=run, error=error,
        ) > 0

    # Returns

    async def all_returns(self, dataset_id: UUID) -> list[SavedReturn]:
        rows = await self._all(
            f"""SELECT {RETURN} FROM return_reasons_returns
                WHERE org_id = %(org)s AND dataset_id = %(dataset)s ORDER BY id""",  # noqa: S608
            dataset=dataset_id,
        )
        return [_saved(r) for r in rows]

    async def returns(
        self, dataset_id: UUID, cause: str | None, sku: str | None, after: UUID | None, limit: int
    ) -> list[SavedReturn]:
        filters = "".join(
            f" AND {condition}" for condition, given in (
                ("cause = %(cause)s", cause), ("sku = %(sku)s", sku), ("id > %(after)s", after)
            ) if given
        )
        rows = await self._all(
            f"""SELECT {RETURN} FROM return_reasons_returns
                WHERE org_id = %(org)s AND dataset_id = %(dataset)s{filters} ORDER BY id LIMIT %(limit)s""",  # noqa: S608
            dataset=dataset_id, cause=cause, sku=sku, after=after, limit=limit,
        )
        return [_saved(r) for r in rows]

    async def one_return(self, row_id: UUID) -> tuple[UUID, SavedReturn] | None:
        row = await self._one(
            f"""SELECT dataset_id, {RETURN} FROM return_reasons_returns
                WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=row_id,
        )
        return (row["dataset_id"], _saved(row)) if row else None

    async def change_cause(self, row_id: UUID, before: str, after: str, actor: str) -> bool:
        return await self._change(
            """UPDATE return_reasons_returns SET cause = %(after)s, source = 'person', labelled_by = %(actor)s
               WHERE org_id = %(org)s AND id = %(id)s AND cause = %(before)s""",
            id=row_id, before=before, after=after, actor=actor,
        ) > 0

    # Meaning. A set has at most a few thousand notes, so an exact scan is fast.

    async def notes_without_embedding(self, dataset_id: UUID, limit: int) -> dict[UUID, str]:
        rows = await self._all(
            """SELECT id, reason FROM return_reasons_returns WHERE org_id = %(org)s AND dataset_id = %(dataset)s
               AND embedding IS NULL AND reason <> '' ORDER BY id LIMIT %(limit)s""",
            dataset=dataset_id, limit=limit,
        )
        return {r["id"]: r["reason"] for r in rows}

    async def save_embeddings(self, vectors: Mapping[UUID, list[float]]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                "UPDATE return_reasons_returns SET embedding = %s WHERE org_id = %s AND id = %s",
                [(Vector(v), self._org, key) for key, v in vectors.items()],
            )

    async def set_meaning(self, dataset_id: UUID, status: Status) -> None:
        await self._change(
            "UPDATE return_reasons_datasets SET meaning = %(status)s WHERE org_id = %(org)s AND id = %(id)s",
            id=dataset_id, status=status.value,
        )

    async def nearest(self, dataset_id: UUID, vector: list[float], least: float, limit: int) -> list[UUID]:
        rows = await self._all(
            """SELECT id FROM return_reasons_returns WHERE org_id = %(org)s AND dataset_id = %(dataset)s
               AND embedding IS NOT NULL AND 1 - (embedding <=> %(vector)s) >= %(least)s
               ORDER BY embedding <=> %(vector)s, id LIMIT %(limit)s""",
            dataset=dataset_id, vector=Vector(vector), least=least, limit=limit,
        )
        return [r["id"] for r in rows]

    # AI

    async def start_labelling(self, dataset_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE return_reasons_datasets SET labelling = true, label_run = label_run + 1, label_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND report IS NOT NULL AND NOT labelling RETURNING label_run""",
            id=dataset_id,
        )
        return row["label_run"] if row else None

    async def unread_notes(self, dataset_id: UUID, limit: int) -> dict[str, str]:
        rows = await self._all(
            f"""SELECT return_id, reason FROM return_reasons_returns WHERE org_id = %(org)s
                AND dataset_id = %(dataset)s AND {UNREAD} ORDER BY id LIMIT %(limit)s""",  # noqa: S608
            dataset=dataset_id, limit=limit,
        )
        return {r["return_id"]: r["reason"] for r in rows}

    async def finish_labelling(
        self, dataset_id: UUID, run: int, read: Sequence[str], causes: Mapping[str, str], problems: Sequence[str]
    ) -> int | None:
        if not await self._change(
            """UPDATE return_reasons_datasets SET labelling = false, label_problems = %(problems)s
               WHERE org_id = %(org)s AND id = %(id)s AND label_run = %(run)s AND labelling""",
            id=dataset_id, run=run, problems=list(problems),
        ):
            return None
        changed = await self._change(
            """UPDATE return_reasons_returns r SET cause = v.cause, source = 'ai'
               FROM unnest(%(ids)s::text[], %(causes)s::text[]) AS v (return_id, cause)
               WHERE r.org_id = %(org)s AND r.dataset_id = %(dataset)s AND r.return_id = v.return_id
                 AND r.cause = %(unknown)s AND r.source = 'rules'""",
            dataset=dataset_id, ids=list(causes), causes=list(causes.values()), unknown=UNKNOWN,
        )
        await self._change(
            """UPDATE return_reasons_returns SET ai_read = true WHERE org_id = %(org)s
               AND dataset_id = %(dataset)s AND return_id = ANY(%(ids)s)""",
            dataset=dataset_id, ids=list(read),
        )
        await self._change(
            "UPDATE return_reasons_datasets SET labelled = %(n)s WHERE org_id = %(org)s AND id = %(id)s",
            id=dataset_id, n=changed,
        )
        return changed

    async def fail_labelling(self, dataset_id: UUID, run: int, error: str) -> bool:
        return await self._change(
            """UPDATE return_reasons_datasets SET labelling = false, label_error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND label_run = %(run)s AND labelling""",
            id=dataset_id, run=run, error=error,
        ) > 0

    async def start_brief(self, dataset_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE return_reasons_datasets SET briefing = true, brief_run = brief_run + 1, brief_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND report IS NOT NULL AND NOT briefing RETURNING brief_run""",
            id=dataset_id,
        )
        return row["brief_run"] if row else None

    async def finish_brief(
        self, dataset_id: UUID, run: int, brief: Brief | None, report_run: int | None, error: str | None
    ) -> bool:
        new = ", brief = %(brief)s, brief_report_run = %(report_run)s" if brief else ""
        return await self._change(
            f"""UPDATE return_reasons_datasets SET briefing = false, brief_error = %(error)s{new}
                WHERE org_id = %(org)s AND id = %(id)s AND brief_run = %(run)s AND briefing""",  # noqa: S608
            id=dataset_id, run=run, brief=Jsonb(brief.model_dump()) if brief else None, report_run=report_run,
            error=error,
        ) > 0

    # Searches

    async def add_search(self, dataset_id: UUID, query: str, keep: int) -> UUID:
        await self._change(
            """DELETE FROM return_reasons_searches WHERE org_id = %(org)s AND id IN (
                   SELECT id FROM return_reasons_searches WHERE org_id = %(org)s AND dataset_id = %(dataset)s
                   ORDER BY id DESC OFFSET %(keep)s)""",
            dataset=dataset_id, keep=keep - 1,
        )
        return await self._new_id(
            """INSERT INTO return_reasons_searches (org_id, dataset_id, query)
               VALUES (%(org)s, %(dataset)s, %(query)s) RETURNING id""",
            dataset=dataset_id, query=query,
        )

    async def search(self, search_id: UUID) -> Search | None:
        row = await self._one(
            """SELECT id, dataset_id, query, status, notice, found, found_by FROM return_reasons_searches
               WHERE org_id = %(org)s AND id = %(id)s""",
            id=search_id,
        )
        if row is None:
            return None
        rows = await self._all(
            f"SELECT {RETURN} FROM return_reasons_returns WHERE org_id = %(org)s AND id = ANY(%(ids)s)",  # noqa: S608
            ids=row["found"],
        )
        saved = {r["id"]: _saved(r) for r in rows}
        results = [(saved[key], by) for key, by in zip(row["found"], row["found_by"], strict=True) if key in saved]
        return Search(row["id"], row["dataset_id"], row["query"], Status(row["status"]), row["notice"], results)

    async def finish_search(
        self, search_id: UUID, status: Status, results: Sequence[tuple[UUID, FoundBy]], notice: str | None
    ) -> bool:
        return await self._change(
            """UPDATE return_reasons_searches SET status = %(status)s, found = %(found)s::uuid[],
               found_by = %(found_by)s::text[], notice = %(notice)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=search_id, status=status.value, found=[key for key, _ in results],
            found_by=[by for _, by in results], notice=notice,
        ) > 0


def _with_status(row: Row) -> Row:
    return row | {"status": Status(row["status"])}


def _saved(row: Row) -> SavedReturn:
    item = Return(
        row["return_id"], row["sku"], row["product"], row["date"], row["reason"], row["quantity"], row["refund"],
        row["unit_cost"], row["shipping_cost"], row["handling_cost"], row["resaleable"],
    )
    return SavedReturn(row["id"], item, row["cause"], row["also"], Source(row["source"]), row["labelled_by"])


@dataclass(frozen=True)
class ReturnSession:
    store: PostgresReturns
    jobs: PostgresJobs


class PostgresReturnUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[ReturnSession]:
        async with self._database.transaction(org_id) as connection:
            yield ReturnSession(PostgresReturns(connection, org_id), PostgresJobs(connection))
