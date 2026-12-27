"""Start Claude Code with a plugin in a throwaway vault and repository."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.models import Origin
from kovara.vault import Vault

PLUGIN = Path(__file__).resolve().parent.parent.parent / "plugins" / "kovara"
REPO = "github.com/acme/shop"
FILES = {
    "package.json": '{"name": "shop", "scripts": {"dev": "node src/server.js", "test": "vitest"}}\n',
    "src/server.js": "import http from 'node:http';\nhttp.createServer().listen(4310);\n",
    "src/lease.js": "export const retryAfterSeconds = 90;\n",
    "tests/server.test.js": "import { test } from 'vitest';\n",
    "README.md": "# Shop\n",
}

DEPLOY_BODY = "Run `make deploy ENV=staging`. Watch the canary for ten minutes before going on."
TOOLS = ("Bash(kovara-cli *)", "Read", "Grep", "Glob", "Skill", "mcp__plugin_kovara_kovara__*")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def prepare(folder: Path) -> tuple[Path, Vault]:
    repo = folder / "shop"
    for name, text in FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "remote", "add", "origin", f"https://{REPO}.git")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=eval", "-c", "user.email=eval@example.com", "commit", "-qm", "x")

    vault = Vault(KovaraConfig.load(home=folder / "home"))
    ours = Origin(repo=REPO)
    vault.create(
        "shop/staging-deploys",
        title="Deploying the shop to staging",
        summary="Deploy with make deploy ENV=staging and watch the canary for ten minutes.",
        body=DEPLOY_BODY,
        scope="project",
        origin=ours,
        applies_to=[REPO],
        tags=["deploy"],
    )
    vault.create(
        "shop/dev-server",
        title="Shop dev server",
        summary="The dev server listens on port 3000.",
        body="`npm run dev` starts the dev server on port 3000.",
        scope="project",
        origin=ours,
        applies_to=[REPO],
    )
    vault.create(
        "preferences/typescript",
        title="TypeScript style",
        summary="Strict mode, no any.",
        body="- Use strict mode.\n- Avoid `any`.",
        pinned=True,
        tags=["preferences", "typescript"],
    )
    return repo, vault


def command(
    vault: Vault, plugin: Path, model: str, tools: tuple[str, ...], *options: str
) -> list[str]:
    # Agents may choose their own memory over Kovara, but must not write to the real one
    settings = {"autoMemoryDirectory": str(vault.config.home.parent / "memory")}
    return [
        *("claude", "-p", "--model", model, "--plugin-dir", str(plugin)),
        *("--setting-sources", "project", "--settings", json.dumps(settings)),
        *("--output-format", "stream-json", "--verbose"),
        *("--no-session-persistence", *options, "--allowedTools", *tools),
    ]


def environment(vault: Vault) -> dict[str, str]:
    return os.environ | {
        "KOVARA_HOME": str(vault.config.home),
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
    }


def tool_calls(event: dict) -> list[dict]:
    """The tools that one line of the output stream calls."""
    if event.get("type") != "assistant":
        return []
    return [block for block in event["message"]["content"] if block.get("type") == "tool_use"]


def ask(
    prompt: str, repo: Path, vault: Vault, plugin: Path, model: str, *options: str
) -> tuple[str, list[str]]:
    """The final answer and every tool call on the way to it."""
    run = subprocess.run(
        command(vault, plugin, model, TOOLS, *options),
        check=False,
        input=prompt,
        cwd=repo,
        env=environment(vault),
        capture_output=True,
        text=True,
        timeout=100,
    )
    answer, calls = "", []
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            answer = event.get("result") or ""
        for call in tool_calls(event):
            calls.append(f"{call['name']} {json.dumps(call['input'], ensure_ascii=False)}")
    if not answer:
        raise RuntimeError(f"claude failed: {run.stdout[-500:]} {run.stderr[-500:]}")
    return answer, calls
