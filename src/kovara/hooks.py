"""Answers lifecycle hooks of coding agents in the exact shape each harness expects.

A broken hook must never get in the way of a session: every failure results in no output.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kovara.config import KovaraConfig
from kovara.git_vault import clean_git_env
from kovara.prime import build_brief
from kovara.services import Services
from kovara.workspace import detect_workspace

logger = logging.getLogger(__name__)

HARNESSES = ("auto", "claude", "codex", "cursor", "copilot", "antigravity")

COMPACT_NOTE = (
    "Keep in the summary: paths of Kovara notes that were used and whether they proved right, and "
    "any decision or lesson from this session that has not been saved to Kovara yet."
)
_NUDGE_MARK = "Kovara check:"
_NOTE_READ_RE = re.compile(
    r'"(?:tool_?)?name"\s*:\s*"[^"]*read_kb"|kovara(?:-cli)? read (?!<)\S', re.IGNORECASE
)
# "<" excludes the placeholder commands in the skill text itself
_VOTED_RE = re.compile(r"kovara(?:-cli)? vote (?:up|down) (?!<)\S")
_SAVED_RE = re.compile(r"kovara(?:-cli)? (?:add|ingest|update|link) (?!<)\S")
_CHANGED_LINES_RE = re.compile(r"(\d+) (?:insertion|deletion)")
_SUBSTANTIAL_DIFF = 40
_MAX_TRANSCRIPT_BYTES = 20_000_000


def read_stdin() -> str:
    return "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()


def _detect_harness(payload: dict[str, Any]) -> str:
    if "workspacePaths" in payload or "conversationId" in payload:
        return "antigravity"
    if "cursor_version" in payload or "workspace_roots" in payload:
        return "cursor"
    if "sessionId" in payload:
        return "copilot"
    return "claude"  # Codex accepts the same input and output


def _first(payload: dict[str, Any], *keys: str) -> Any:
    return next((payload[k] for k in keys if payload.get(k)), None)


def _payload_cwd(payload: dict[str, Any]) -> str | None:
    roots = _first(payload, "workspacePaths", "workspace_roots")
    candidate = _first(payload, "cwd") or (roots[0] if isinstance(roots, list) else None)
    return candidate if isinstance(candidate, str) and Path(candidate).is_dir() else None


def _session_start(harness: str, payload: dict[str, Any], config: KovaraConfig) -> object:
    cwd = _payload_cwd(payload)
    index = Services.build(config).index
    brief = build_brief(index, detect_workspace(cwd) if cwd else None)
    if not brief:
        return None
    if harness == "cursor":
        return {"additional_context": brief}
    if harness == "copilot":
        return {"additionalContext": brief}
    if harness == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": brief}}]}
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": brief}}


def _pre_compact(harness: str, payload: dict[str, Any], config: KovaraConfig) -> object:
    # Claude Code adds plain stdout to its summary instructions; Codex ignores it, others only
    # observe compaction
    return COMPACT_NOTE if harness in ("claude", "codex") else None


def _changed_lines(cwd: str | None) -> int:
    if cwd is None:
        return 0
    try:
        proc = subprocess.run(
            ["git", "diff", "HEAD", "--shortstat"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=clean_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    return sum(int(n) for n in _CHANGED_LINES_RE.findall(proc.stdout))


def _stop(harness: str, payload: dict[str, Any], config: KovaraConfig) -> object:
    looping = _first(
        payload, "stop_hook_active", "stopHookActive", "continuationActive", "loop_count"
    )
    unfinished = payload.get("fullyIdle") is False or payload.get("status", "completed") != "completed"
    transcript = _first(payload, "transcript_path", "transcriptPath")
    if looping or unfinished or not isinstance(transcript, str):
        return None
    path = Path(transcript).expanduser()
    if path.stat().st_size > _MAX_TRANSCRIPT_BYTES:
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    if _NUDGE_MARK in text:
        return None

    asks: list[str] = []
    if _NOTE_READ_RE.search(text) and not _VOTED_RE.search(text):
        asks.append(
            "notes were read but not rated; if one proved right or wrong here, run "
            "`kovara-cli vote up|down PATH --reason WHY`"
        )
    if not _SAVED_RE.search(text) and _changed_lines(_payload_cwd(payload)) >= _SUBSTANTIAL_DIFF:
        asks.append(
            "if this work produced a decision or pitfall that the code does not show, save it with "
            "the using-kovara-knowledge skill"
        )
    if not asks:
        return None
    reason = f"{_NUDGE_MARK} {'; '.join(asks)}. Otherwise finish; no reply about this is needed."
    if harness == "cursor":
        return {"followup_message": reason}
    return {"decision": "continue" if harness == "antigravity" else "block", "reason": reason}


_HANDLERS: dict[str, Callable[[str, dict[str, Any], KovaraConfig], object]] = {
    "sessionstart": _session_start,
    "precompact": _pre_compact,
    "stop": _stop,
    "agentstop": _stop,
}


def run_hook(
    event: str, stdin: str, *, harness: str = "auto", config: KovaraConfig | None = None
) -> str:
    """Return what the hook should print. Never raises."""
    result: object = None
    try:
        parsed = json.loads(stdin) if stdin.strip() else {}
        payload = parsed if isinstance(parsed, dict) else {}
        if harness == "auto":
            harness = _detect_harness(payload)
        handler = _HANDLERS.get(re.sub(r"[-_]", "", event).lower())
        if handler is not None:
            result = handler(harness, payload, config or KovaraConfig.load())
    except Exception:
        logger.debug("Kovara hook %s failed", event, exc_info=True)
    if isinstance(result, str):
        return result
    if result is None:
        # These harnesses parse stdout, so silence is an empty object
        return "{}" if harness in ("cursor", "copilot", "antigravity") else ""
    return json.dumps(result, ensure_ascii=False)
