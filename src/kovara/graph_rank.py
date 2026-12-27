"""Spreads search relevance along links: personalized PageRank over the notes near the matches."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping

Neighbours = Mapping[str, Mapping[str, float]]

_DAMPING = 0.5  # as in HippoRAG 2 (arXiv 2502.14802): each step passes on half of the relevance
_STEPS = 4  # what is left after four steps is at most 1/16 of the original relevance
_NEGLIGIBLE = 0.005


def spread_relevance(
    seeds: Mapping[str, float], neighbours: Callable[[Iterable[str]], Neighbours]
) -> dict[str, float]:
    """Return the relevance each node receives from the ``seeds`` through links.

    ``neighbours`` returns the weighted, undirected links of the given nodes. It is only asked about
    nodes the walk reaches, so the cost depends on the matches and not on the size of the vault.

    A link counts for ``weight / sqrt(links of one end * links of the other end)``. Plain PageRank
    divides by one end only, which favours notes that link to everything.
    """
    links: dict[str, Mapping[str, float]] = {}
    strength: dict[str, float] = {}

    def load(nodes: Iterable[str]) -> None:
        if missing := [n for n in nodes if n not in links]:
            found = neighbours(missing)
            links.update({n: found.get(n, {}) for n in missing})
            # At least 1, so that a weak link stays weak when it is the only one
            strength.update({n: max(1.0, sum(links[n].values())) for n in missing})

    received: dict[str, float] = {}
    current = {n: r for n, r in seeds.items() if r > _NEGLIGIBLE}
    for _ in range(_STEPS):
        load(current)
        load({other for node in current for other in links[node]})
        following: dict[str, float] = {}
        for node, relevance in current.items():
            for other, weight in links[node].items():
                both_ends = strength[node] * strength[other]
                passed = _DAMPING * relevance * weight / math.sqrt(both_ends)
                following[other] = following.get(other, 0.0) + passed
        for node, relevance in following.items():
            received[node] = received.get(node, 0.0) + relevance
        current = {n: r for n, r in following.items() if r > _NEGLIGIBLE}
        if not current:
            break
    return received

