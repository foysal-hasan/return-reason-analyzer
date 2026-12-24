import asyncio
from collections.abc import Sequence
from typing import Any

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.return_reason_analyzer.application import datasets
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/return-reason-analyzer"
CSV = b"""return_id,sku,product,refund,unit_cost,shipping_cost,handling_cost,resaleable,reason
R/1,A,Mug,30,10,5,2,no,Arrived in pieces
R2,A,Mug,30,10,5,2,yes,Changed my mind
R3,B,Lamp,60,20,6,2,,It wobbles on the table
R4,B,Lamp,60,20,6,2,yes,Hmm
"""
LABELS = {"labels": [
    {"return_id": "R3", "cause": "defective", "quote": "wobbles"},
    {"return_id": "R4", "cause": "late", "quote": "came late"},
]}


async def add(client: httpx.AsyncClient, data: bytes = CSV, **form: str) -> dict[str, Any]:
    response = await client.post(f"{BASE}/datasets", files={"returns": ("r.csv", data, "text/csv")}, data=form)
    assert response.status_code == 202, response.text
    return response.json()


async def ready(world: World, client: httpx.AsyncClient) -> str:
    dataset_id = (await add(client))["id"]
    await world.work()
    return f"{BASE}/datasets/{dataset_id}"


async def notes(client: httpx.AsyncClient, url: str, **query: str) -> dict[str, dict[str, Any]]:
    return {r["return_id"]: r for r in (await client.get(f"{url}/returns", params=query)).json()}


async def retry_until_given_up(world: World) -> None:
    for _ in range(MAX_ATTEMPTS):
        await world.work()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")


