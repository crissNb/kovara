"""Schema and packaging tests for Claude Code, Codex, Agent Plugins v1.1.0, Cursor, Copilot, and Antigravity."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from kovara import __version__
from kovara.setup_harness import find_bundled_skills_dir

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugins" / "kovara"
_KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _load_json(path: Path) -> dict:
    assert path.is_file(), f"Missing manifest: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def _project_version() -> str:
    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(pyproj["project"]["version"])


def test_version_license_and_no_escaping_symlinks():
    assert (REPO_ROOT / "LICENSE").is_file()
    version = _project_version()

    manifest_paths = [
        PLUGIN_DIR / "plugin.json",
        PLUGIN_DIR / ".claude-plugin" / "plugin.json",
        PLUGIN_DIR / ".codex-plugin" / "plugin.json",
        PLUGIN_DIR / ".cursor-plugin" / "plugin.json",
        PLUGIN_DIR / ".antigravity-plugin" / "plugin.json",
    ]
    for path in manifest_paths:
        data = _load_json(path)
        assert data["name"] == "kovara", path
        assert data["version"] == version, path

    marketplaces = [
        REPO_ROOT / ".claude-plugin" / "marketplace.json",
        REPO_ROOT / ".cursor-plugin" / "marketplace.json",
        REPO_ROOT / ".github" / "plugin" / "marketplace.json",
    ]
    for path in marketplaces:
        data = _load_json(path)
        found = [data.get("metadata", {}).get("version"), data["plugins"][0].get("version")]
        assert {v for v in found if v} == {version}, path
    assert __version__ == version

    # The same facts everywhere; a manifest format that lacks a field is named here
    main = _load_json(manifest_paths[0])
    for path in manifest_paths[1:]:
        data = _load_json(path)
        for field in ("description", "homepage", "repository", "license", "keywords"):
            assert data.get(field) == main[field], (path, field)
        assert data["author"] == main["author"], path
    for path in marketplaces:
        assert _load_json(path)["plugins"][0]["description"] == main["description"], path

    # Zero symlinks inside plugins/kovara/ so cache copiers & Windows checkouts never break
    for item in PLUGIN_DIR.rglob("*"):
        assert not item.is_symlink(), f"Symlink not allowed inside plugin bundle: {item}"

    # Wheel force-include maps existing bundled skills directory
    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    force_inc = pyproj["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    skills_src = next(k for k, v in force_inc.items() if v == "kovara/skills")
    assert (REPO_ROOT / skills_src / "using-kovara-knowledge" / "SKILL.md").is_file()
    assert (REPO_ROOT / skills_src / "maintaining-kovara" / "SKILL.md").is_file()
    assert find_bundled_skills_dir() is not None


def test_agent_plugins_v1_1_0_strict_closed_schema():
    plugin = _load_json(PLUGIN_DIR / "plugin.json")
    assert plugin["$schema"] == "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"
    assert _KEBAB_RE.match(plugin["name"]) and len(plugin["name"]) <= 64
    allowed_top = {
        "$schema",
        "name",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "keywords",
        "extensions",
    }
    assert set(plugin).issubset(allowed_top)
    assert not ({"skills", "mcpServers", "displayName", "interface"} & set(plugin))
    assert set(plugin["author"]).issubset({"name", "email", "url"})

    mcp = _load_json(PLUGIN_DIR / "mcp.json")
    assert mcp["$schema"] == "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json"
    assert set(mcp) == {"$schema", "mcpServers"}
    srv = mcp["mcpServers"]["kovara"]
    assert set(srv).issubset({"type", "command", "args", "env", "cwd", "extensions"})
    assert srv["type"] == "stdio"
    assert srv["command"] == "kovara-mcp"
    assert isinstance(srv["args"], list)


def test_claude_code_marketplace_and_plugin():
    mkt = _load_json(REPO_ROOT / ".claude-plugin" / "marketplace.json")
    assert mkt["name"] == "kovara"
    assert mkt["owner"]["name"]
    assert len(mkt["plugins"]) == 1
    entry = mkt["plugins"][0]
    source = entry["source"]
    assert source.startswith("./") and source not in (".", "./") and ".." not in source
    assert (REPO_ROOT / source / ".claude-plugin" / "plugin.json").is_file()
    assert entry.get("strict", True) is True

    # .claude-plugin/ inside plugin must contain ONLY plugin.json
    claude_meta_dir = PLUGIN_DIR / ".claude-plugin"
    assert [p.name for p in claude_meta_dir.iterdir()] == ["plugin.json"]
    plugin = _load_json(claude_meta_dir / "plugin.json")
    assert "skills" not in plugin
    assert "mcpServers" not in plugin

    # Wrapped .mcp.json at plugin root
    dot_mcp = _load_json(PLUGIN_DIR / ".mcp.json")
    assert "mcpServers" in dot_mcp
    assert dot_mcp["mcpServers"]["kovara"]["command"] == "kovara-mcp"


def test_codex_marketplace_and_plugin():
    mkt = _load_json(REPO_ROOT / ".agents" / "plugins" / "marketplace.json")
    assert mkt["name"] == "kovara"
    assert mkt["interface"]["displayName"] == "Kovara"
    entry = mkt["plugins"][0]
    src = entry["source"]
    assert src["source"] == "local"
    # Regression guard for codex-rs resolve_plugin_source_path() rejecting "./"
    assert src["path"].startswith("./")
    assert src["path"].removeprefix("./").strip("/") != ""
    assert ".." not in src["path"]
    target_dir = REPO_ROOT / src["path"]
    assert (target_dir / "plugin.json").is_file()
    assert (target_dir / ".codex-plugin" / "plugin.json").is_file()
    assert entry["policy"]["installation"] in {
        "AVAILABLE",
        "INSTALLED_BY_DEFAULT",
        "NOT_AVAILABLE",
    }
    assert entry["policy"]["authentication"] in {"ON_INSTALL", "ON_USE"}

    codex_plugin = _load_json(PLUGIN_DIR / ".codex-plugin" / "plugin.json")
    assert codex_plugin["skills"].startswith("./")
    assert (PLUGIN_DIR / codex_plugin["skills"]).is_dir()
    assert codex_plugin["mcpServers"].startswith("./")
    assert (PLUGIN_DIR / codex_plugin["mcpServers"]).is_file()
    # The documented values; the skills write through kovara-cli
    assert set(codex_plugin["interface"]["capabilities"]) == {"Read", "Write"}
    logo_rel = codex_plugin["interface"]["logo"]
    assert logo_rel.startswith("./") and (PLUGIN_DIR / logo_rel).is_file()


def test_cursor_copilot_and_antigravity_manifests():
    for rel in (".cursor-plugin/marketplace.json", ".github/plugin/marketplace.json"):
        mkt = _load_json(REPO_ROOT / rel)
        src = mkt["plugins"][0]["source"]
        assert (REPO_ROOT / src).resolve() == PLUGIN_DIR.resolve()

    cursor_p = _load_json(PLUGIN_DIR / ".cursor-plugin" / "plugin.json")
    assert cursor_p["name"] == "kovara"
    assert (PLUGIN_DIR / cursor_p["logo"]).is_file()

    ag_p = _load_json(PLUGIN_DIR / ".antigravity-plugin" / "plugin.json")
    assert ag_p["name"] == "kovara"
    assert (PLUGIN_DIR / ag_p["logo"]).is_file()
    assert 1 <= len(ag_p["suggestedPrompts"]) <= 3

    ag_mcp = _load_json(PLUGIN_DIR / "mcp_config.json")
    assert ag_mcp["mcpServers"]["kovara"]["command"] == "kovara-mcp"


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not installed")
def test_live_claude_plugin_validate():
    for target in (str(REPO_ROOT), str(PLUGIN_DIR)):
        proc = subprocess.run(
            ["claude", "plugin", "validate", target],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"claude plugin validate failed for {target}:\n{proc.stdout}\n{proc.stderr}"


@pytest.mark.skipif(shutil.which("agy") is None, reason="agy CLI not installed")
def test_live_agy_plugin_validate():
    proc = subprocess.run(
        ["agy", "plugin", "validate", str(PLUGIN_DIR)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"agy plugin validate failed:\n{proc.stdout}\n{proc.stderr}"
    assert "skills 2" in proc.stdout
    assert "mcpServers 1" in proc.stdout


def test_mcp_dependency_floor_matches_the_imported_sdk_api():
    """`mcp.server.mcpserver` only exists in SDK v2, so v1 must not satisfy the requirement."""
    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    spec = next(d for d in pyproj["project"]["dependencies"] if d.startswith("mcp"))
    requirement = Requirement(spec)
    assert not requirement.specifier.contains("1.28.0")
    assert requirement.specifier.contains("2.4.1")
    assert not requirement.specifier.contains("3.0.0")
