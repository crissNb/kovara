"""Tests validating Kovara Agent Skills against best practices and cross-harness setup."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
import typer
import yaml
from typer.testing import CliRunner

import kovara.setup_check
from kovara import __version__
from kovara.cli import app
from kovara.setup_harness import (
    find_bundled_skills_dir,
    get_harness_targets,
    install_skills_for_harnesses,
    setup_status,
    uninstall_from_harnesses,
)

runner = CliRunner()

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _load_skill(skill_dir: Path) -> tuple[dict, str, list[str]]:
    skill_md = skill_dir / "SKILL.md"
    assert skill_md.is_file(), f"Missing SKILL.md in {skill_dir}"
    raw = skill_md.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(raw)
    assert m is not None, f"Missing YAML frontmatter in {skill_md}"
    meta = yaml.safe_load(m.group(1))
    body = raw[m.end() :]
    return meta, body, raw.splitlines()


def test_bundled_skills_follow_agentskills_and_progressive_disclosure():
    skills_root = find_bundled_skills_dir()
    assert skills_root is not None

    for name in ("using-kovara-knowledge", "maintaining-kovara"):
        sdir = skills_root / name
        meta, body, lines = _load_skill(sdir)
        assert meta["name"] == name
        assert _NAME_RE.match(meta["name"])
        assert len(meta["name"]) <= 64
        assert isinstance(meta["description"], str) and 20 <= len(meta["description"]) <= 1024
        assert meta.get("license") == "MIT"
        assert "compatibility" in meta
        assert not (meta.get("metadata") or {}).get("internal")
        assert len(lines) < 200

        refs = re.findall(r"\]\((references/[^)]+)\)", body)
        assert len(refs) >= 2
        for rel in refs:
            assert (sdir / rel).is_file(), f"Missing referenced file {rel} in {name}"

        # Both skills ship Codex agents/openai.yaml sidecar
        codex_sidecar = sdir / "agents" / "openai.yaml"
        assert codex_sidecar.is_file()
        codex_cfg = yaml.safe_load(codex_sidecar.read_text(encoding="utf-8"))
        assert codex_cfg["interface"]["display_name"]
        assert codex_cfg["interface"]["short_description"]
        expected_implicit = name == "using-kovara-knowledge"
        assert codex_cfg["policy"]["allow_implicit_invocation"] is expected_implicit

    maint_meta, _, _ = _load_skill(skills_root / "maintaining-kovara")
    assert maint_meta.get("disable-model-invocation") is True


def test_skill_descriptions_lead_with_the_trigger_and_stay_short():
    """Listings are truncated and share a small context budget, so the trigger comes first.

    Claude Code cuts each entry at 1,536 characters (250 before v2.1.105) and caps the whole
    listing at 1% of context; Codex allows 2%. 250 is our own budget, not a platform limit.
    """
    skills_root = find_bundled_skills_dir()
    assert skills_root is not None
    for name in ("using-kovara-knowledge", "maintaining-kovara"):
        meta, _, _ = _load_skill(skills_root / name)
        description = meta["description"]
        assert description.startswith(("Use when ", "Use ONLY when ")), name
        assert len(description) <= 250, f"{name}: {len(description)}"

    using, _, _ = _load_skill(skills_root / "using-kovara-knowledge")
    for trigger in ("saving", "preference", "vote", "search_kb"):
        assert trigger in using["description"]


def test_trigger_queries_are_balanced_and_realistic():
    """https://agentskills.io/skill-creation/optimizing-descriptions"""
    evals = Path(__file__).resolve().parent.parent / "evals"
    queries = json.loads((evals / "skill_triggers.json").read_text("utf-8"))
    assert 20 <= len(queries) <= 30
    assert len({q["query"] for q in queries}) == len(queries)
    for split, share in (("train", 0.6), ("validation", 0.4)):
        part = [q["should_trigger"] for q in queries if q["split"] == split]
        assert abs(len(part) / len(queries) - share) < 0.1
        assert 0.4 <= sum(part) / len(part) <= 0.6
    named = [q for q in queries if "kovara" in q["query"].lower()]
    assert not named, "a query that names the tool says nothing about the description"


