import random
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from foundation.domain.errors import InvalidInput
from products.return_reason_analyzer.domain import intake
from products.return_reason_analyzer.domain.ai import Draft, Labels, brief_prompt, check_brief, check_labels
from products.return_reason_analyzer.domain.causes import UNKNOWN
from products.return_reason_analyzer.domain.intake import read_returns, read_sales
from products.return_reason_analyzer.domain.report import build_report, chance_of, find_hotspots
from products.return_reason_analyzer.domain.returns import Return
from products.return_reason_analyzer.domain.searching import search_notes
from products.return_reason_analyzer.domain.themes import group_notes
from products.return_reason_analyzer.module import DATA, load_causes

BOOK = load_causes()
CSV = b"""return_id,sku,product,refund,unit_cost,shipping_cost,handling_cost,resaleable,reason
R1,A,Mug,30,10,5,2,no,Arrived in pieces
R2,A,Mug,30,10,5,2,yes,Changed my mind
R3,B,Lamp,60,20,6,2,,It wobbles on the table
"""


@pytest.mark.parametrize(("note", "cause"), [
    ("Runs small across the shoulders", "too_small"), ("Doesn't turn on", "defective"),
    ("Colour is much darker than the photos", "colour_differs"), ("sent me the wrong one", "wrong_item"),
    ("Not as described", "not_as_described"), ("Doesn’t work", "defective"), ("", UNKNOWN), ("hmm", UNKNOWN),
    ("Not damaged, I changed my mind", "changed_mind"), ("Outer box not damaged but the mug was damaged", "damaged"),
])
def test_classify(note: str, cause: str) -> None:
    assert BOOK.classify(note)[0] == cause


@pytest.mark.parametrize(("note", "cause"), [
    ("Delivery took too long", "late"), ("Took way too long to arrive", "late"), ("Arrived three weeks late", "late"),
    ("The sleeves are way too long", "too_large"), ("Too long for me", "too_large"),
])
def test_too_long_is_about_time_or_about_size(note: str, cause: str) -> None:
    assert BOOK.classify(note)[0] == cause


def test_most_labelled_notes_get_their_cause_and_few_a_wrong_one() -> None:
    lines = (Path(__file__).parent.parent / "return_notes.tsv").read_text().splitlines()
    results = [(BOOK.classify(note)[0], cause) for cause, note in (line.split("\t") for line in lines)]
    right = sum(found == cause for found, cause in results)
    wrong = sum(found not in (cause, UNKNOWN) for found, cause in results)
    print(f"{right} right, {wrong} wrong, {len(results) - right - wrong} left unclassified, of {len(results)}")
    assert right >= 62 and wrong <= 1


def test_a_note_can_mention_two_causes() -> None:
    main, also = BOOK.classify("Too small and it arrived too late")
    assert {main, *also} == {"too_small", "late"}


def test_loss_leaves_out_the_refund_and_reports_missing_costs() -> None:
    rows = read_returns(CSV)
    assert [(r.loss, r.cost_complete) for r in rows] == [(17, True), (7, True), (8, False)]


@pytest.mark.parametrize(("data", "reason"), [
    (b"return_id,sku\n1,A\n", "reason"),
    (b"return_id;sku;reason\n1;A;x\n", "semicolons"),
    (b"return_id,sku,reason\n", "no rows"),
    (b"return_id,sku,reason\n1,A,x\n1,A,y\n", "unique"),
    (b"return_id,sku,reason\n1,,x\n", "empty"),
    (b"return_id,sku,reason,refund\n1,A,x,abc\n", "not a number"),
    (b'return_id,sku,reason,refund\n1,A,x,"12,50"\n', "not a number"),
    (b"return_id,sku,reason,refund\n1,A,x,-5\n", "not a number"),
    (b"return_id,sku,reason,refund\n1,A,x,99999999999\n", "too large"),
    (b"return_id,sku,reason,resaleable\n1,A,x,maybe\n", "resaleable"),
    (b"return_id,sku,reason\n1,A,\x00\n", "plain text"),
    (b"return_id,sku,reason\n1,A," + b"x" * 5001, "longer"),
    (b"return_id,sku,reason\n1," + b"x" * 201 + b",y", "longer"),
    (b"\xff\xfe\x00", "UTF-8"),
])
def test_bad_files(data: bytes, reason: str) -> None:
    with pytest.raises(InvalidInput, match=reason):
        read_returns(data)


def test_files_are_read_leniently_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    data = '\ufeffReturn ID,SKU,Reason,Unit Cost\n1,A,"two\nlines","$1,200.50"\n,,,\n'.encode()
    [row] = read_returns(data)
    assert (row.return_id, row.product, row.reason, row.unit_cost) == ("1", "A", "two\nlines", Decimal("1200.50"))
    assert read_sales(b"sku,units_sold\nA,10\nA,5\nB,\n") == {"A": 15, "B": 0}
    monkeypatch.setattr(intake, "MAX_ROWS", 2)
    with pytest.raises(InvalidInput, match="more than 2 rows"):
        read_returns(CSV)


