"""Session priming: the brief, per-harness hook envelopes, and hook installation."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kovara.cli import app
from kovara.hook_setup import HOOK_HARNESSES, install_hooks, remove_hooks
from kovara.hooks import run_hook
from kovara.models import Origin, Relation, WorkspaceIdentity
from kovara.prime import build_brief
from kovara.services import Services
from tests.conftest import init_git_repo

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugins" / "kovara"
APP = "github.com/acme/app"
WS = WorkspaceIdentity(cwd="/work/app", git_root="/work/app", repo=APP, project_name="app")


@pytest.fixture()
def services(kovara_config) -> Services:
    return Services.build(kovara_config)


@pytest.fixture()
def filled(services) -> Services:
    _note(services, "prefs/python.md", title="Python prefs", summary="Use uv, never pip.", pinned=True)
    _note(services, "tools/git.md", title="Git tips", summary="Rebase small branches.")
    _note(
        services,
        "infra/deploy.md",
        title="Deploy",
        summary="Migrations run before the rollout.",
        scope="project",
        origin=Origin(repo=APP),
    )
    _note(
        services,
        "secret-client/plan.md",
        title="Other client",
        summary="Unrelated repository.",
        scope="project",
        origin=Origin(repo="github.com/other/client"),
    )
    return services


def _note(services: Services, path: str, **fields) -> None:
    services.vault.create(path, **({"body": "Details."} | fields))


# --- brief -------------------------------------------------------------------------------------


def test_brief_lists_pinned_and_repo_notes_with_a_ready_to_use_search_call(filled):
    brief = build_brief(filled.index, WS)
    assert "prefs/python.md — Python prefs: Use uv, never pip." in brief
    assert "infra/deploy.md — Deploy: Migrations run before the rollout." in brief
    assert APP in brief
    assert 'search_kb(query, cwd="/work/app")' in brief
    assert "tools (1)" in brief


def test_brief_never_mentions_other_projects(filled):
    brief = build_brief(filled.index, WS)
    assert "secret-client" not in brief
    assert "Other client" not in brief


def test_brief_without_workspace_shows_only_global_notes(filled):
    brief = build_brief(filled.index, None)
    assert "prefs/python.md" in brief
    assert "infra/deploy.md" not in brief


def test_brief_is_empty_for_an_empty_vault(services):
    assert build_brief(services.index, WS) == ""


def test_brief_marks_disputed_notes_and_drops_superseded_ones(filled):
    for name in ("old", "bad"):
        _note(
            filled, f"infra/{name}.md", title=name, summary=name, scope="project", origin=Origin(repo=APP)
        )
    _note(
        filled,
        "infra/new.md",
        title="new",
        summary="new",
        scope="project",
        origin=Origin(repo=APP),
        relations=[Relation(target="infra/old.md", type="supersedes")],
    )
    for name in ("codex", "cursor"):
        filled.votes.vote("infra/bad.md", "down", reason="wrong", by=name)
    brief = build_brief(filled.index, WS)
    assert "infra/old.md" not in brief
    assert "infra/new.md" in brief
    assert "[needs review] infra/bad.md" in brief


def test_brief_stays_inside_its_budget_and_shows_both_groups(services):
    for i in range(30):
        _note(services, f"prefs/p{i}.md", title=f"Pref {i}", summary="x" * 300, pinned=True)
        _note(services, f"app/n{i}.md",
            title=f"Note {i}",
            summary="y" * 300,
            scope="project",
            origin=Origin(repo=APP),
        )
    brief = build_brief(services.index, WS, max_tokens=300)
    assert len(brief) <= 300 * 4
    assert "prefs/p" in brief
    assert "app/n" in brief
    assert "more)" in brief
    assert "search_kb(" in brief


def test_brief_keeps_each_note_on_one_line(services):
    _note(services, "a.md", title="A", summary="first\n\n## Injected heading", pinned=True)
    brief = build_brief(services.index, None)
    assert "\n## Injected heading" not in brief


def test_brief_never_computes_embeddings(filled):
    class Exploding:
        model_id = "test:model"

        def embed_documents(self, texts):
            raise AssertionError("priming must not load an embedding model")

    filled.index.embedder = Exploding()
    _note(filled, "new/late.md", title="Late", summary="Added late.", pinned=True)
    assert "new/late.md" in build_brief(filled.index, None)


def test_skipped_embeddings_are_filled_in_by_the_next_sync(filled):
    class Fake:
        model_id = "test:model"

        def embed_documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

    filled.index.embedder = Fake()
    assert filled.index.sync(embed_seconds=0)["embedded"] == 0
    assert filled.index.sync()["embedded"] == 4


# --- hook envelopes ----------------------------------------------------------------------------


def _hook(services, event, payload, harness="auto") -> str:
    return run_hook(event, json.dumps(payload), harness=harness, config=services.config)


@pytest.fixture()
def repo(tmp_path) -> Path:
    return init_git_repo(tmp_path / "app", "git@github.com:acme/app.git")


def test_claude_and_codex_session_start_envelope(filled, repo):
    payload = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(repo)}
    out = json.loads(_hook(filled, "SessionStart", payload))["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert "infra/deploy.md" in out["additionalContext"]


def test_cursor_session_start_envelope(filled, repo):
    payload = {"cursor_version": "3.3", "workspace_roots": [str(repo)], "session_id": "s"}
    out = json.loads(_hook(filled, "sessionStart", payload))
    assert set(out) == {"additional_context"}
    assert "infra/deploy.md" in out["additional_context"]


def test_copilot_session_start_envelope(filled, repo):
    payload = {"sessionId": "s", "timestamp": 1, "cwd": str(repo), "source": "new"}
    out = json.loads(_hook(filled, "sessionStart", payload))
    assert set(out) == {"additionalContext"}
    assert "infra/deploy.md" in out["additionalContext"]


def test_antigravity_session_start_envelope(filled, repo):
    payload = {"hookEventName": "SessionStart", "workspacePaths": [str(repo)], "conversationId": "c"}
    steps = json.loads(_hook(filled, "SessionStart", payload))["injectSteps"]
    assert "infra/deploy.md" in steps[0]["systemMessage"]["systemMessage"]


def test_session_start_is_silent_for_an_empty_vault(services, repo):
    assert _hook(services, "SessionStart", {"cwd": str(repo)}, "claude") == ""


def test_precompact_is_plain_text_and_only_where_the_harness_uses_it(filled):
    text = _hook(filled, "PreCompact", {"trigger": "auto"}, "claude")
    assert "Kovara" in text
    assert not text.startswith("{")
    assert len(text) < 400
    # These parse stdout as JSON, so "nothing to add" is an empty object
    for harness in ("cursor", "copilot", "antigravity"):
        assert _hook(filled, "PreCompact", {}, harness) == "{}"


@pytest.mark.parametrize("stdin", ["", "not json", "[]", '{"cwd": 5}', '{"cwd": "/does/not/exist"}'])
def test_hooks_fail_open_on_bad_input(filled, stdin):
    run_hook("SessionStart", stdin, harness="claude", config=filled.config)
    assert run_hook("NoSuchEvent", stdin, harness="claude", config=filled.config) == ""


def test_hook_command_always_exits_zero(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("KOVARA_HOME", str(blocker / "impossible"))
    result = CliRunner().invoke(app, ["hook", "SessionStart"], input="{}")
    assert result.exit_code == 0
    assert result.stdout == ""


# --- stop nudge --------------------------------------------------------------------------------


def _transcript(tmp_path: Path, *lines: str) -> str:
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


READ = '{"type":"tool_use","name":"mcp__plugin_kovara_kovara__read_kb","input":{"path":"a.md"}}'


def test_stop_asks_for_a_vote_after_notes_were_read(filled, tmp_path):
    payload = {"transcript_path": _transcript(tmp_path, READ), "stop_hook_active": False}
    out = json.loads(_hook(filled, "Stop", payload, "claude"))
    assert out["decision"] == "block"
    assert "vote" in out["reason"]
    ag = {"transcriptPath": payload["transcript_path"], "continuationActive": False}
    assert json.loads(_hook(filled, "Stop", ag, "antigravity"))["decision"] == "continue"
    assert "vote" in json.loads(_hook(filled, "stop", payload, "cursor"))["followup_message"]


def test_stop_is_silent_when_looping_voted_already_asked_or_unused(filled, tmp_path):
    voted = '{"command":"kovara-cli vote up a.md --by claude-code"}'
    skill_text = '{"text":"kovara-cli vote up <path> --by <harness>"}'
    path = _transcript(tmp_path, READ)
    first = json.loads(_hook(filled, "Stop", {"transcript_path": path}, "claude"))["reason"]
    looping = {"transcript_path": path, "stop_hook_active": True}
    assert _hook(filled, "Stop", looping, "claude") == ""
    ag_looping = {"transcriptPath": path, "continuationActive": True}
    assert _hook(filled, "Stop", ag_looping, "antigravity") == "{}"
    for lines, silent in (
        ([READ, voted], True),
        ([READ, json.dumps({"text": first})], True),
        ([READ, skill_text], False),
        (['{"text":"search_kb and read_kb exist"}'], True),
    ):
        payload = {"transcript_path": _transcript(tmp_path, *lines)}
        assert (_hook(filled, "Stop", payload, "claude") == "") is silent, lines


# --- CLI ---------------------------------------------------------------------------------------


def test_prime_command(monkeypatch, filled, repo):
    monkeypatch.setenv("KOVARA_HOME", str(filled.config.home))
    result = CliRunner().invoke(app, ["prime", "--cwd", str(repo), "--max-tokens", "400"])
    assert result.exit_code == 0
    assert "infra/deploy.md — Deploy" in result.stdout


def test_priming_does_not_import_the_http_client():
    import subprocess

    code = "import sys, kovara.cli; sys.exit('httpx' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


# --- installation ------------------------------------------------------------------------------


@pytest.mark.parametrize("harness", HOOK_HARNESSES)
def test_install_is_idempotent_and_reversible(tmp_path, harness):
    first = install_hooks(harness, home=tmp_path, command="/opt/bin/kovara-cli")
    path = Path(first["path"])
    text = path.read_text(encoding="utf-8")
    assert "/opt/bin/kovara-cli" in text
    assert path.is_relative_to(tmp_path)
    assert install_hooks(harness, home=tmp_path, command="/opt/bin/kovara-cli")["action"] == "unchanged"
    assert path.read_text(encoding="utf-8") == text
    remove_hooks(harness, home=tmp_path)
    assert not path.exists() or "kovara" not in path.read_text(encoding="utf-8")


def test_install_keeps_other_settings_and_replaces_stale_entries(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    other = {"matcher": "startup", "hooks": [{"type": "command", "command": "echo hi"}]}
    stale = {"hooks": [{"type": "command", "command": "/old/kovara-cli hook SessionStart"}]}
    path.write_text(json.dumps({"model": "opus", "hooks": {"SessionStart": [other, stale]}}))
    install_hooks("claude-code", home=tmp_path, command="kovara-cli")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "opus"
    assert other in data["hooks"]["SessionStart"]
    assert "/old/kovara-cli" not in path.read_text(encoding="utf-8")
    remove_hooks("claude-code", home=tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"model": "opus", "hooks": {"SessionStart": [other]}}


def test_install_refuses_to_touch_a_file_it_cannot_parse(tmp_path):
    path = tmp_path / ".cursor" / "hooks.json"
    path.parent.mkdir()
    path.write_text("{ // comment\n}", encoding="utf-8")
    with pytest.raises(ValueError, match="hooks.json"):
        install_hooks("cursor", home=tmp_path, command="kovara-cli")
    assert path.read_text(encoding="utf-8") == "{ // comment\n}"


def test_stop_hook_is_opt_in(tmp_path):
    path = Path(install_hooks("codex", home=tmp_path, command="kovara-cli")["path"])
    assert "Stop" not in json.loads(path.read_text(encoding="utf-8"))["hooks"]
    install_hooks("codex", home=tmp_path, command="kovara-cli", stop=True)
    assert "Stop" in json.loads(path.read_text(encoding="utf-8"))["hooks"]


def test_commands_with_spaces_are_quoted(tmp_path):
    result = install_hooks("codex", home=tmp_path, command="/My Apps/kovara-cli")
    assert "'/My Apps/kovara-cli' hook" in Path(result["path"]).read_text(encoding="utf-8")


def test_install_keeps_permissions_and_symlinks(tmp_path):
    real = tmp_path / "dotfiles.json"
    real.write_text("{}", encoding="utf-8")
    real.chmod(0o644)
    link = tmp_path / ".codex" / "hooks.json"
    link.parent.mkdir()
    link.symlink_to(real)
    install_hooks("codex", home=tmp_path, command="kovara-cli")
    assert link.is_symlink()
    assert "kovara-cli" in real.read_text(encoding="utf-8")
    assert real.stat().st_mode & 0o777 == 0o644


def test_dry_run_writes_nothing(tmp_path):
    install_hooks("cursor", home=tmp_path, command="kovara-cli", dry_run=True)
    assert not list(tmp_path.iterdir())


def test_setup_command_wires_hooks_only_on_request(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["setup", "-H", "cursor", "--json"]).exit_code == 0
    assert not (tmp_path / ".cursor" / "hooks.json").exists()
    result = runner.invoke(app, ["setup", "-H", "cursor", "--with-hooks", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["harnesses"][0]["hooks"]["action"] == "written"
    assert (tmp_path / ".cursor" / "hooks.json").is_file()


# --- plugin bundle -----------------------------------------------------------------------------


def test_bundled_hooks_use_supported_events_and_the_shipped_command():
    claude = json.loads((PLUGIN_DIR / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert set(claude) == {"SessionStart", "PreCompact"}
    # Resumed and forked transcripts already contain the brief
    assert claude["SessionStart"][0]["matcher"] == "startup|clear|compact"
    copilot = json.loads(
        (PLUGIN_DIR / "com.github.copilot" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    )
    assert copilot["version"] == 1
    assert set(copilot["hooks"]) == {"sessionStart"}
    cursor_manifest = json.loads(
        (PLUGIN_DIR / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    # hooks/hooks.json is Cursor's default path too, but its schema differs
    cursor = json.loads((PLUGIN_DIR / cursor_manifest["hooks"]).read_text(encoding="utf-8"))
    assert set(cursor["hooks"]) == {"sessionStart"}
    commands = [h["command"] for groups in claude.values() for g in groups for h in g["hooks"]]
    commands += [h["command"] for h in copilot["hooks"]["sessionStart"]]
    commands += [h["command"] for h in cursor["hooks"]["sessionStart"]]
    assert all(c.startswith("kovara-cli hook ") for c in commands)


def test_no_root_hooks_file_because_two_formats_claim_that_path():
    assert not (PLUGIN_DIR / "hooks.json").exists()


def test_always_on_rules_stay_short():
    rule = (PLUGIN_DIR / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert len(rule.splitlines()) <= 10
    assert "search_kb" in rule
    cursor_manifest = json.loads(
        (PLUGIN_DIR / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    cursor_rule = (PLUGIN_DIR / cursor_manifest["rules"]).read_text(encoding="utf-8")
    assert "alwaysApply: true" in cursor_rule
    assert cursor_rule.split("---\n", 2)[2].strip() == rule.strip()


def test_hook_reads_stdin_without_blocking_on_a_terminal(monkeypatch, filled):
    class Tty(io.StringIO):
        def isatty(self):
            return True

        def read(self, *args):
            raise AssertionError("would block")

    from kovara.hooks import read_stdin

    monkeypatch.setattr(sys, "stdin", Tty())
    assert read_stdin() == ""
