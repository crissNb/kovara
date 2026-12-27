"""Measure retrieval quality on the synthetic vault.

    uv run python -m evals.retrieval.run                          # keyword search only
    uv run --extra embeddings python -m evals.retrieval.run --embeddings fastembed --rerank
"""

from __future__ import annotations

import argparse
import statistics
import tempfile
from collections import defaultdict
from pathlib import Path

from evals.retrieval.corpus import APP, DEV, NOTES, TEST, Query
from kovara.config import EmbeddingConfig, KovaraConfig, RerankerConfig
from kovara.index import SearchIndex
from kovara.models import Origin, Relation, SearchHit, WorkspaceIdentity
from kovara.vault import Vault

WORKSPACE = WorkspaceIdentity(cwd="/work/shop", git_root="/work/shop", repo=APP, project_name="shop")


def build_index(
    home: Path, embeddings: EmbeddingConfig | None = None, reranker: RerankerConfig | None = None
) -> SearchIndex:
    config = KovaraConfig.load(home=home)
    config.embeddings = embeddings or EmbeddingConfig()
    config.reranker = reranker or RerankerConfig()
    vault = Vault(config)
    for note in NOTES:
        vault.create(
            note.path,
            title=note.title,
            summary=note.summary,
            body=f"# {note.title}\n\n{note.body}",
            tags=list(note.tags),
            scope="project" if note.repo else "global",
            origin=Origin(repo=note.repo) if note.repo else None,
            relations=[Relation(target=t, type=kind) for kind, t in note.relations],
        )
    return SearchIndex(vault, config)


def score(query: Query, hits: list[SearchHit]) -> dict[str, float]:
    if not query.relevant:
        return {"noise": len(hits)}
    ranks = [i for i, h in enumerate(hits, 1) if h.path in query.relevant]
    result = {
        "mrr": 1 / ranks[0] if ranks else 0.0,
        "top1": float(bool(ranks) and ranks[0] == 1),
        "recall@3": float(bool(ranks) and ranks[0] <= 3),
        "extra": sum(h.path not in query.relevant + query.linked for h in hits),
    }
    if query.linked:
        found = {h.path for h in hits[:5]}
        result["linked"] = sum(path in found for path in query.linked) / len(query.linked)
    if query.section and ranks:
        breadcrumb = hits[ranks[0] - 1].section_breadcrumb or ""
        result["section"] = float(breadcrumb.endswith(query.section))
    return result


def evaluate(index: SearchIndex, queries: tuple[Query, ...], *, verbose: bool = False) -> dict:
    totals: dict[str, list[float]] = defaultdict(list)
    by_kind: dict[str, list[float]] = defaultdict(list)
    for query in queries:
        hits = index.search(query.text, workspace=WORKSPACE, limit=8, directory=query.directory)
        result = score(query, hits)
        for name, value in result.items():
            totals[name].append(value)
        if "mrr" in result:
            by_kind[query.kind].append(result["mrr"])
        if "index.md" in {h.path for h in hits}:
            totals["index_note"].append(1)
        if verbose and (result.get("top1") == 0 or result.get("noise")):
            print(f"  [{query.kind}] {query.text!r} -> {[(h.path, h.score) for h in hits[:4]]}")
    summary = {name: round(statistics.mean(values), 3) for name, values in totals.items()}
    summary["index_note"] = len(totals["index_note"])  # times the links-only note was returned
    summary["by_kind"] = {k: round(statistics.mean(v), 2) for k, v in by_kind.items()}
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embeddings", choices=("none", "ollama", "fastembed"), default="none")
    parser.add_argument("--model", default="nomic-embed-text")
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    config = EmbeddingConfig(provider=args.embeddings, model=args.model)
    with tempfile.TemporaryDirectory() as tmp:
        index = build_index(
            Path(tmp), config, RerankerConfig(provider="fastembed" if args.rerank else "none")
        )
        for name, queries in (("dev", DEV), ("test", TEST)):
            print(name, evaluate(index, queries, verbose=args.verbose))


if __name__ == "__main__":
    main()