def test_codex_short_descriptions_fit_the_skill_card():
    """openai/codex skill-creator/references/openai_yaml.md: 25-64 characters."""
    skills_root = find_bundled_skills_dir()
    assert skills_root is not None
    for name in ("using-kovara-knowledge", "maintaining-kovara"):
        text = (skills_root / name / "agents" / "openai.yaml").read_text(encoding="utf-8")
        interface = yaml.safe_load(text)["interface"]
        assert 25 <= len(interface["short_description"]) <= 64, name
        assert f"${name}" in interface["default_prompt"]


def test_setup_installs_skills_for_all_harnesses(tmp_path: Path):
    fake_home = tmp_path / "home"
    report = install_skills_for_harnesses(["all"], copy=True, dry_run=False, home=fake_home)
    by_name = {h["harness"]: h for h in report["harnesses"]}
    assert set(by_name) == {"claude-code", "codex", "opencode", "antigravity", "cursor", "copilot"}

    assert (fake_home / ".claude" / "skills" / "using-kovara-knowledge" / "SKILL.md").is_file()
    assert (fake_home / ".claude" / "skills" / "maintaining-kovara" / "SKILL.md").is_file()
    assert (
        fake_home / ".agents" / "skills" / "maintaining-kovara" / "agents" / "openai.yaml"
    ).is_file()
    # Verify OpenCode v2 config schema in snippet
    oc_cfg = json.loads(by_name["opencode"]["mcp_snippet"])
    assert "kovara" in oc_cfg["mcp"]["servers"]
    assert oc_cfg["permissions"][0] == {
        "action": "skill",
        "resource": "maintaining-kovara",
        "effect": "ask",
    }

    # Verify Antigravity primary config path
    assert "~/.gemini/config/mcp_config.json" in by_name["antigravity"]["mcp_note"]


# --- where skills go ----------------------------------------------------------------------------

SHARED = ".agents/skills"
OLD_FOLDERS = (".cursor/skills", ".copilot/skills", ".config/opencode/skills", ".gemini/config/skills")


def _installed(home: Path) -> set[str]:
    return {str(p.parent.parent.relative_to(home)) for p in home.rglob("SKILL.md")}


def test_setup_all_installs_each_skill_once_per_folder_family(tmp_path: Path):
    report = install_skills_for_harnesses(["all"], copy=True, home=tmp_path)
    assert _installed(tmp_path) == {".claude/skills", SHARED}
    shared = [h for h in report["harnesses"] if h["skills_dir"].endswith(SHARED)]
    assert {h["harness"] for h in shared} == {
        "codex",
        "opencode",
        "antigravity",
        "cursor",
        "copilot",
    }


def test_setup_replaces_copies_from_older_versions(tmp_path: Path):
    source = find_bundled_skills_dir()
    for folder in OLD_FOLDERS:
        shutil.copytree(
            source / "using-kovara-knowledge", tmp_path / folder / "using-kovara-knowledge"
        )
    (tmp_path / ".cursor/skills/maintaining-kovara").symlink_to(source / "maintaining-kovara")
    mine = tmp_path / ".copilot/skills/maintaining-kovara/SKILL.md"
    mine.parent.mkdir()
    mine.write_text("---\nname: maintaining-kovara\ndescription: my own\n---\n", encoding="utf-8")

    install_skills_for_harnesses(["all"], copy=True, home=tmp_path)
    assert _installed(tmp_path) == {".claude/skills", SHARED, ".copilot/skills"}
    assert "my own" in mine.read_text(encoding="utf-8")


def test_setup_leaves_a_skill_alone_that_it_did_not_install(tmp_path: Path):
    own = tmp_path / SHARED / "using-kovara-knowledge" / "SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("---\nname: using-kovara-knowledge\n---\nmine\n", encoding="utf-8")
    report = install_skills_for_harnesses(["codex"], copy=True, home=tmp_path)
    assert "mine" in own.read_text(encoding="utf-8")
    actions = {s["skill"]: s["action"] for s in report["harnesses"][0]["skills"]}
    assert actions["using-kovara-knowledge"].startswith("skipped")
    assert actions["maintaining-kovara"] == "copy"


def test_setup_twice_changes_nothing(tmp_path: Path):
    for copy in (True, False):
        install_skills_for_harnesses(["all"], copy=copy, home=tmp_path)
        again = install_skills_for_harnesses(["all"], copy=copy, home=tmp_path)
        assert {s["action"] for h in again["harnesses"] for s in h["skills"]} == {"unchanged"}


