"""Tests validating Kovara Agent Skills against best practices and cross-harness setup."""

from __future__ import annotations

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
        # Keep core SKILL.md lean (< 200 lines, well below 500-line ceiling)
        assert len(lines) < 200
        # Verify progressive disclosure references exist and links resolve
        refs = re.findall(r"\]\((references/[^)]+)\)", body)
        assert len(refs) >= 2
        for rel in refs:
            assert (sdir / rel).is_file(), f"Missing referenced file {rel} in {name}"

    # maintaining-kovara must disable automatic model invocation across harnesses
    maint_dir = skills_root / "maintaining-kovara"
    maint_meta, _, _ = _load_skill(maint_dir)
    assert maint_meta.get("disable-model-invocation") is True

    codex_sidecar = maint_dir / "agents" / "openai.yaml"
    assert codex_sidecar.is_file()
    codex_cfg = yaml.safe_load(codex_sidecar.read_text(encoding="utf-8"))
    assert codex_cfg["policy"]["allow_implicit_invocation"] is False


def test_setup_installs_skills_for_all_harnesses(tmp_path: Path):
    fake_home = tmp_path / "home"
    report = install_skills_for_harnesses(["all"], copy=True, dry_run=False, home=fake_home)
    names = {h["harness"] for h in report["harnesses"]}
    assert names == {"claude-code", "codex", "opencode", "antigravity"}

    assert (fake_home / ".claude" / "skills" / "using-kovara-knowledge" / "SKILL.md").is_file()
    assert (fake_home / ".claude" / "skills" / "maintaining-kovara" / "SKILL.md").is_file()
    assert (
        fake_home / ".agents" / "skills" / "maintaining-kovara" / "agents" / "openai.yaml"
    ).is_file()
    assert (
        fake_home / ".config" / "opencode" / "skills" / "using-kovara-knowledge" / "SKILL.md"
    ).is_file()
    assert (
        fake_home / ".gemini" / "antigravity" / "skills" / "maintaining-kovara" / "SKILL.md"
    ).is_file()
