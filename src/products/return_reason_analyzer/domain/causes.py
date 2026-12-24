"""Labels a return note with a cause, using word patterns."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

UNKNOWN = "unclassified"
NEGATED = re.compile(r"\b(?:not|no|wasn'?t|isn'?t|never|nothing)\s+(?:\w+\s+)?$", re.I)
NEGATION_WINDOW = 60  # characters before a match that can hold its negation


@dataclass(frozen=True)
class Cause:
    id: str
    label: str
    owner: str | None
    fixes: Sequence[str]
    patterns: Sequence[re.Pattern[str]] = ()


UNCLEAR = Cause(UNKNOWN, "Not classified", None, ["Read these notes and give each one a cause."])


class CauseBook:
    """Causes in priority order: when two match equally often, the first one counts."""

    def __init__(self, causes: Iterable[Mapping[str, Any]]):
        self.known = [
            Cause(c["id"], c["label"], c["owner"], c["fixes"], [re.compile(p, re.I) for p in c["patterns"]])
            for c in causes
        ]
        self._by_id = {c.id: c for c in [*self.known, UNCLEAR]}

    @property
    def all(self) -> list[Cause]:
        return list(self._by_id.values())

    def __contains__(self, cause_id: str) -> bool:
        return cause_id in self._by_id

    def __getitem__(self, cause_id: str) -> Cause:
        return self._by_id[cause_id]

    def classify(self, note: str) -> tuple[str, list[str]]:
        """The main cause, and any other causes the note also mentions."""
        text = note.replace("\u2019", "'")
        hits = {c.id: sum(_affirmed(p, text) for p in c.patterns) for c in self.known}
        ranked = sorted((c for c, n in hits.items() if n), key=lambda c: -hits[c])
        return (ranked[0], ranked[1:]) if ranked else (UNKNOWN, [])


def _affirmed(pattern: re.Pattern[str], text: str) -> bool:
    return any(
        not NEGATED.search(text[max(0, m.start() - NEGATION_WINDOW) : m.start()]) for m in pattern.finditer(text)
    )
