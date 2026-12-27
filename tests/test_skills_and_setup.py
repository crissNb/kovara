"""Tests validating Kovara Agent Skills against best practices and cross-harness setup."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from kovara.setup_harness import find_bundled_skills_dir, install_skills_for_harnesses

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
    assert (
        fake_home / ".config" / "opencode" / "skills" / "using-kovara-knowledge" / "SKILL.md"
    ).is_file()
    assert (
        fake_home / ".gemini" / "config" / "skills" / "maintaining-kovara" / "SKILL.md"
    ).is_file()
    assert (fake_home / ".cursor" / "skills" / "using-kovara-knowledge" / "SKILL.md").is_file()
    assert (fake_home / ".copilot" / "skills" / "using-kovara-knowledge" / "SKILL.md").is_file()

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
