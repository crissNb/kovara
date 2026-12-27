"""Optional pluggable local vector embeddings (Ollama HTTP API or fastembed ONNX)."""

from __future__ import annotations

import contextlib
import functools
import math
import sys
import threading
import time
from array import array
from collections.abc import Sequence
from operator import mul
from typing import Any, Protocol

from kovara.config import EmbeddingConfig


class EmbeddingProvider(Protocol):
    """Minimal protocol for text embedding backends."""

    @property
    def model_id(self) -> str: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None: ...

    def embed_query(self, text: str) -> list[float] | None: ...


_OFFLINE_SECONDS = 60.0

_SEARCH_PROMPT = "Represent this sentence for searching relevant passages: "
# (model name prefix, query prompt, document prompt), as given in each model card. Neither Ollama
# nor fastembed adds these.
_PROMPTS = (
    ("nomic-embed-text", "search_query: ", "search_document: "),
    ("bge-m3", "", ""),
    ("bge-", _SEARCH_PROMPT, ""),
    ("mxbai-embed-large", _SEARCH_PROMPT, ""),
    ("snowflake-arctic-embed2", "query: ", ""),
    ("snowflake-arctic-embed-l-v2", "query: ", ""),
    ("snowflake-arctic-embed-m-v2", "query: ", ""),
    ("snowflake-arctic-embed", _SEARCH_PROMPT, ""),
    ("e5-", "query: ", "passage: "),
    ("multilingual-e5-", "query: ", "passage: "),
    ("embeddinggemma", "task: search result | query: ", "title: none | text: "),
    (
        "qwen3-embedding",
        "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:",
        "",
    ),
)


def prompts_for(model: str) -> tuple[str, str]:
    """Return the (query, document) prompts a model was trained with."""
    name = model.lower().rsplit("/", 1)[-1]
    return next(((q, d) for prefix, q, d in _PROMPTS if name.startswith(prefix)), ("", ""))


class _PromptedProvider:
    """Adds model-specific prompts; subclasses embed the final texts."""

    kind: str
    model: str

    @property
    def model_id(self) -> str:
        # Vectors made without a document prompt are not comparable, so they get another id
        suffix = "+prompt" if prompts_for(self.model)[1] else ""
        return f"{self.kind}:{self.model}{suffix}"

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        prompt = prompts_for(self.model)[1]
        return self._embed([prompt + t for t in texts], timeout=60.0) if texts else []

    def embed_query(self, text: str) -> list[float] | None:
        vectors = self._embed([prompts_for(self.model)[0] + text], timeout=4.0)
        return vectors[0] if vectors else None

    def _embed(self, texts: list[str], timeout: float) -> list[list[float]] | None:
        raise NotImplementedError


class NullEmbeddingProvider:
    """Default no-op provider when hybrid embeddings are disabled."""

    @property
    def model_id(self) -> str:
        return "none"

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return None

    def embed_query(self, text: str) -> list[float] | None:
        return None


class OllamaEmbeddingProvider(_PromptedProvider):
    """Local Ollama embedding backend with graceful degradation if unreachable."""

    kind = "ollama"

    def __init__(self, base_url: str, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._retry_at = 0.0

    def _embed(self, texts: list[str], timeout: float) -> list[list[float]] | None:
        import httpx  # slow to import, and most installations have embeddings turned off

        if time.monotonic() < self._retry_at:
            return None
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=2.0)) as client:
                resp = client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": texts},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    embeddings = data.get("embeddings")
                    if isinstance(embeddings, list) and len(embeddings) == len(texts):
                        return [[float(v) for v in vec] for vec in embeddings]

                # Fallback for older Ollama servers supporting /api/embeddings
                results: list[list[float]] = []
                for text in texts:
                    r2 = client.post(
                        f"{self.base_url}/api/embeddings",
                        json={"model": self.model, "prompt": text},
                    )
                    if r2.status_code != 200:
                        return None
                    vec = r2.json().get("embedding")
                    if not isinstance(vec, list):
                        return None
                    results.append([float(v) for v in vec])
                return results
        except (httpx.ConnectError, httpx.ConnectTimeout):
            self._retry_at = time.monotonic() + _OFFLINE_SECONDS  # else every search waits for it
            return None
        except (httpx.HTTPError, ValueError, KeyError):
            return None


class FastEmbedProvider(_PromptedProvider):
    """Optional local ONNX embedding backend via the ``fastembed`` extra."""

    kind = "fastembed"

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model = model
        self._embedder = None
        self._loading = threading.Lock()

    def _get_embedder(self):
        # MCP tools run in threads. Stdout belongs to JSON output, so download messages go to stderr
        with self._loading, contextlib.redirect_stdout(sys.stderr):
            if self._embedder is None:
                try:
                    from fastembed import TextEmbedding
                except ImportError:
                    return None
                self._embedder = TextEmbedding(model_name=self.model)
            return self._embedder

    def _embed(self, texts: list[str], timeout: float) -> list[list[float]] | None:
        embedder = self._get_embedder()
        if embedder is None:
            return None
        try:
            return [[float(x) for x in vec] for vec in embedder.embed(texts)]
        except (RuntimeError, ValueError, OSError):
            return None


def build_embedding_provider(config: EmbeddingConfig) -> EmbeddingProvider:
    """Instantiate the configured embedding backend."""
    provider = config.provider.lower().strip()
    if provider == "ollama":
        return OllamaEmbeddingProvider(base_url=config.ollama_url, model=config.model)
    if provider == "fastembed":
        model = config.model if "/" in config.model else "BAAI/bge-small-en-v1.5"
        return FastEmbedProvider(model=model)
    return NullEmbeddingProvider()


def pack_vector(vec: list[float]) -> bytes:
    """Pack a vector as float32, scaled to length 1 so a dot product gives the cosine."""
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return array("f", [x / norm for x in vec]).tobytes()


@functools.cache
def _numpy() -> Any:
    """numpy comes with fastembed; with Ollama it is optional."""
    try:
        import numpy
    except ImportError:
        return None
    return numpy


def similarities(query: Sequence[float], packed: Sequence[bytes]) -> list[float]:
    """Cosine similarity of a query to vectors from ``pack_vector``; 0 if the sizes differ."""
    norm = math.sqrt(sum(x * x for x in query)) or 1.0
    unit = array("f", [x / norm for x in query])
    size = len(unit) * unit.itemsize
    fitting = [blob for blob in packed if len(blob) == size]
    if (np := _numpy()) is not None:
        matrix = np.frombuffer(b"".join(fitting), dtype=np.float32).reshape(-1, len(unit))
        found = iter((matrix @ np.asarray(unit)).tolist())
    else:
        found = (_dot(unit, memoryview(blob).cast("f")) for blob in fitting)
    return [next(found) if len(blob) == size else 0.0 for blob in packed]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(map(mul, a, b))


if sys.version_info >= (3, 12):
    _dot = math.sumprod  # twice as fast
