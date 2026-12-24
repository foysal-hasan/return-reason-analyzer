"""Finds notes by words and by meaning. The two rankings are merged by rank."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Hashable, Mapping, Sequence
from typing import Literal

from .themes import tokens

MIN_SIMILARITY = 0.6  # cosine similarity below this counts as unrelated
RRF = 60
RESULTS = 20

type FoundBy = Literal["both", "words", "meaning"]


def search_notes[K: Hashable](query: str, notes: Mapping[K, str], meaning: Sequence[K]) -> list[tuple[K, FoundBy]]:
    """`meaning` holds the notes that are close in meaning, best first."""
    wanted = set(tokens(query))
    shared = {key: found for key, note in notes.items() if (found := wanted & set(tokens(note)))}
    frequency = Counter(word for found in shared.values() for word in found)
    scores = {
        key: sum(math.log(1 + len(notes) / frequency[word]) for word in sorted(found)) for key, found in shared.items()
    }
    place = {key: number for number, key in enumerate(notes)}
    words = sorted(scores, key=lambda key: (-scores[key], place[key]))
    points: defaultdict[K, float] = defaultdict(float)
    for ranking in (words, meaning):
        for rank, key in enumerate(ranking):
            points[key] += 1 / (RRF + rank)
    best = sorted((key for key in points if key in place), key=lambda key: (-points[key], place[key]))[:RESULTS]
    close = set(meaning)

    def found_by(key: K) -> FoundBy:
        if key in scores:
            return "both" if key in close else "words"
        return "meaning"

    return [(key, found_by(key)) for key in best]
