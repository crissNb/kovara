"""Adds or removes Kovara lifecycle hooks in the user-level config of each harness.

Only needed where no Kovara plugin is installed: the plugin bundle ships the same hooks for
Claude Code, Codex, Cursor and Copilot.
"""

from __future__ import annotations

import json
import re
import shlex
from importlib import resources
from pathlib import Path
from typing import Any

from kovara.markdown import atomic_write_text

HOOK_HARNESSES = ("claude-code", "codex", "opencode", "antigravity", "cursor", "copilot")

_CONFIG_PATHS = {
    "claude-code": ".claude/settings.json",
    "codex": ".codex/hooks.json",
    "opencode": ".config/opencode/plugins/kovara.js",
    "antigravity": ".gemini/config/hooks.json",
    "cursor": ".cursor/hooks.json",
    "copilot": ".copilot/hooks/kovara.json",
}
_OUR_COMMAND_RE = re.compile(r"kovara(?:-cli)?(?:\.exe)?['\"]? hook ")
_TIMEOUT_SECONDS = 10


def _nested(command: str, *, stop: bool) -> dict[str, list[dict]]:
    """Claude Code and Codex share this format."""

    def group(event: str, **extra: str) -> list[dict]:
        hook = {"type": "command", "command": f"{command} hook {event}", "timeout": _TIMEOUT_SECONDS}
        return [{**extra, "hooks": [hook]}]

    events = {
        "SessionStart": group("SessionStart", matcher="startup|clear|compact"),
        "PreCompact": group("PreCompact"),
    }
    return events | ({"Stop": group("Stop")} if stop else {})


def _flat(command: str, harness: str, events: dict[str, str], timeout_key: str) -> dict[str, list]:
    return {
        event: [{"command": f"{command} hook {name} --harness {harness}", timeout_key: _TIMEOUT_SECONDS}]
        for event, name in events.items()
    }


def _is_ours(entry: object) -> bool:
    return bool(_OUR_COMMAND_RE.search(json.dumps(entry)))


def _without_ours(events: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for event, entries in events.items():
        kept = [e for e in entries if not _is_ours(e)] if isinstance(entries, list) else entries
        if kept:
            cleaned[event] = kept
    return cleaned


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text) if text.strip() else {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not plain JSON, so it was left unchanged: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError(  # noqa: TRY004 - bad file content, not a caller mistake
            f"{path} has an unexpected structure, so it was left unchanged."
        )
    return data


def _updated(harness: str, data: dict[str, Any], command: str | None, stop: bool) -> dict[str, Any]:
    """Return the config with our hooks replaced, or removed when ``command`` is None."""
    if harness == "antigravity":
        data = {k: v for k, v in data.items() if k != "kovara"}
        if command:
            names = {"SessionStart": "SessionStart"} | ({"Stop": "Stop"} if stop else {})
            data["kovara"] = _flat(command, harness, names, "timeout")
        return data

    events = _without_ours(data.get("hooks", {}))
    base = {k: v for k, v in data.items() if k != "hooks"}
    if command:
        if harness in ("claude-code", "codex"):
            ours = _nested(command, stop=stop)
        else:
            stop_event = "stop" if harness == "cursor" else "agentStop"
            names = {"sessionStart": "sessionStart"} | ({stop_event: "stop"} if stop else {})
            ours = _flat(command, harness, names, "timeout" if harness == "cursor" else "timeoutSec")
            base = {"version": 1} | base
        for event, entries in ours.items():
            events[event] = events.get(event, []) + entries
    return base | ({"hooks": events} if events else {})


def _config_path(harness: str, home: Path | None) -> Path:
    path = (home or Path.home()) / _CONFIG_PATHS[harness]
    return path.resolve()  # write through symlinked dotfiles instead of replacing the link


def install_hooks(
    harness: str,
    *,
    command: str,
    home: Path | None = None,
    stop: bool = False,
    dry_run: bool = False,
) -> dict[str, str]:
    """Write Kovara hooks for one harness, keeping every other setting in the file."""
    path = _config_path(harness, home)
    if harness == "opencode":
        template = resources.files("kovara").joinpath("assets/opencode_plugin.js")
        new = template.read_text(encoding="utf-8").replace('"__KOVARA_CLI__"', json.dumps(command))
        old = path.read_text(encoding="utf-8") if path.is_file() else None
        changed = new != old
    else:
        before = _load(path)
        after = _updated(harness, before, shlex.quote(command), stop)
        new = json.dumps(after, indent=2, ensure_ascii=False) + "\n"
        changed = after != before
    if not changed:
        return {"path": str(path), "action": "unchanged"}
    if dry_run:
        return {"path": str(path), "action": "dry-run:write"}
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, new)
    return {"path": str(path), "action": "written"}


def remove_hooks(harness: str, *, home: Path | None = None, dry_run: bool = False) -> dict[str, str]:
    """Remove only what :func:`install_hooks` added."""
    path = _config_path(harness, home)
    if not path.is_file():
        return {"path": str(path), "action": "unchanged"}
    if harness == "opencode":
        remaining: dict[str, Any] = {}
    else:
        before = _load(path)
        remaining = _updated(harness, before, None, False)
        if remaining == before:
            return {"path": str(path), "action": "unchanged"}
    if dry_run:
        return {"path": str(path), "action": "dry-run:remove"}
    if set(remaining) <= {"version"}:
        path.unlink()
    else:
        atomic_write_text(path, json.dumps(remaining, indent=2, ensure_ascii=False) + "\n")
    return {"path": str(path), "action": "removed"}
