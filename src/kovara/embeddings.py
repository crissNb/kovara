"""Optional pluggable local vector embeddings (Ollama HTTP API or fastembed ONNX)."""

from __future__ import annotations

import math
from array import array
from typing import Protocol

from kovara.config import EmbeddingConfig


class EmbeddingProvider(Protocol):
    """Minimal protocol for text embedding backends."""

    @property
    def model_id(self) -> str: ...

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None: ...


class NullEmbeddingProvider:
    """Default no-op provider when hybrid embeddings are disabled."""

    @property
    def model_id(self) -> str:
        return "none"

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        return None


class OllamaEmbeddingProvider:
    """Local Ollama embedding backend with graceful degradation if unreachable."""

    def __init__(self, base_url: str, model: str, timeout: float = 4.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @property
    def model_id(self) -> str:
        return f"ollama:{self.model}"

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
        import httpx  # slow to import, and most installations have embeddings turned off

        try:
            with httpx.Client(timeout=self.timeout) as client:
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
        except (httpx.HTTPError, ValueError, KeyError):
            return None


class FastEmbedProvider:
    """Optional local ONNX embedding backend via the ``fastembed`` extra."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model = model
        self._embedder = None

    @property
    def model_id(self) -> str:
        return f"fastembed:{self.model}"

    def _get_embedder(self):
        if self._embedder is None:
            try:
                from fastembed import TextEmbedding
            except ImportError:
                return None
            self._embedder = TextEmbedding(model_name=self.model)
        return self._embedder

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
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
    """Pack a float vector into compact little-endian float32 bytes for SQLite."""
    arr = array("f", vec)
    return arr.tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    """Unpack float32 bytes from SQLite back into Python floats."""
    arr = array("f")
    arr.frombytes(blob)
    return list(arr)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))
