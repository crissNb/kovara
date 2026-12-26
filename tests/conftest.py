"""Shared pytest fixtures for Kovara tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kovara.config import KovaraConfig
from kovara.vault import Vault


@pytest.fixture()
def kovara_config(tmp_path: Path) -> KovaraConfig:
    home = tmp_path / ".kovara"
    cfg = KovaraConfig.load(home=home)
    cfg.ensure_dirs()
    return cfg


@pytest.fixture()
def vault(kovara_config: KovaraConfig) -> Vault:
    return Vault(kovara_config)


def init_git_repo(path: Path, remote_url: str | None = None) -> Path:
    """Create a real minimal git repository for workspace-identity testing."""
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=str(path), check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(path),
        check=True,
        capture_output=True,
    )
    (path / "README.md").write_text("# sample\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=str(path), check=True, capture_output=True
    )
    if remote_url:
        subprocess.run(
            ["git", "remote", "add", "origin", remote_url],
            cwd=str(path),
            check=True,
            capture_output=True,
        )
    return path