def test_setup_status(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    before = {h["harness"]: h for h in setup_status(home=tmp_path)["harnesses"]}
    assert before["codex"]["skills"] == "missing"
    assert before["codex"]["hooks"] == "missing"

    install_skills_for_harnesses(["codex"], copy=True, with_hooks=True, home=tmp_path)
    status = setup_status(home=tmp_path)
    after = {h["harness"]: h for h in status["harnesses"]}
    assert (after["codex"]["skills"], after["codex"]["hooks"]) == ("current", "installed")
    assert after["cursor"]["skills"] == "current"  # reads the same folder
    assert after["claude-code"]["skills"] == "missing"
    assert status["commands"] == {"kovara-mcp": None, "kovara-cli": None}

    changed = tmp_path / SHARED / "using-kovara-knowledge" / "SKILL.md"
    changed.write_text(changed.read_text(encoding="utf-8") + "\nold\n", encoding="utf-8")
    outdated = {h["harness"]: h for h in setup_status(home=tmp_path)["harnesses"]}
    assert outdated["codex"]["skills"] == "outdated"


def test_uninstall_removes_only_what_setup_added(tmp_path: Path):
    other = tmp_path / SHARED / "other-skill" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("---\nname: other-skill\n---\n", encoding="utf-8")
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"model": "opus"}', encoding="utf-8")
    install_skills_for_harnesses(["all"], copy=False, with_hooks=True, home=tmp_path)

    kept = uninstall_from_harnesses(["cursor"], home=tmp_path)["harnesses"][0]
    assert kept["skills"].startswith("kept")
    assert (tmp_path / SHARED / "using-kovara-knowledge").exists()

    uninstall_from_harnesses(["all"], home=tmp_path)
    assert json.loads(settings.read_text(encoding="utf-8")) == {"model": "opus"}
    assert _installed(tmp_path) == {SHARED}
    assert other.is_file()
    assert (find_bundled_skills_dir() / "using-kovara-knowledge/SKILL.md").is_file()


def test_setup_command_status_uninstall_and_missing_server(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: None)
    installed = CliRunner().invoke(app, ["setup", "-H", "codex", "--copy"])
    assert installed.exit_code == 0, installed.output
    assert "kovara-mcp is not on your PATH" in " ".join(installed.output.split())
    status = CliRunner().invoke(app, ["setup", "--status", "--json"])
    assert json.loads(status.stdout)["harnesses"]
    assert CliRunner().invoke(app, ["setup", "--uninstall"]).exit_code == 0
    assert _installed(tmp_path) == set()
    assert CliRunner().invoke(app, ["setup", "--status", "--uninstall"]).exit_code != 0


def test_readme_and_setup_name_the_same_install_commands():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    for target in get_harness_targets().values():
        for command in target.install_commands:
            assert command in readme, target.name


# --- add --check --------------------------------------------------------------------------------


def test_add_check_lists_neighbours_to_update_or_link(vault, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(vault.config.home))
    vault.create("db/wal", title="SQLite WAL", summary="Enable WAL and set a timeout.", body="x")
    vault.create("db/fts", title="SQLite FTS5", summary="Tokenizers for search.", body="x")
    vault.create("ui/css", title="Grid layout", summary="Prefer grid over float.", body="x")
    arguments = ["--title", "SQLite backups", "--summary", "Use VACUUM INTO.", "--check", "--json"]
    result = json.loads(CliRunner().invoke(app, ["add", "db/backup", *arguments]).stdout)
    assert result["similar_existing"] == []
    neighbours = {n["path"]: n for n in result["neighbours"]}
    assert set(neighbours) == {"db/wal.md", "db/fts.md"}
    assert neighbours["db/wal.md"]["summary"] == "Enable WAL and set a timeout."
    assert not vault.exists("db/backup")


def _commands_with_options(command, name: str) -> Iterator[tuple[str, set[str]]]:
    if subcommands := getattr(command, "commands", None):
        for sub_name, sub in subcommands.items():
            yield from _commands_with_options(sub, f"{name} {sub_name}")
    else:
        yield name, {
            option
            for parameter in command.params
            if parameter.param_type_name == "option"
            for option in (*parameter.opts, *parameter.secondary_opts)
            if option.startswith("--") and option not in ("--help", "--json")
        }


