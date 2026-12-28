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
    vector_weight: float = 0.45
    cache_dir: Path | None = None


@dataclass(slots=True)
class RerankerConfig:
    """Optional local model that reads the best matches again."""

    provider: str = "none"  # none | fastembed
    model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    cache_dir: Path | None = None


@dataclass(slots=True)
class GitConfig:
    """Opt-in git versioning for the Markdown vault."""

    auto_commit: bool = False
    commit_votes: bool = False


@dataclass(slots=True)
class FreshnessConfig:
    """Knowledge freshness decay and staleness thresholds."""

    grace_days: int = 90
    stale_days: int = 180


@dataclass(slots=True)
class UsageConfig:
    """Local counts of how often notes are found and opened."""

    track: bool = True


@dataclass(slots=True)
class RecencyConfig:
    """Recency and decay settings for retrieval scoring."""

    mode: str = "grace"
    default_half_life_days: float = 90.0
    floor: float = 0.45
    pinned_exempt: bool = True
    anchor: str = "latest"
    event_time_kinds: tuple[str, ...] = ("episode",)
    kind_half_lives: dict[str, float] = field(default_factory=dict)
    reinforcement_alpha: float = 0.35
    reinforcement_window_days: int = 365


@dataclass(slots=True)
class KovaraConfig:
    """Resolved paths and runtime settings for a Kovara installation."""

    home: Path
    vault_dir: Path
    db_path: Path
    votes_log_path: Path
    lock_path: Path
    config_path: Path
    embeddings: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    reranker: RerankerConfig = field(default_factory=RerankerConfig)
    git: GitConfig = field(default_factory=GitConfig)
    freshness: FreshnessConfig = field(default_factory=FreshnessConfig)
    usage: UsageConfig = field(default_factory=UsageConfig)
    recency: RecencyConfig = field(default_factory=RecencyConfig)
    custom_kinds: tuple[str, ...] = ()
    team_root: Path | None = None  # the repository, if the notes are those in its .kovara/ folder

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
        raw_emb_cache = emb_section.get("cache_dir")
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
            vector_weight=float(emb_section.get("vector_weight", 0.45)),
            cache_dir=Path(raw_emb_cache).expanduser().resolve() if raw_emb_cache else None,
        )

        rerank_section = file_cfg.get("reranker", {})
        raw_rerank_cache = rerank_section.get("cache_dir")
        reranker = RerankerConfig(
            provider=str(
                os.environ.get("KOVARA_RERANKER_PROVIDER") or rerank_section.get("provider", "none")
            ).lower(),
            model=str(
                os.environ.get("KOVARA_RERANKER_MODEL")
                or rerank_section.get("model", RerankerConfig().model)
            ),
            cache_dir=Path(raw_rerank_cache).expanduser().resolve() if raw_rerank_cache else None,
        )

        git_section = file_cfg.get("git", {}) if isinstance(file_cfg, dict) else {}
        env_auto_commit = os.environ.get("KOVARA_GIT_AUTO_COMMIT", "").strip().lower()
        auto_commit = (
            env_auto_commit in {"1", "true", "yes"}
            if env_auto_commit
            else bool(git_section.get("auto_commit", False))
        )
        git_cfg = GitConfig(
            auto_commit=auto_commit,
            commit_votes=bool(git_section.get("commit_votes", False)),
        )

        fresh_section = file_cfg.get("freshness", {}) if isinstance(file_cfg, dict) else {}
        freshness = FreshnessConfig(
            grace_days=max(1, int(fresh_section.get("grace_days", 90))),
            stale_days=max(1, int(fresh_section.get("stale_days", 180))),
        )

        usage_section = file_cfg.get("usage", {})
        usage = UsageConfig(track=bool(usage_section.get("track", True)))

        rec_section = file_cfg.get("recency", {}) if isinstance(file_cfg, dict) else {}
        raw_event_kinds = rec_section.get("event_time_kinds", ("episode",))
        event_time_kinds = (
            tuple(str(k).strip().lower() for k in raw_event_kinds if str(k).strip())
            if isinstance(raw_event_kinds, (list, tuple))
            else ("episode",)
        )
        raw_khl = rec_section.get("kind_half_lives", {})
        kind_half_lives = (
            {str(k).strip().lower(): float(v) for k, v in raw_khl.items()}
            if isinstance(raw_khl, dict)
            else {}
        )
        recency = RecencyConfig(
            mode=str(rec_section.get("mode", "grace")).strip().lower(),
            default_half_life_days=float(rec_section.get("default_half_life_days", 90.0)),
            floor=float(rec_section.get("floor", 0.45)),
            pinned_exempt=bool(rec_section.get("pinned_exempt", True)),
            anchor=str(rec_section.get("anchor", "latest")).strip().lower(),
            event_time_kinds=event_time_kinds,
            kind_half_lives=kind_half_lives,
            reinforcement_alpha=float(rec_section.get("reinforcement_alpha", 0.35)),
            reinforcement_window_days=max(
                1, int(rec_section.get("reinforcement_window_days", 365))
            ),
        )

        tax_section = file_cfg.get("taxonomy", {}) if isinstance(file_cfg, dict) else {}
        raw_custom_kinds = tax_section.get("custom_kinds", ())
        custom_kinds = (
            tuple(
                dict.fromkeys(
                    str(k).strip().lower() for k in raw_custom_kinds if str(k).strip()
                )
            )
            if isinstance(raw_custom_kinds, (list, tuple))
            else ()
        )

        return cls(
            home=resolved_home,
            vault_dir=resolved_vault,
            db_path=resolved_home / "index.sqlite",
            votes_log_path=resolved_home / "votes.jsonl",
            lock_path=resolved_home / "vault.lock",
            config_path=config_path,
            embeddings=emb,
            git=git_cfg,
            freshness=freshness,
            usage=usage,
            reranker=reranker,
            recency=recency,
            custom_kinds=custom_kinds,
        )

    def ensure_dirs(self) -> None:
        """Create Kovara home and vault root only (never hardcoded topic dirs)."""
        self.home.mkdir(parents=True, exist_ok=True)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
