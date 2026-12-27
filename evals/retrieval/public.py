"""Measure search on a public dataset in the BEIR format, with and without the reranker.

    curl -LO https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip
    uv run --extra embeddings python -m evals.retrieval.public path/to/scifact --queries 100

The synthetic vault of evals.retrieval.run is too small to tell good rerankers from bad ones.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from kovara.config import KovaraConfig, RerankerConfig
from kovara.index import SearchIndex
from kovara.vault import Vault


def _lines(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def _ndcg(found: list[str], relevant: dict[str, int]) -> float:
    ideal = sorted(relevant.values(), reverse=True)[:10]
    gain = sum(relevant.get(d, 0) / math.log2(i + 1) for i, d in enumerate(found[:10], 1))
    return gain / sum(r / math.log2(i + 1) for i, r in enumerate(ideal, 1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--model", default=RerankerConfig().model)
    args = parser.parse_args()

    relevant: dict[str, dict[str, int]] = defaultdict(dict)
    with (args.dataset / "qrels" / "test.tsv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file, delimiter="\t"):
            if int(row["score"]) > 0:
                relevant[row["query-id"]][row["corpus-id"]] = int(row["score"])
    texts = {q["_id"]: q["text"] for q in _lines(args.dataset / "queries.jsonl")}
    chosen = random.Random(1).sample(sorted(relevant), min(args.queries, len(relevant)))

    with tempfile.TemporaryDirectory() as home:
        config = KovaraConfig.load(home=home)
        config.reranker = RerankerConfig(provider="fastembed", model=args.model)
        vault = Vault(config)
        vault.ensure_root()
        for doc in _lines(args.dataset / "corpus.jsonl"):
            title = json.dumps(doc["title"] or doc["_id"])
            note = f"---\ntitle: {title}\n---\n{doc['text']}\n"
            (vault.root / f"{doc['_id']}.md").write_text(note, encoding="utf-8")
        index = SearchIndex(vault)
        index.sync()
        for rerank in (False, True):
            scores, times = [], []
            for query in chosen:
                start = time.perf_counter()
                hits = index.search(texts[query], limit=10, rerank=rerank)
                times.append(time.perf_counter() - start)
                scores.append(_ndcg([h.path.removesuffix(".md") for h in hits], relevant[query]))
            print(
                f"{'reranked' if rerank else 'plain':9} nDCG@10={statistics.mean(scores):.3f}"
                f"  median {statistics.median(times) * 1000:.0f} ms per query"
            )


if __name__ == "__main__":
    main()
