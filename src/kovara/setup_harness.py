"""Cross-harness installer for Kovara skills and MCP configuration snippets."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from kovara.hook_setup import install_hooks

SKILL_NAMES = ("using-kovara-knowledge", "maintaining-kovara")


@dataclass(slots=True)
class HarnessTarget:
    name: str
    skills_dir: Path
    mcp_note: str
    mcp_snippet: str


def find_bundled_skills_dir() -> Path | None:
    """Locate the bundled skills directory from either the repo checkout or installed package."""
    here = Path(__file__).resolve()
    repo_root = here.parent.parent.parent
    candidates = [
        here.parent / "skills",
        repo_root / "plugins" / "kovara" / "skills",
        repo_root / "skills",
    ]
    for cand in candidates:
        if cand.is_dir() and any((cand / s / "SKILL.md").is_file() for s in SKILL_NAMES):
            return cand
    return None


def _mcp_command_hint() -> str:
    found = shutil.which("kovara-mcp")
    return found or "kovara-mcp"


def get_harness_targets(home: Path | None = None) -> dict[str, HarnessTarget]:
    user_home = (home or Path.home()).expanduser().resolve()
    mcp_cmd = _mcp_command_hint()

    return {
        "claude-code": HarnessTarget(
            name="claude-code",
            skills_dir=user_home / ".claude" / "skills",
            mcp_note=(
                "Install as a Claude Code plugin (`claude plugin marketplace add crissNb/kovara && "
                "claude plugin install kovara@kovara`) or register MCP directly:"
            ),
            mcp_snippet=f"claude mcp add -s user kovara -- {mcp_cmd}",
        ),
        "codex": HarnessTarget(
            name="codex",
            skills_dir=user_home / ".agents" / "skills",
            mcp_note=(
                "Install via Codex marketplace (`codex plugin marketplace add "
                "https://github.com/crissNb/kovara.git`), or register via `codex mcp add kovara "
                f"-- {mcp_cmd}` / ~/.codex/config.toml:"
            ),
            mcp_snippet=f'[mcp_servers.kovara]\ncommand = "{mcp_cmd}"\nargs = []',
        ),
        "opencode": HarnessTarget(
            name="opencode",
            skills_dir=user_home / ".config" / "opencode" / "skills",
            mcp_note=(
                f"Register MCP (`opencode mcp add kovara --global -- {mcp_cmd}`) or add OpenCode "
                "v2 config to ~/.config/opencode/opencode.json:"
            ),
            mcp_snippet=(
                '{\n'
                '  "$schema": "https://opencode.ai/config.json",\n'
                '  "mcp": {\n'
                '    "servers": {\n'
                '      "kovara": {\n'
                '        "type": "local",\n'
                f'        "command": ["{mcp_cmd}"]\n'
                '      }\n'
                '    }\n'
                '  },\n'
                '  "permissions": [\n'
                '    {\n'
                '      "action": "skill",\n'
                '      "resource": "maintaining-kovara",\n'
                '      "effect": "ask"\n'
                '    }\n'
                '  ]\n'
                '}'
            ),
        ),
        "antigravity": HarnessTarget(
            name="antigravity",
            skills_dir=user_home / ".gemini" / "config" / "skills",
            mcp_note=(
                "Install as a plugin (`agy plugin install ./plugins/kovara`) or add to "
                "~/.gemini/config/mcp_config.json:"
            ),
            mcp_snippet=(
                '{\n'
                '  "mcpServers": {\n'
                '    "kovara": {\n'
                f'      "command": "{mcp_cmd}",\n'
                '      "args": []\n'
                '    }\n'
                '  }\n'
                '}'
            ),
        ),
        "cursor": HarnessTarget(
            name="cursor",
            skills_dir=user_home / ".cursor" / "skills",
            mcp_note="Install from .cursor-plugin/marketplace.json or add to ~/.cursor/mcp.json:",
            mcp_snippet=(
                '{\n'
                '  "mcpServers": {\n'
                '    "kovara": {\n'
                f'      "command": "{mcp_cmd}",\n'
                '      "args": []\n'
                '    }\n'
                '  }\n'
                '}'
            ),
        ),
        "copilot": HarnessTarget(
            name="copilot",
            skills_dir=user_home / ".copilot" / "skills",
            mcp_note="Install via .github/plugin/marketplace.json or add to .vscode/mcp.json:",
            mcp_snippet=(
                '{\n'
                '  "servers": {\n'
                '    "kovara": {\n'
                '      "type": "stdio",\n'
                f'      "command": "{mcp_cmd}",\n'
                '      "args": [],\n'
                '      "env": { "KOVARA_CWD": "${workspaceFolder}" }\n'
                '    }\n'
                '  }\n'
                '}'
            ),
        ),
    }


def install_skills_for_harnesses(
    harnesses: list[str],
    *,
    copy: bool | None = None,
    with_hooks: bool = False,
    stop_hook: bool = False,
    dry_run: bool = False,
    home: Path | None = None,
    skills_source: Path | None = None,
) -> dict:
    """Install (symlink or copy) Kovara skills into the selected agent harness directories."""
    src_root = skills_source or find_bundled_skills_dir()
    if src_root is None or not src_root.is_dir():
        raise FileNotFoundError(
            "Could not locate bundled Kovara skills directory. Run from a Kovara checkout or "
            "reinstall the kovara package."
        )
    use_copy = ("site-packages" in str(src_root)) if copy is None else copy

    targets = get_harness_targets(home=home)
    if "all" in harnesses:
        selected = list(targets.values())
    else:
        unknown = [h for h in harnesses if h not in targets]
        if unknown:
            raise ValueError(
                f"Unknown harness(es): {', '.join(unknown)}. "
                f"Valid choices: {', '.join(targets)}, all"
            )
        selected = [targets[h] for h in harnesses]

    results: list[dict] = []
    for target in selected:
        installed_skills: list[dict] = []
        for skill_name in SKILL_NAMES:
            src_skill = src_root / skill_name
            if not src_skill.is_dir():
                continue
            dst_skill = target.skills_dir / skill_name
            action = "copy" if use_copy else "symlink"
            if not dry_run:
                target.skills_dir.mkdir(parents=True, exist_ok=True)
                if dst_skill.is_symlink() or dst_skill.is_file():
                    dst_skill.unlink()
                elif dst_skill.is_dir():
                    shutil.rmtree(dst_skill)
                if use_copy:
                    shutil.copytree(src_skill, dst_skill)
                else:
                    dst_skill.symlink_to(src_skill.resolve(), target_is_directory=True)
            installed_skills.append(
                {
                    "skill": skill_name,
                    "source": str(src_skill),
                    "destination": str(dst_skill),
                    "action": f"dry-run:{action}" if dry_run else action,
                }
            )
        result = {
            "harness": target.name,
            "skills_dir": str(target.skills_dir),
            "skills": installed_skills,
            "mcp_note": target.mcp_note,
            "mcp_snippet": target.mcp_snippet,
        }
        if with_hooks or stop_hook:
            try:
                result["hooks"] = install_hooks(
                    target.name,
                    command=shutil.which("kovara-cli") or "kovara-cli",
                    home=home,
                    stop=stop_hook,
                    dry_run=dry_run,
                )
            except (OSError, ValueError) as exc:  # keep going with the other harnesses
                result["hooks"] = {"action": "failed", "error": str(exc)}
        results.append(result)

    return {"dry_run": dry_run, "harnesses": results}
