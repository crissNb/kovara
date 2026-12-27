"""Which coding agent is running this command, by the environment variables that agents set."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

UNKNOWN_AGENT = "agent"

# As in Vercel's detect-agent. Outer agents come last: a tool started by another agent inherits
# the variables of both.
_MARKERS = {
    "CURSOR_AGENT": "cursor",
    "GEMINI_CLI": "gemini-cli",
    "CODEX_SANDBOX": "codex",
    "CODEX_CI": "codex",
    "CODEX_THREAD_ID": "codex",
    "ANTIGRAVITY_AGENT": "antigravity",
    "OPENCODE": "opencode",
    "CLAUDECODE": "claude-code",
    "COPILOT_CLI": "github-copilot",
    "COPILOT_AGENT_SESSION_ID": "github-copilot",
}
_VERSION_RE = re.compile(r"[_@/ ]v?\d.*$", re.DOTALL)


def known_name(by: str | None) -> str | None:
    """The name to record in a note, or None for a voter or author that nobody could tell apart."""
    name = (by or "").strip()
    return name if name and name != UNKNOWN_AGENT else None


def agent_from_client(name: str) -> str:
    """Agent behind an MCP client such as "codex-mcp-client" or "cursor-vscode"."""
    name = name.strip().lower()
    known = (agent for agent in _MARKERS.values() if name.startswith(agent))
    return next(known, name) or current_agent()


def current_agent(env: Mapping[str, str] | None = None) -> str:
    """Name such as "claude-code", without a version, or "agent" when it is not known."""
    env = os.environ if env is None else env
    if name := _VERSION_RE.sub("", env.get("AI_AGENT", "").strip()):
        return name
    return next((name for marker, name in _MARKERS.items() if env.get(marker)), UNKNOWN_AGENT)