async def test_from_file_to_report_and_corrected_cause(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    made = await add(client, name="May")
    assert (made["status"], made["report"], made["name"]) == ("working", None, "May")
    await world.work()
    url = f"{BASE}/datasets/{made['id']}"
    found = (await client.get(url)).json()
    assert (found["status"], found["meaning"], found["report"]["loss"]) == ("ready", "ready", "40.00")
    assert (found["report"]["unclassified"], found["report"]["incomplete_costs"]) == (2, 1)
    unclear = await notes(client, url, cause="unclassified")
    assert list(unclear) == ["R3", "R4"] and unclear["R3"]["loss"] == "8.00"
    change = {"expected": "unclassified", "cause": "defective"}
    changed = await client.patch(f"{BASE}/returns/{unclear['R3']['id']}", json=change)
    assert (changed.json()["source"], changed.json()["labelled_by"]) == ("person", "sam@example.com")
    during = (await client.get(url)).json()
    assert during["status"] == "working" and during["report"]["unclassified"] == 2
    await world.work()
    assert (await client.get(url)).json()["report"]["unclassified"] == 1
    assert list(await notes(client, url, cause="defective", sku="B")) == ["R3"]
    assert (await client.delete(url)).status_code == 204 and (await client.get(url)).status_code == 404


async def test_the_sample_and_its_sales(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    made = (await client.post(f"{BASE}/datasets/sample")).json()
    await world.work()
    report = (await client.get(f"{BASE}/datasets/{made['id']}")).json()["report"]
    assert report["loss"] == "2277.76" and report["hotspots"][0]["return_rate"] == 0.0276
    first = (await client.get(f"{BASE}/datasets/{made['id']}/returns?limit=100")).json()
    rest = (await client.get(f"{BASE}/datasets/{made['id']}/returns?after={first[-1]['id']}")).json()
    assert [r["return_id"] for r in first + rest] == [f"R{n:04}" for n in range(1, 139)]
    assert len((await client.get(f"{BASE}/causes")).json()) == 13


async def test_ai_labels_only_what_nobody_has_labelled(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    world.model.answers = [LABELS]
    started = await client.post(f"{url}/labels")
    assert started.status_code == 202 and started.json()["labelling"]
    assert (await client.post(f"{url}/labels")).status_code == 409
    await world.work()
    after = (await client.get(url)).json()
    assert (after["labelling"], after["labelled"], after["report"]["unclassified"]) == (False, 1, 1)
    assert "not in the note" in after["label_problems"][0] and "Changed my mind" not in world.model.prompts[0]
    assert (await notes(client, url))["R3"]["source"] == "ai"
    assert after["unread_notes"] == 0 and (await client.post(f"{url}/labels")).status_code == 409


async def test_a_persons_label_wins_over_a_running_ai(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    row = (await notes(client, url))["R3"]["id"]

    async def answer_late(schema: Any, **_: Any) -> Any:
        change = {"expected": "unclassified", "cause": "quality"}
        assert (await client.patch(f"{BASE}/returns/{row}", json=change)).status_code == 200
        return schema.model_validate(LABELS)

    await client.post(f"{url}/labels")
    monkeypatch.setattr(world.model, "structured", answer_late)
    await world.work()
    assert (await notes(client, url))["R3"]["cause"] == "quality"
    assert (await client.get(url)).json()["labelled"] == 0


async def test_a_brief_is_checked_and_marked_when_figures_change(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    world.model.answers = [{"sentences": ["The total loss is 40.", "You will save 900."]}]
    assert (await client.post(f"{url}/brief")).status_code == 202
    assert (await client.post(f"{url}/brief")).status_code == 409
    await world.work()
    found = (await client.get(url)).json()
    assert found["brief"]["sentences"] == ["The total loss is 40."] and "900" in found["brief"]["removed"][0]["why"]
    assert not found["brief_outdated"]
    row = (await notes(client, url))["R3"]["id"]
    await client.patch(f"{BASE}/returns/{row}", json={"expected": "unclassified", "cause": "late"})
    assert (await client.get(url)).json()["brief_outdated"]


async def test_without_ai_the_report_still_works(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    for answers, reason in (([], "not switched on"), ([Unavailable("The AI is busy.")] * 2, "busy")):
        world.model.answers = list(answers)
        await client.post(f"{url}/labels")
        await client.post(f"{url}/brief")
        await world.work()
        found = (await client.get(url)).json()
        assert reason in found["label_error"] and reason in found["brief_error"] and found["brief"] is None
        assert found["report"]["loss"] == "40.00" and found["unread_notes"] == 2


async def search(world: World, client: httpx.AsyncClient, url: str, query: str) -> dict[str, Any]:
    started = await client.post(f"{url}/searches", json={"query": query})
    assert started.status_code == 202, started.text
    await world.work()
    return (await client.get(f"{BASE}/searches/{started.json()['id']}")).json()


async def test_search_by_words_and_meaning(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    found = await search(world, client, url, "wobbles on the table")
    assert found["notice"] is None and [(r["return_id"], r["found_by"]) for r in found["results"]] == [("R3", "both")]
    assert (await search(world, client, url, "refrigerator"))["results"] == []

    async def broken(_: Any, texts: Sequence[str]) -> list[list[float]]:
        raise OSError("model file is missing")

    monkeypatch.setattr(type(world.services.embedder), "embed", broken)
    found = await search(world, client, url, "wobbles")
    assert "matching words" in found["notice"] and found["results"][0]["found_by"] == "words"
    other = (await add(client))["id"]
    await retry_until_given_up(world)
    assert (await client.get(f"{BASE}/datasets/{other}")).json()["meaning"] == "failed"
    found = await search(world, client, f"{BASE}/datasets/{other}", "wobbles")
    assert "could not be prepared" in found["notice"] and len(found["results"]) == 1


async def test_two_people_cannot_overwrite_each_others_cause(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    row = f"{BASE}/returns/{(await notes(client, url))['R3']['id']}"
    causes = ("late", "quality", "defective", "damaged")
    answers = await asyncio.gather(
        *(client.patch(row, json={"expected": "unclassified", "cause": c}) for c in causes)
    )
    assert sorted(r.status_code for r in answers) == [200, 409, 409, 409]
    await world.work()
    assert (await client.get(url)).json()["status"] == "ready"


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com", "A"), await world.sign_up("bob@example.com", "B")
    url = await ready(world, ann)
    row = f"{BASE}/returns/{(await notes(ann, url))['R3']['id']}"
    found = (await ann.post(f"{url}/searches", json={"query": "mug"})).json()["id"]
    attempts = [
        bob.get(url), bob.delete(url), bob.get(f"{url}/returns"), bob.post(f"{url}/labels"), bob.post(f"{url}/brief"),
        bob.post(f"{url}/searches", json={"query": "mug"}), bob.get(f"{BASE}/searches/{found}"),
        bob.patch(row, json={"expected": "unclassified", "cause": "late"}),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/datasets")).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    await client.post(f"{await ready(world, client)}/searches", json={"query": "mug"})
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    for org_id, expected in ((None, False), (org, True)):
        async with world.services.database.transaction(org_id) as db:
            for table in ("datasets", "returns", "searches"):
                row = await (await db.execute(f"SELECT count(*) AS n FROM return_reasons_{table}")).fetchone()
                assert bool(row["n"]) is expected, table


async def test_plan_limit_paging_and_bad_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    big = b"return_id,sku,reason\n" + b"".join(b"%d,A,x\n" % i for i in range(200))
    files = {"returns": ("r.csv", big, "text/csv")}
    answers = await asyncio.gather(*(client.post(f"{BASE}/datasets", files=files) for _ in range(4)))
    assert sorted(r.status_code for r in answers) == [202, 202, 402, 402]
    first = (await client.get(f"{BASE}/datasets?limit=1")).json()
    second = (await client.get(f"{BASE}/datasets?limit=1&before={first[0]['id']}")).json()
    assert first[0]["id"] > second[0]["id"]
    url = f"{BASE}/datasets/{first[0]['id']}"
    for early in ("labels", "brief"):
        assert (await client.post(f"{url}/{early}")).status_code == 409
    assert (await client.post(f"{url}/searches", json={"query": "x"})).status_code == 409
    [row] = (await client.get(f"{url}/returns?limit=1")).json()
    body = {"expected": "unclassified", "cause": "late"}
    assert (await client.patch(f"{BASE}/returns/{row['id']}", json=body)).status_code == 409
    assert (await client.patch(f"{BASE}/returns/{row['id']}", json=body | {"cause": "nope"})).status_code == 422
    for data in (b"a,b\n1,2", b"\xff\xfe\x00"):
        response = await client.post(f"{BASE}/datasets", files={"returns": ("r.csv", data, "text/csv")})
        assert response.status_code == 422
    for query in ("", "  ", "x" * 201, "a\x00"):
        assert (await client.post(f"{url}/searches", json={"query": query})).status_code == 422


async def test_a_job_that_keeps_failing_is_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ready(world, client)
    world.model.answers = [RuntimeError("bug")] * (2 * MAX_ATTEMPTS)
    await client.post(f"{url}/labels")
    await client.post(f"{url}/brief")

    def broken(*_: Any) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(datasets, "build_report", broken)
    row = (await notes(client, url))["R2"]["id"]
    await client.patch(f"{BASE}/returns/{row}", json={"expected": "changed_mind", "cause": "late"})
    await retry_until_given_up(world)
    found = (await client.get(url)).json()
    assert found["status"] == "failed" and "app failed" in found["error"] and found["report"]["loss"] == "40.00"
    assert not found["labelling"] and not found["briefing"]
    assert "app failed" in found["label_error"] and "app failed" in found["brief_error"]
