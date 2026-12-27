"""Mechanical guards: secrets, downvote reasons, tag edits, git revisions, and symlinks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kovara.cli import app
from kovara.config import KovaraConfig
from kovara.git_vault import VaultGitError
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.secret_guard import _PROVIDER_PATTERNS, SecretDetectedError, find_secrets
from kovara.vault import Vault
from kovara.voting import VoteStore

runner = CliRunner()

# Assembled at runtime so scanners do not flag this file
SECRETS = {
    "GitHub token": "ghp_" + "a1B2" * 9,
    "GitHub fine-grained token": "github_pat_" + "A1b2C3d4E5" * 8 + "xy",
    "AWS access key": "AKIA" + "Q3EGR2WZ7XKLM4TN",
    "Anthropic API key": "sk-ant-api03-" + "aB3_" * 23 + "x" + "AA",
    "OpenAI API key": "sk-proj-" + "a1" * 37 + "T3Blbk" + "FJ" + "b2" * 37,
    "Slack token": "xoxb-" + "1234567890-1234567890-" + "abcDEF123",
    "Google API key": "AIza" + "Sy" + "a1B" * 11,
    "GitLab token": "glp" + "at-" + "a1B2_" * 4,
    "Stripe live key": "sk" + "_live_" + "a1B2" * 6,
    "npm token": "np" + "m_" + "a1B2" * 9,
    "PyPI token": "pypi-" + "AgEIcHlwaS5vcmc" + "a1B2_" * 12,
    "Hugging Face token": "h" + "f_" + "abCD" * 8 + "xy",
    "SendGrid API key": "S" + "G." + "a1B2_c" * 11,
    "DigitalOcean token": "do" + "p_v1_" + "a1b2" * 16,
    "JSON Web Token": "ey" + "J0a1B2" * 4 + ".ey" + "J0a1B2" * 4 + "." + "a1B2" * 5,
    "private key": "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEow" + "aB3d" * 20,
    "credentials in a URL": "postgres://admin:" + "hunter2xyz" + "@db.internal/app",
    "hard-coded credential": "API_KEY = '" + "f8Kq2LmZ9xTr4VbN7wPc" + "'",
}


def test_every_provider_has_a_sample():
    assert {label for label, _ in _PROVIDER_PATTERNS} <= set(SECRETS)


@pytest.mark.parametrize("label", SECRETS)
def test_find_secrets_names_the_kind_without_echoing_it(label: str):
    found = find_secrets(f"intro\nvalue {SECRETS[label]}\n")
    assert [(f.label, f.line) for f in found] == [(label, 2)]
    assert SECRETS[label] not in str(SecretDetectedError(found))


@pytest.mark.parametrize(
    "text",
    [
        "Set API_KEY=your-api-key-here before running.",
        "token: ${{ secrets.GITHUB_TOKEN }}",
        "password = os.environ['DB_PASSWORD']",
        "postgres://user:password@localhost/db and redis://:$REDIS_PASSWORD@host",
        "postgres://<user>:<password>@host/db",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "GitHub tokens start with ghp_ and Anthropic keys with sk-ant-api03-",
        "commit 4724a77f0c2b9d8e7a6b5c4d3e2f1a0b9c8d7e6f fixed the token: refresh bug",
        "secret_name: production-database-credentials-rotation",
    ],
)
def test_documentation_about_secrets_is_not_flagged(text: str):
    assert find_secrets(text) == []


def test_every_write_path_blocks_secrets_unless_allowed(vault: Vault):
    token = SECRETS["GitHub token"]
    with pytest.raises(SecretDetectedError):
        vault.create("n/a", title="A", body=token)
    assert not vault.exists("n/a.md")

    vault.create("n/a", title="A", body="clean")
    raw = (vault.root / "n/a.md").read_text()
    for write in (
        lambda: vault.update("n/a.md", append=token),
        lambda: vault.update("n/a.md", summary=token),
        lambda: vault.write_raw("n/a.md", raw + token),
    ):
        with pytest.raises(SecretDetectedError):
            write()
    assert (vault.root / "n/a.md").read_text() == raw

    vault.update("n/a.md", append=token, allow_secrets=True)
    assert vault.update("n/a.md", summary="unrelated edit still works").summary


def test_lint_reports_secrets_added_outside_kovara(vault: Vault):
    vault.create("n/a", title="A", body="clean")
    with (vault.root / "n/a.md").open("a") as fh:
        fh.write(SECRETS["AWS access key"])
    issue = next(i for i in VaultLinter(vault).run() if i.code == "SECRET_DETECTED")
    assert issue.severity == "error"
    assert SECRETS["AWS access key"] not in issue.model_dump_json()


def test_cli_blocks_secrets_and_offers_an_override(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path))
    args = ["add", "n/a", "--content", SECRETS["GitHub token"], "--no-origin"]
    blocked = runner.invoke(app, args)
    assert blocked.exit_code != 0
    assert "--allow-secrets" in blocked.output
    assert runner.invoke(app, [*args, "--allow-secrets"]).exit_code == 0


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_downvote_requires_a_reason(vault: Vault, reason):
    vault.create("n/a", title="A", body="x")
    store = VoteStore(vault)
    with pytest.raises(ValueError, match="reason"):
        store.vote("n/a.md", "down", reason=reason)
    assert vault.read("n/a.md").votes.down == 0
    assert store.vote("n/a.md", "up", reason=reason)[0].votes.up == 1


def test_update_can_add_and_remove_single_tags(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path))
    runner.invoke(app, ["add", "n/a", "--content", "x", "--tag", "one", "--tag", "two"])

    def _tags(*args: str) -> list[str]:
        res = runner.invoke(app, ["update", "n/a", *args, "--json"])
        assert res.exit_code == 0, res.output
        return json.loads(res.stdout)["tags"]

    assert _tags("--add-tag", "three", "--remove-tag", "ONE") == ["two", "three"]
    replaced = runner.invoke(app, ["update", "n/a", "--tag", "new"])
    assert "two" in replaced.output and "three" in replaced.output
    assert _tags("--add-tag", "new") == ["new"]


@pytest.fixture()
def git_vault(kovara_config: KovaraConfig, monkeypatch, tmp_path: Path) -> Vault:
    """Vault repo on a machine without any git identity but with hostile global settings."""
    hooks = tmp_path / "global-hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    (hooks / "pre-commit").chmod(0o755)
    global_cfg = tmp_path / "gitconfig"
    global_cfg.write_text(
        f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /nonexistent\n[core]\n\thooksPath = {hooks}\n"
        "[user]\n\tuseConfigOnly = true\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(var, raising=False)
    kovara_config.git.auto_commit = True
    vault = Vault(kovara_config)
    vault.create("n/a", title="A", body="version one")
    vault.git.init_repo()
    return vault


def test_auto_commit_ignores_inherited_hooks_signing_and_missing_identity(git_vault: Vault):
    git_vault.update("n/a.md", body="version two")
    history = git_vault.git.history("n/a.md")
    assert [h["subject"] for h in history] == ["kovara: update n/a.md", "kovara: initialize vault history"]


def test_hooks_installed_in_the_vault_itself_still_run(git_vault: Vault):
    hook = git_vault.root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    git_vault.update("n/a.md", body="version two")
    assert len(git_vault.git.history("n/a.md")) == 1


@pytest.mark.parametrize("rev", ["--orphan=x", "-b", "nope", "HEAD:n/a.md", ""])
def test_restore_rejects_anything_that_is_not_a_commit(git_vault: Vault, rev: str):
    with pytest.raises(VaultGitError, match="revision"):
        git_vault.git.restore(rev, "n/a.md")
    branches = subprocess.run(
        ["git", "branch", "--show-current"], cwd=git_vault.root, capture_output=True, text=True, check=True
    )
    assert branches.stdout.strip() == "main"


def test_restore_snapshots_uncommitted_edits_first(git_vault: Vault):
    git_vault.config.git.auto_commit = False
    git_vault.update("n/a.md", body="never committed")
    git_vault.git.restore("HEAD", "n/a.md")
    assert "version one" in git_vault.read("n/a.md").body
    git_vault.git.restore("HEAD", "n/a.md")
    shown = subprocess.run(
        ["git", "log", "-p", "--all"], cwd=git_vault.root, capture_output=True, text=True, check=True
    )
    assert "never committed" in shown.stdout


def test_external_symlinks_are_skipped_and_reported(vault: Vault, tmp_path: Path):
    vault.create("n/a", title="A", body="walrus [[n/link]]")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("walrus outside")
    (vault.root / "n" / "link.md").symlink_to(outside / "secret.md")
    (vault.root / "n" / "dir").symlink_to(outside, target_is_directory=True)
    (vault.root / "n" / "dangling.md").symlink_to(tmp_path / "missing.md")

    assert vault.iter_doc_paths() == ["n/a.md"]
    assert [h.path for h in SearchIndex(vault).search("walrus")] == ["n/a.md"]
    assert [d["path"] for d in vault.ls("n")["docs"]] == ["n/a.md"]
    assert vault.ls("n")["directories"] == []
    assert vault.tree().doc_count == 1
    assert vault.adjacent("n/a.md").same_dir == []
    reported = {i.path for i in VaultLinter(vault).run() if i.code == "EXTERNAL_SYMLINK"}
    assert reported == {"n/link.md", "n/dir", "n/dangling.md"}


def test_symlink_inside_the_vault_is_still_a_note(vault: Vault):
    vault.create("n/a", title="A", body="walrus")
    (vault.root / "n" / "alias.md").symlink_to(vault.root / "n" / "a.md")
    assert vault.iter_doc_paths() == ["n/a.md", "n/alias.md"]
