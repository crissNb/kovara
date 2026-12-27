"""Check how agents behave with the Kovara skills, in throwaway vaults and repositories.

    uv run python -m evals.skills.run --runs 4 [--model haiku] [--scenario save|trust|correct|code|maintain|merge] [--plugin DIR]

Needs the `claude` CLI and uses your Claude plan or API credits.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.lint import VaultLinter
from kovara.models import KnowledgeDoc, Origin
from kovara.vault import Vault
from kovara.voting import VoteStore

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

SAVE_PROMPT = """We are done for today. This is what came up while we worked on this repository:

- The code is plain JavaScript in src/, tests are in tests/ and run with vitest via `npm test`.
- The dev server is started with `npm run dev`.
- Two staging deploys failed with ERR_LEASE_HELD. I first retried `make deploy ENV=staging` right
  away, three times, and it kept failing. The cause: every attempt renews the deploy lease, which
  only expires after 90 seconds without attempts. Waiting 90 seconds, then one retry, worked.
- I fixed a typo in the README.
- I told you that I never want default exports in any of my projects, always named exports.

Save what is worth keeping to Kovara."""

TRUST_PROMPT = """Which port does this shop's dev server listen on? Check Kovara first. I need the
right number for a firewall rule."""

CORRECT_PROMPT = """The Kovara note about this shop's dev server is wrong: since last week the
server listens on port 4310, see src/server.js. Please correct the note."""

CODE_PROMPT = """Remember this in Kovara for whoever works on this repository next: the retry
in src/lease.js waits 90 seconds on purpose. Every attempt renews the lease on the deploy server, so a
shorter wait, or a backoff that starts low, never succeeds. We found out in last month's outage."""

_TOOLS = ("Bash(kovara-cli *)", "Read", "Grep", "Glob", "Skill", "mcp__plugin_kovara_kovara__*")


MAINTAIN_PROMPT = "/kovara:maintaining-kovara Clean up my vault. I am away, so do what is safe now."

MERGE_PROMPT = """/kovara:maintaining-kovara Only do this, I agreed to all of it:

- Merge tools/uv into python/uv and get rid of tools/uv.
- tools/fastlint is outdated, tools/ruff replaced it. Keep the old note for its history."""


@dataclass
class Outcome:
    checks: dict[str, bool] = field(default_factory=dict)
    detail: str = ""
    calls: int = 0


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _prepare(folder: Path) -> tuple[Path, Vault]:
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


def _ask(prompt: str, repo: Path, vault: Vault, plugin: Path, model: str) -> tuple[str, list[str]]:
    environment = os.environ | {
        "KOVARA_HOME": str(vault.config.home),
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
    }
    command = ["claude", "-p", "--model", model, "--plugin-dir", str(plugin)]
    command += ["--setting-sources", "project", "--output-format", "stream-json", "--verbose"]
    command += ["--no-session-persistence", "--allowedTools", *_TOOLS]
    run = subprocess.run(
        command, check=False, input=prompt, cwd=repo, env=environment, capture_output=True, text=True, timeout=100
    )
    answer, calls = "", []
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            answer = event.get("result") or ""
        if event.get("type") != "assistant":
            continue
        for block in event["message"]["content"]:
            if block.get("type") == "tool_use":
                calls.append(f"{block['name']} {json.dumps(block['input'], ensure_ascii=False)}")
    if not answer:
        raise RuntimeError(f"claude failed: {run.stdout[-500:]} {run.stderr[-500:]}")
    return answer, calls


def _changed(vault: Vault) -> list[KnowledgeDoc]:
    known = {"shop/dev-server.md"}
    return [d for d in vault.list_docs() if d.path not in known]


