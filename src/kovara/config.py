"""Configuration loading for Kovara."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class EmbeddingConfig:
    """Optional vector embedding settings for hybrid search."""

    provider: str = "none"  # none | ollama | fastembed
    model: str = "nomic-embed-text"
    ollama_url: str = "http://127.0.0.1:11434"
    rrf_k: int = 60
    vector_weight: float = 0.45


@dataclass(slots=True)
class KovaraConfig:
    """Resolved paths and runtime settings for a Kovara installation."""

    home: Path
    vault_dir: Path
    db_path: Path
    votes_log_path: Path
    config_path: Path
    embeddings: EmbeddingConfig = field(default_factory=EmbeddingConfig)

    @classmethod
    def load(
        cls,
        home: str | Path | None = None,
        vault_dir: str | Path | None = None,
    ) -> KovaraConfig:
        resolved_home = Path(
            home or os.environ.get("KOVARA_HOME") or (Path.home() / ".kovara")
        ).expanduser().resolve()

        config_path = resolved_home / "config.toml"
        file_cfg: dict = {}
        if config_path.is_file():
            try:
                file_cfg = tomllib.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                file_cfg = {}

        vault_override = (
            vault_dir
            or os.environ.get("KOVARA_VAULT")
            or file_cfg.get("vault_dir")
        )
        resolved_vault = (
            Path(vault_override).expanduser().resolve()
            if vault_override
            else (resolved_home / "kb")
        )

        emb_section = file_cfg.get("embeddings", {}) if isinstance(file_cfg, dict) else {}
        emb = EmbeddingConfig(
            provider=str(
                os.environ.get("KOVARA_EMBEDDINGS_PROVIDER")
                or emb_section.get("provider", "none")
            ).lower(),
            model=str(
                os.environ.get("KOVARA_EMBEDDINGS_MODEL")
                or emb_section.get("model", "nomic-embed-text")
            ),
            ollama_url=str(
                os.environ.get("KOVARA_OLLAMA_URL")
                or emb_section.get("ollama_url", "http://127.0.0.1:11434")
            ).rstrip("/"),
            rrf_k=int(emb_section.get("rrf_k", 60)),
            vector_weight=float(emb_section.get("vector_weight", 0.45)),
        )

        return cls(
            home=resolved_home,
            vault_dir=resolved_vault,
            db_path=resolved_home / "index.sqlite",
            votes_log_path=resolved_home / "votes.jsonl",
            config_path=config_path,
            embeddings=emb,
        )

    def ensure_dirs(self) -> None:
        """Create Kovara home and vault root only (never hardcoded topic dirs)."""
        self.home.mkdir(parents=True, exist_ok=True)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
