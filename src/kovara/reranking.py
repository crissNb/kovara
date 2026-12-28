"""Optional second look at the best matches with a cross-encoder.

It reads the query together with each passage, which finds better answers than comparing words or
vectors, but is far too slow for all notes.
"""

from __future__ import annotations

import math

from kovara.config import RerankerConfig
from kovara.local_models import LocalModel

RERANKED = 20  # more candidates cost time and can make results worse: arxiv.org/abs/2411.11767
PASSAGE_WORDS = 100


def blend(rank: int, relevance: float, answer: float) -> float:
    """Combine the relevance found by the search with how well the passage answers the query.

    The higher the rank, the less the reranker counts: small ones misjudge identifiers and
    keywords. The weights are those of https://github.com/tobi/qmd, but applied to the relevance
    instead of 1/rank, which can never correct the first result. On 623 queries of SciFact and
    NFCorpus this gained the most (nDCG@10 +0.026 and +0.016, see evals/retrieval/public.py).
    """
    trust_in_search = 0.75 if rank <= 3 else 0.6 if rank <= 10 else 0.4
    return trust_in_search * relevance + (1 - trust_in_search) * answer


class Reranker:
    def __init__(self, model: str, cache_dir: str | None = None) -> None:
        self.model = model
        self.cache_dir = cache_dir

        def load():
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            kwargs = {"model_name": model}
            if cache_dir:
                kwargs["cache_dir"] = cache_dir
            return TextCrossEncoder(**kwargs)

        self._model = LocalModel("reranker", load)

    def relevances(self, query: str, passages: list[str]) -> list[float] | None:
        """How well each passage answers the query, from 0 to 1."""
        short = [" ".join(p.split()[:PASSAGE_WORDS]) for p in passages]
        logits = self._model.run(lambda model: list(model.rerank(query, short)))
        return None if logits is None else [1 / (1 + math.exp(-max(x, -50.0))) for x in logits]


def build_reranker(config: RerankerConfig) -> Reranker | None:
    if config.provider != "fastembed":
        return None
    cache_dir = str(config.cache_dir) if config.cache_dir else None
    return Reranker(config.model, cache_dir=cache_dir)
