"""Checks that the MCP server starts the way agents start it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

import anyio

_SECONDS = 20
# What macOS gives apps that were opened from the Dock; they do not read the shell's settings
_MACOS_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def _path_of_apps() -> str:
    if sys.platform != "darwin":
        return os.environ.get("PATH", "")
    try:
        run = subprocess.run(
            ["launchctl", "getenv", "PATH"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return _MACOS_PATH
    return run.stdout.strip() or _MACOS_PATH


async def _handshake(command: str, path: str, errors) -> tuple[str | None, list[str]]:
    from mcp import Client, StdioServerParameters, stdio_client

    env = {k: v for k, v in os.environ.items() if k.startswith("KOVARA_")} | {"PATH": path}
    server = stdio_client(StdioServerParameters(command=command, env=env), errlog=errors)
    with anyio.fail_after(_SECONDS):
        async with Client(server) as client:
            tools = await client.list_tools()
            await client.call_tool("search_kb", {"query": "kovara"})
            info = client.server_info
            return info.version if info else None, sorted(tool.name for tool in tools.tools)


def verify_server() -> dict:
    """Start ``kovara-mcp`` with the environment of a desktop app and make one search."""
    command = shutil.which("kovara-mcp")
    if command is None:
        problem = (
            "kovara-mcp is not on your PATH. Install Kovara with `uv tool install .`, then run "
            "`uv tool update-shell`."
        )
        return {"works": False, "command": None, "error": problem}
    path = _path_of_apps()
    report: dict = {
        "works": True,
        "command": command,
        "found_by_apps": shutil.which("kovara-mcp", path=path) is not None,
    }
    start = time.perf_counter()
    with tempfile.TemporaryFile("w+", encoding="utf-8") as errors:
        try:
            report["version"], report["tools"] = anyio.run(_handshake, command, path, errors)
            report["milliseconds"] = round((time.perf_counter() - start) * 1000)
        except Exception as exc:  # noqa: BLE001 - whatever goes wrong here is the answer
            errors.seek(0)
            said = errors.read().strip().splitlines()[-5:]
            report |= {"works": False, "error": "\n".join(said) or f"{type(exc).__name__}: {exc}"}
    return report
