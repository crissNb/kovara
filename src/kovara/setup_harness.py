"""Cross-harness installer for Kovara skills and MCP configuration snippets."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from kovara.hook_setup import install_hooks, remove_hooks

SKILL_NAMES = ("using-kovara-knowledge", "maintaining-kovara")
CLAUDE_DESKTOP = "claude-desktop"


@dataclass(slots=True)
class HarnessTarget:
    name: str
    skills_dir: Path
    mcp_note: str
    mcp_snippet: str
    install_commands: tuple[str, ...] = ()  # native plugin install, preferred over setup
    old_skills_dir: Path | None = None  # used by earlier versions and read before skills_dir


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
    # Codex, OpenCode, Antigravity, Cursor and Copilot all read this folder, so one copy is enough
    shared = user_home / ".agents" / "skills"

    return {
        "claude-code": HarnessTarget(
            name="claude-code",
            skills_dir=user_home / ".claude" / "skills",
            install_commands=(
                "claude plugin marketplace add crissNb/kovara",
                "claude plugin install kovara@kovara",
            ),
            mcp_note="Or register only the MCP server:",
            mcp_snippet=f"claude mcp add -s user kovara -- {mcp_cmd}",
        ),
        "codex": HarnessTarget(
            name="codex",
            skills_dir=shared,
            install_commands=(
                "codex plugin marketplace add https://github.com/crissNb/kovara.git",
                "codex plugin add kovara@kovara",
            ),
            mcp_note="Or register only the MCP server in ~/.codex/config.toml:",
            mcp_snippet=f'[mcp_servers.kovara]\ncommand = "{mcp_cmd}"\nargs = []',
        ),
        "opencode": HarnessTarget(
            name="opencode",
            skills_dir=shared,
            old_skills_dir=user_home / ".config" / "opencode" / "skills",
            mcp_note="Register the MCP server in ~/.config/opencode/opencode.json:",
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
            skills_dir=shared,
            old_skills_dir=user_home / ".gemini" / "config" / "skills",
            install_commands=(
                "agy plugin install https://github.com/crissNb/kovara",
            ),
            mcp_note="Or add the MCP server to ~/.gemini/config/mcp_config.json:",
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
            skills_dir=shared,
            old_skills_dir=user_home / ".cursor" / "skills",
            mcp_note="Add the MCP server to ~/.cursor/mcp.json:",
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
            skills_dir=shared,
            old_skills_dir=user_home / ".copilot" / "skills",
            install_commands=(
                "copilot plugin marketplace add crissNb/kovara",
                "copilot plugin install kovara@kovara",
            ),
            mcp_note="Or add the MCP server to .vscode/mcp.json:",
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


def _mcp_only(harnesses: list[str]) -> list[dict]:
    """Apps that cannot run kovara-cli or read skills, so they get the tools that write."""
    if not {"all", CLAUDE_DESKTOP} & set(harnesses):
        return []
    server = {"command": _mcp_command_hint(), "args": ["--writable"]}
    return [
        {
            "harness": CLAUDE_DESKTOP,
            "mcp_note": "Add the MCP server to claude_desktop_config.json "
            "(Settings > Developer > Edit Config), then restart Claude:",
            "mcp_snippet": json.dumps({"mcpServers": {"kovara": server}}, indent=2),
        }
    ]


def _select(harnesses: list[str], home: Path | None) -> list[HarnessTarget]:
    targets = get_harness_targets(home=home)
    harnesses = [h for h in harnesses if h != CLAUDE_DESKTOP]
    if "all" in harnesses:
        return list(targets.values())
    if unknown := [h for h in harnesses if h not in targets]:
        raise ValueError(
            f"Unknown harness(es): {', '.join(unknown)}. Valid choices: "
            f"{', '.join(targets)}, {CLAUDE_DESKTOP}, all"
        )
    return [targets[h] for h in harnesses]


def _is_ours(folder: Path) -> bool:
    """Whether Kovara put this skill here, rather than the user writing one with the same name."""
    if folder.is_symlink() and not folder.exists():
        return "kovara" in str(folder.readlink())
    try:
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return False
    return f"name: {folder.name}\n" in text and "author: crissNb\n" in text


def _remove(folder: Path) -> None:
    if folder.is_symlink():
        folder.unlink()
    else:
        shutil.rmtree(folder)


def _same_files(a: Path, b: Path) -> bool:
    def contents(root: Path) -> dict[str, bytes]:
        return {
            str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
        }

    return contents(a) == contents(b)


def _bundled_skills(source: Path | None = None) -> Path:
    found = source or find_bundled_skills_dir()
    if found is None or not found.is_dir():
        raise FileNotFoundError(
            "Could not locate bundled Kovara skills directory. Run from a Kovara checkout or "
            "reinstall the kovara package."
        )
    return found


def _install_skill(source: Path, destination: Path, *, copy: bool, dry_run: bool) -> str:
    exists = destination.exists() or destination.is_symlink()
    if exists and not _is_ours(destination):
        return "skipped: not installed by Kovara"
    if exists:
        linked = destination.is_symlink() and destination.resolve() == source.resolve()
        copied = not destination.is_symlink() and _same_files(source, destination)
        if copied if copy else linked:
            return "unchanged"
    action = "copy" if copy else "symlink"
    if dry_run:
        return f"dry-run:{action}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if exists:
        _remove(destination)
    if copy:
        shutil.copytree(source, destination)
    else:
        destination.symlink_to(source.resolve(), target_is_directory=True)
    return action


def _remove_skills(folder: Path | None, *, dry_run: bool) -> list[str]:
    if folder is None:
        return []
    ours = [folder / name for name in SKILL_NAMES if _is_ours(folder / name)]
    if not dry_run:
        for skill in ours:
            _remove(skill)
    return [str(skill) for skill in ours]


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
    source = _bundled_skills(skills_source)
    use_copy = ("site-packages" in str(source)) if copy is None else copy

    done: dict[Path, str] = {}  # several harnesses share one folder
    results: list[dict] = []
    for target in _select(harnesses, home):
        skills: list[dict] = []
        for name in SKILL_NAMES:
            destination = target.skills_dir / name
            if destination not in done:
                done[destination] = _install_skill(
                    source / name, destination, copy=use_copy, dry_run=dry_run
                )
            skills.append(
                {
                    "skill": name,
                    "source": str(source / name),
                    "destination": str(destination),
                    "action": done[destination],
                }
            )
        result = {
            "harness": target.name,
            "skills_dir": str(target.skills_dir),
            "skills": skills,
            "removed_old_copies": _remove_skills(target.old_skills_dir, dry_run=dry_run),
            "install_commands": list(target.install_commands),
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

    return {
        "dry_run": dry_run,
        "commands": _find_commands(),
        "harnesses": results,
        "mcp_only": _mcp_only(harnesses),
    }


def uninstall_from_harnesses(
    harnesses: list[str], *, dry_run: bool = False, home: Path | None = None
) -> dict:
    """Remove the skills and hooks that setup installed, and nothing else."""
    selected = _select(harnesses, home)
    names = {t.name for t in selected}
    results: list[dict] = []
    for target in selected:
        others = [
            t.name
            for t in get_harness_targets(home=home).values()
            if t.skills_dir == target.skills_dir and t.name not in names
        ]
        removed = _remove_skills(target.old_skills_dir, dry_run=dry_run)
        if others:
            skills = f"kept: also used by {', '.join(others)}"
        else:
            removed += _remove_skills(target.skills_dir, dry_run=dry_run)
            skills = "removed"
        try:
            hooks = remove_hooks(target.name, home=home, dry_run=dry_run)
        except (OSError, ValueError) as exc:  # keep going with the other harnesses
            hooks = {"action": "failed", "error": str(exc)}
        results.append(
            {"harness": target.name, "skills": skills, "removed": removed, "hooks": hooks}
        )
    return {"dry_run": dry_run, "harnesses": results}


def _find_commands() -> dict[str, str | None]:
    return {name: shutil.which(name) for name in ("kovara-mcp", "kovara-cli")}


def setup_status(*, home: Path | None = None, skills_source: Path | None = None) -> dict:
    """What setup has installed. Skills and hooks that come from a plugin are not visible here."""
    source = _bundled_skills(skills_source)
    results: list[dict] = []
    for target in get_harness_targets(home=home).values():
        found = [target.skills_dir / name for name in SKILL_NAMES]
        if not all((skill / "SKILL.md").is_file() for skill in found):
            skills = "missing"
        elif all(_same_files(source / skill.name, skill) for skill in found):
            skills = "current"
        else:
            skills = "outdated"
        old = target.old_skills_dir
        try:
            hooks = remove_hooks(target.name, home=home, dry_run=True)
            installed = "missing" if hooks["action"] == "unchanged" else "installed"
        except (OSError, ValueError) as exc:
            installed = f"unreadable: {exc}"
        results.append(
            {
                "harness": target.name,
                "skills": skills,
                "skills_dir": str(target.skills_dir),
                "old_copies": [
                    str(old / name) for name in SKILL_NAMES if old and _is_ours(old / name)
                ],
                "hooks": installed,
            }
        )
    return {"commands": _find_commands(), "harnesses": results}