def test_cli_reference_lists_every_command_and_option():
    text = (
        find_bundled_skills_dir() / "using-kovara-knowledge/references/cli-reference.md"
    ).read_text(encoding="utf-8")
    commands = text.replace("\\\n", " ").splitlines()
    missing = []
    listed = dict(_commands_with_options(typer.main.get_command(app), "kovara-cli"))
    assert "--expected-hash" in listed["kovara-cli update"]
    del listed["kovara-cli ingest"]  # documented as an alias of `add`
    for name, options in listed.items():
        documented = " ".join(
            line for line in commands if line == name or line.startswith(f"{name} ")
        )
        if not documented:
            missing.append(name)
        missing += [f"{name} {o}" for o in sorted(options) if not re.search(rf"{o}(?![\w-])", documented)]
    assert missing == []


def test_lint_playbook_covers_every_issue_code():
    source = (Path(__file__).parent.parent / "src/kovara/lint.py").read_text(encoding="utf-8")
    playbook = (
        find_bundled_skills_dir() / "maintaining-kovara/references/lint-playbook.md"
    ).read_text(encoding="utf-8")
    codes = set(re.findall(r'code="([A-Z_]+)"', source))
    assert len(codes) > 10
    assert {code for code in codes if f"`{code}`" not in playbook} == set()


# --- the MCP server, as an app starts it --------------------------------------------------------


def test_claude_desktop_gets_a_config_that_works_without_a_shell(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, path=None: f"/home/me/.local/bin/{name}")
    report = install_skills_for_harnesses(["claude-desktop"], home=tmp_path, copy=True)
    assert report["harnesses"] == []
    assert not list(tmp_path.rglob("SKILL.md"))
    (app,) = report["mcp_only"]
    server = json.loads(app["mcp_snippet"])["mcpServers"]["kovara"]
    assert server == {"command": "/home/me/.local/bin/kovara-mcp", "args": ["--writable"]}
    assert "claude_desktop_config.json" in app["mcp_note"]
    assert install_skills_for_harnesses(["all"], home=tmp_path, copy=True, dry_run=True)["mcp_only"]
    assert not install_skills_for_harnesses(["codex"], home=tmp_path, copy=True, dry_run=True)["mcp_only"]


def _command(tmp_path: Path, monkeypatch, script: str) -> Path:
    folder = tmp_path / "bin"
    folder.mkdir()
    command = folder / "kovara-mcp"
    command.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path / "kovara"))
    return command


@pytest.mark.skipif(sys.platform == "win32", reason="shell script")
def test_verify_talks_to_the_installed_server(tmp_path: Path, monkeypatch):
    command = _command(tmp_path, monkeypatch, f'exec "{sys.executable}" -m kovara.mcp_server "$@"')
    monkeypatch.setattr(kovara.setup_check, "_path_of_apps", lambda: "/usr/bin:/bin")
    result = runner.invoke(app, ["setup", "--verify", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["works"] is True
    assert report["command"] == str(command)
    assert report["version"] == __version__
    assert report["tools"] == ["read_kb", "search_kb"]
    assert report["found_by_apps"] is False
    text = runner.invoke(app, ["setup", "--verify"]).output.replace("\n", " ")
    assert "full path" in text and str(command) in text.replace(" ", "")


@pytest.mark.skipif(sys.platform == "win32", reason="shell script")
def test_verify_says_why_the_server_does_not_start(tmp_path: Path, monkeypatch):
    _command(tmp_path, monkeypatch, 'echo "no such interpreter" >&2; exit 1')
    result = runner.invoke(app, ["setup", "--verify", "--json"])
    assert result.exit_code == 1
    report = json.loads(result.stdout)
    assert report["works"] is False
    assert "no such interpreter" in report["error"]


def test_verify_without_an_installed_server(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    result = runner.invoke(app, ["setup", "--verify", "--json"])
    assert result.exit_code == 1
    assert "not on your PATH" in json.loads(result.stdout)["error"]


def test_help_leads_from_deleting_to_archiving():
    """Agents that clear out notes read only this; 7 of 10 deleted them for good without it."""

    def help_for(*command: str) -> str:
        text = runner.invoke(app, [*command, "--help"]).stdout
        return " ".join(text.replace("│", " ").split())

    assert "Delete a note for good. To clear out old notes, use archive instead" in help_for()
    assert "Keep a note that anything still needs" in help_for("archive")
