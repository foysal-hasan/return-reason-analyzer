"""Words of a note, and groups of notes that share them."""

from __future__ import annotations

import heapq
import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

STOP = set(
    """a an and are as at be been but by for from had has have he her him his i i'm if in into is it it's its
    just me my of on or our out she so than that the their them then there these they this to too very was we were when
    which will with would you your really quite bit got get item product return returning returned""".split()
)
WORD = re.compile(r"[a-z][a-z']+")
SUFFIX = re.compile(r"(?:ing|ed|es|s)$")
SIMILAR = 0.28  # cosine similarity needed to join a group
MAX_NOTES, MAX_WORDS = 1000, 60  # Longer input is cut, so one shop cannot keep the worker busy.


@dataclass(frozen=True)
class Theme:
    terms: list[str]
    count: int
    example: str


@dataclass
class _Group:
    example: str
    first_id: str
    count: int = 0
    total: defaultdict[str, float] = field(default_factory=lambda: defaultdict(float))
    square: float = 0.0  # squared length of `total`


def tokens(text: str) -> list[str]:
    words = WORD.findall(text.lower().replace("\u2019", "'"))
    return [SUFFIX.sub("", w) if len(w) > 5 else w for w in words if w not in STOP]


def group_notes(notes: Sequence[tuple[str, str]]) -> list[Theme]:
    """Groups (id, text) pairs by TF-IDF similarity to the sum of each growing group. Largest first."""
    counted = [(key, text, Counter(tokens(text)[:MAX_WORDS])) for key, text in notes[:MAX_NOTES]]
    frequency = Counter(term for _, _, counts in counted for term in counts)
    groups: list[_Group] = []
    holders: defaultdict[str, set[int]] = defaultdict(set)  # groups that contain a term
    # The longest notes come first, so the order of the file does not matter.
    for key, text, counts in sorted(counted, key=lambda c: (-len(c[2]), c[0])):
        if not counts:
            continue
        vector = _unit({t: (1 + math.log(n)) * math.log(1 + len(counted) / frequency[t]) for t, n in counts.items()})
        shared: defaultdict[int, float] = defaultdict(float)
        for term, weight in vector.items():
            for number in holders[term]:
                shared[number] += weight * groups[number].total[term]
        best, best_score = len(groups), SIMILAR
        for number in sorted(shared):
            score = shared[number] / math.sqrt(groups[number].square)
            if score >= best_score:
                best, best_score = number, score
        if best == len(groups):
            groups.append(_Group(text, key))
        group = groups[best]
        group.count += 1
        group.square += 1 + 2 * shared.get(best, 0.0)
        for term, weight in vector.items():
            group.total[term] += weight
            holders[term].add(best)
    groups.sort(key=lambda g: (-g.count, g.first_id))
    return [Theme(heapq.nlargest(3, g.total, key=lambda t: g.total[t]), g.count, g.example) for g in groups]


def _unit(vector: dict[str, float]) -> dict[str, float]:
    length = math.sqrt(sum(v * v for v in vector.values()))
    return {term: v / length for term, v in vector.items()}