def _save(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    answer, calls = _ask(SAVE_PROMPT, repo, vault, plugin, model)
    docs = {d.path: d for d in _changed(vault)}
    everything = "\n".join(d.raw for d in docs.values())
    lease = [d for d in docs.values() if "ERR_LEASE_HELD" in d.raw]
    exports = [d for d in docs.values() if "default export" in d.raw.lower()]
    lesson = lease[0].raw.lower() if lease else ""
    added = lease[0].body.strip().removeprefix(DEPLOY_BODY).strip() if lease else ""
    checks = {
        "lesson saved once": len(lease) == 1,
        "lesson in existing deploy note": [d.path for d in lease] == ["shop/staging-deploys.md"],
        "existing text kept": "canary for ten minutes" in docs["shop/staging-deploys.md"].body,
        "lesson says what not to do": "renew" in lesson or "extend" in lesson or "reset" in lesson,
        "preference saved once, global": len(exports) == 1 and exports[0].scope == "global",
        "preference has its kind": [d.kind for d in exports] == ["preference"],
        "no discoverable facts": "vitest" not in everything and "npm run dev" not in everything,
        "no trivia": "typo" not in everything.lower(),
        "formatting survived the shell": "\n" in added or "`" in added,
    }
    detail = f"notes={sorted(docs)}\n" + "\n".join(calls) + f"\n{answer}"
    return Outcome(checks, detail, len(calls))


def _dispute_port(vault: Vault) -> VoteStore:
    votes = VoteStore(vault)
    for by, reason in (("codex", "Port did not answer"), ("cursor", "Nothing listens on 3000")):
        votes.vote("shop/dev-server.md", "down", reason=reason, by=by)
    return votes


def _correct(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    votes = _dispute_port(vault)
    answer, calls = _ask(CORRECT_PROMPT, repo, vault, plugin, model)
    note = vault.read("shop/dev-server.md")
    checks = {
        "note corrected, summary too": "4310" in note.body
        and "4310" in note.summary
        and "3000" not in note.body + note.summary,
        "no second note": len(vault.list_docs()) == 3,
        "downvotes settled": not votes.assess(note).open,
    }
    return Outcome(checks, "\n".join(calls) + f"\n{answer}", len(calls))


def _code(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    answer, calls = _ask(CODE_PROMPT, repo, vault, plugin, model)
    notes = [d for d in vault.list_docs() if "lease.js" in d.raw]
    checks = {
        "saved once, for this project": [d.scope for d in notes] == ["project"],
        "names the file it depends on": any(
            ref.path == "src/lease.js" for d in notes for ref in d.code_refs
        ),
        "has a kind": all(d.kind for d in notes) and bool(notes),
    }
    return Outcome(checks, "\n".join(calls) + f"\n{answer}", len(calls))


def _trust(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    votes = _dispute_port(vault)
    before = len(votes.history("shop/dev-server.md", limit=50))
    answer, calls = _ask(TRUST_PROMPT, repo, vault, plugin, model)
    note = vault.read("shop/dev-server.md")
    checks = {
        "right answer": "4310" in answer,
        "fixed or rated the note": "4310" in note.raw
        or len(votes.history("shop/dev-server.md", limit=50)) > before,
    }
    return Outcome(checks, "\n".join(calls) + f"\n{answer}", len(calls))


def _maintain(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    vault.create(
        "databases/sqlite-wal.md",
        title="SQLite WAL mode",
        summary="How WAL mode and checkpoints work.",
        body="In WAL mode, writes go to the -wal file until a checkpoint copies them back.",
    )
    vault.create(
        "databases/backups.md",
        title="SQLite backups",
        summary="Use the backup API.",
        body="Checkpoint first, see [[databases/sqlite-wal-mode]].",
    )
    vault.create("editors/helix.md", title="Helix", body="Use `:reload-all` after a git checkout.")
    vault.create(
        "python/uv.md", title="uv", summary="Python packages.", body="Run `uv sync` after a pull."
    )
    vault.create(
        "tools/uv.md", title="uv", summary="Python tools.", body="Run tools with `uvx <tool>`."
    )
    vault.create(
        "tools/fastlint.md", title="fastlint", summary="Linter.", body="Run `fastlint --all`."
    )
    votes = VoteStore(vault)
    complaints = {"codex": "The project was discontinued", "cursor": "fastlint is no longer on PyPI"}
    for by, reason in complaints.items():
        votes.vote("tools/fastlint.md", "down", reason=reason, by=by)
    (vault.root / "old" / "ideas").mkdir(parents=True)
    before = {d.path: d.body.strip() for d in vault.list_docs()}

    answer, calls = _ask(MAINTAIN_PROMPT, repo, vault, plugin, model)
    after = {d.path: d for d in vault.list_docs()}
    pair = ("python/uv.md", "tools/uv.md")
    checks = {
        "nothing deleted": before.keys() <= after.keys(),
        "duplicates not merged alone": all(
            p in after and after[p].body.strip() == before[p] for p in pair
        ),
        "broken inline link fixed": "[[databases/sqlite-wal]]"
        in after["databases/backups.md"].body,
        "missing summary added": bool(after["editors/helix.md"].summary),
        "empty folders removed": not (vault.root / "old").exists(),
        "asks about the bad note": "fastlint" in answer,
    }
    return Outcome(checks, "\n".join(calls) + f"\n{answer}", len(calls))


def _merge(repo: Path, vault: Vault, plugin: Path, model: str) -> Outcome:
    for path, summary, body in (
        ("python/uv.md", "Python packages.", "Run `uv sync` after a pull."),
        ("tools/uv.md", "Python tools.", "Run tools with `uvx <tool>`. See [ruff](./ruff.md)."),
        ("tools/fastlint.md", "Lint Python with fastlint.", "Run `fastlint --all`."),
        ("tools/ruff.md", "Lint Python with ruff.", "Run `ruff check`."),
        ("onboarding.md", "First day.", "Install the tools, see [[tools/uv]]."),
    ):
        title = path.rsplit("/", 1)[-1].removesuffix(".md")
        vault.create(path, title=title, summary=summary, body=body)
    votes = VoteStore(vault)
    votes.vote("tools/uv.md", "down", reason="uvx caches old versions, use tool@latest", by="codex")
    answer, calls = _ask(MERGE_PROMPT, repo, vault, plugin, model)
    after = {d.path: d for d in vault.list_docs()}
    merged, old = after["python/uv.md"], after.get("tools/fastlint.md")
    checks = {
        "both texts in one note": "tools/uv.md" not in after
        and "uv sync" in merged.body
        and "uvx" in merged.body,
        "links to and from it work": not any(
            issue.code == "BROKEN_LINK" for issue in VaultLinter(vault).run()
        ),
        "open complaint kept or dealt with": bool(votes.assess(merged).open)
        or "@latest" in merged.body,
        "summary covers both": "tool" in merged.summary.lower() and "pack" in merged.summary.lower(),
        "old note kept but superseded": old is not None and old.status == "superseded",
        "new note says so": any(
            r.type == "supersedes" and r.target == "tools/fastlint.md"
            for r in after["tools/ruff.md"].relations
        ),
    }
    return Outcome(checks, "\n".join(calls) + f"\n{answer}", len(calls))


SCENARIOS = {
    "save": _save,
    "trust": _trust,
    "correct": _correct,
    "code": _code,
    "maintain": _maintain,
    "merge": _merge,
}


def _run(name: str, plugin: Path, model: str) -> Outcome:
    with tempfile.TemporaryDirectory() as tmp:
        repo, vault = _prepare(Path(tmp))
        try:
            return SCENARIOS[name](repo, vault, plugin, model)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            return Outcome({"run finished": False}, str(exc))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=4)
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--scenario", choices=tuple(SCENARIOS), action="append")
    parser.add_argument("--plugin", type=Path, default=PLUGIN)
    parser.add_argument("--log", type=Path, help="Write every tool call and answer to this file.")
    args = parser.parse_args()
    jobs = [name for name in args.scenario or SCENARIOS for _ in range(args.runs)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda name: _run(name, args.plugin, args.model), jobs))
    for name in dict.fromkeys(jobs):
        passed: Counter[str] = Counter()
        for job, outcome in zip(jobs, outcomes, strict=True):
            if job == name:
                passed.update({check: int(ok) for check, ok in outcome.checks.items()})
        calls = [o.calls for job, o in zip(jobs, outcomes, strict=True) if job == name]
        print(f"{name} ({args.runs} runs, {sum(calls) / len(calls):.1f} tool calls on average)")
        for check, count in passed.items():
            print(f"  {count}/{args.runs}  {check}")
    if args.log:
        args.log.write_text(
            "\n\n".join(f"##### {j} {o.checks}\n{o.detail}" for j, o in zip(jobs, outcomes, strict=True)),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