def test_similar_notes_form_themes() -> None:
    notes = [("1", "wobbles on the table"), ("2", "it wobbles on a flat table"), ("3", "daughter already owns one")]
    assert [(t.count, t.example) for t in group_notes(notes)] == [
        (2, "it wobbles on a flat table"), (1, "daughter already owns one")]
    assert group_notes([]) == [] and group_notes([("1", "the")]) == []


def row(number: int, sku: str, cause: str, when: str = "") -> tuple[Return, str]:
    one = Decimal(1)
    return Return(str(number), sku, sku, when, "x", one, one, one, one, Decimal(0), True), cause


def test_a_hotspot_needs_evidence_and_something_to_compare_with() -> None:
    rows = [row(i, "A", "damaged") for i in range(8)] + [row(100 + i, "B", "late") for i in range(8)]
    spots = find_hotspots(rows, {"A": Decimal(80)}, BOOK)
    assert {(s.sku, s.cause) for s in spots} == {("A", "damaged"), ("B", "late")}
    assert next(s for s in spots if s.sku == "A").return_rate == 0.1
    few = [row(i, "A", "damaged") for i in range(3)] + [row(100 + i, "B", "late") for i in range(3)]
    assert find_hotspots(few, {}, BOOK) == []
    assert find_hotspots(rows[:8], {}, BOOK) == [] and chance_of(0, 5, 5, 10) == pytest.approx(1)


def test_chance_alone_makes_no_hotspots() -> None:
    dice, causes = random.Random(1), [c.id for c in BOOK.known]
    rows = [row(i, f"S{dice.randrange(100)}", dice.choice(causes[:6])) for i in range(3000)]
    assert find_hotspots(rows, {}, BOOK) == []


def test_the_sample_report() -> None:
    rows = read_returns((DATA / "sample_returns.csv").read_bytes())
    sales = read_sales((DATA / "sample_sales.csv").read_bytes())
    report = build_report([(r, BOOK.classify(r.reason)[0]) for r in rows], sales, BOOK)
    assert (report.returns, report.loss, report.refunds) == (138, Decimal("2277.76"), Decimal("9914.00"))
    assert (report.first_date, report.last_date) == (date(2026, 9, 1), date(2026, 11, 29))
    assert [(c.id, c.count) for c in report.causes[:3]] == [("defective", 20), ("damaged", 21), ("too_small", 27)]
    top = report.hotspots[0]
    assert (top.product, top.count, top.of, top.cost, top.return_rate) == (
        "Stoneware Mug Set", 16, 21, Decimal("336.70"), 0.0276)


def test_the_period_uses_only_dates_that_are_clear() -> None:
    rows = [row(1, "A", "late", "9/1/2026"), row(2, "A", "late", "2026-11-02 10:00"), row(3, "A", "late", "2026-10-05")]
    report = build_report(rows, {}, BOOK)
    assert (report.first_date, report.last_date) == (date(2026, 10, 5), date(2026, 11, 2))


def test_ai_labels_are_checked() -> None:
    notes = {r.return_id: r.reason for r in read_returns(CSV)}
    answer = Labels.model_validate({"labels": [
        {"return_id": "R3", "cause": "defective", "quote": "Wobbles on  the table"},
        {"return_id": "R1", "cause": "damaged", "quote": "glass everywhere"},
        {"return_id": "R2", "cause": "made_up", "quote": "Changed"},
        {"return_id": "R2", "cause": UNKNOWN, "quote": ""},
        {"return_id": "R9", "cause": "late", "quote": "late"},
    ]})
    accepted, rejected = check_labels(answer, notes, BOOK)
    assert accepted == {"R3": "defective"} and len(rejected) == 3


def test_a_brief_cannot_contain_invented_numbers() -> None:
    rows = [(r, BOOK.classify(r.reason)[0]) for r in read_returns(CSV)]
    prompt = brief_prompt(build_report(rows, {}, BOOK))
    brief = check_brief(Draft(sentences=["Damage cost 17.", "Fixing it saves 4,500 a year.", " "]), prompt)
    assert brief.sentences == ["Damage cost 17."] and "4500" in brief.removed[0].why


def test_search_merges_words_and_meaning() -> None:
    notes = {1: "It wobbles on the table", 2: "Changed my mind", 3: "Rocks from side to side"}
    assert search_notes("wobbles", notes, [3, 1]) == [(1, "both"), (3, "meaning")]
    assert search_notes("wobbles", notes, []) == [(1, "words")]
    assert search_notes("the", notes, []) == []
