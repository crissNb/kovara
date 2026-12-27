"""Measure Kovara with many notes, in a throwaway vault.

    uv run python -m evals.scale [--notes 2000]

The targets are what one agent call may cost before it feels slow. Times depend on the computer, so
the test suite checks what is read and queried instead (tests/test_scaling.py).
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.mcp_server import create_mcp_server
from kovara.models import Relation
from kovara.vault import Vault

# Milliseconds for 2,000 notes on a laptop, with room to spare
TARGETS = {
    "first index": 6_000,
    "nothing changed": 60,
    "one note changed": 200,
    "search": 150,
    "search with filters": 150,
    "read a note": 100,
    "relations": 60,
    "whole graph": 300,
    "lint": 4_000,
}

SYLLABLES = ("ka", "lo", "mi", "ra", "te", "su", "no", "ve", "di", "pa", "gor", "lin", "tas", "mur")


def fill(vault: Vault, count: int, rng: random.Random) -> list[str]:
    """Write notes whose words are spread like in real text: few common ones, many rare ones."""
    words = ["".join(rng.choices(SYLLABLES, k=rng.randint(2, 4))) for _ in range(4000)]
    weights = [1 / (rank + 10) for rank in range(len(words))]
    paths = [f"area{i % 40:02}/topic{i % 7}/note{i:05}.md" for i in range(count)]
    for i, path in enumerate(paths):
        parts = [" ".join(rng.choices(words, weights, k=50)) for _ in range(5)]
        inline, related = rng.sample(paths, 2)
        vault.create(
            path,
            title=" ".join(rng.choices(words, k=3)),
            summary=" ".join(parts[0].split()[:12]),
            body="\n\n".join(f"## {part[:20]}\n\n{part}" for part in parts)
            + f"\n\nSee [[{inline.removesuffix('.md')}]] and marker{i:05}.",
            tags=rng.sample(words[:60], 2),
            relations=[Relation(target=related, type="related")],
        )
    return paths


def _measure(run: Callable[[], object], repeat: int = 1) -> tuple[float, float]:
    """Median and 95th percentile in milliseconds."""
    times = []
    for _ in range(repeat):
        started = time.perf_counter()
        run()
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    return statistics.median(times), times[int(len(times) * 0.95)]


def measure(home: Path, count: int, seed: int = 7) -> dict[str, tuple[float, float]]:
    rng = random.Random(seed)
    config = KovaraConfig.load(home=home)
    vault = Vault(config)
    paths = fill(vault, count, rng)
    index = SearchIndex(vault)
    graph = KnowledgeGraph(index)
    found = {"first index": _measure(index.sync), "nothing changed": _measure(index.sync, 20)}

    def change_one() -> None:
        vault.update(rng.choice(paths), append=f"Changed {rng.random()}.")
        index.sync()

    server = create_mcp_server(config)
    words = [vault.read(path).title.split() for path in rng.choices(paths, k=50)]

    def ask(tool: str, make: Callable[[], dict[str, object]]) -> Callable[[], object]:
        return lambda: loop.run_until_complete(server.call_tool(tool, make()))

    loop = asyncio.new_event_loop()
    try:
        search = ask("search_kb", lambda: {"query": " ".join(rng.choice(words))})
        filtered = ask(
            "search_kb", lambda: {"query": rng.choice(words)[0], "directory": f"area{rng.randrange(40):02}"}
        )
        read = ask("read_kb", lambda: {"path": rng.choice(paths)})
        search()  # the first call loads the modules
        found["one note changed"] = _measure(change_one, 20)
        found["search"] = _measure(search, 50)
        found["search with filters"] = _measure(filtered, 50)
        found["read a note"] = _measure(read, 50)
    finally:
        loop.close()
    found["relations"] = _measure(lambda: graph.relations_for(rng.choice(paths), depth=2), 20)
    found["whole graph"] = _measure(lambda: graph.build_graph(flatten=True), 3)
    found["lint"] = _measure(VaultLinter(vault).run)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", type=int, default=2000)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        found = measure(Path(folder), args.notes)
        size = sum(f.stat().st_size for f in Path(folder).glob("*.sqlite*")) / 1e6
    print(f"{args.notes} notes, index {size:.1f} MB\n{'':22}{'median':>10}{'p95':>10}{'target':>10}")
    slow = []
    for name, (median, p95) in found.items():
        target = TARGETS[name]
        mark = "" if p95 <= target else "  slow"
        slow += [name] if mark else []
        print(f"{name:22}{median:8.1f}ms{p95:8.1f}ms{target:8}ms{mark}")
    return 1 if slow else 0


if __name__ == "__main__":
    sys.exit(main())
