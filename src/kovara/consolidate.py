"""A plan for cleaning up the vault. Kovara finds the places, an agent or the user decides.

Nothing is rewritten automatically: notes that a model keeps rewriting get worse than no notes, unless
the evidence in them is kept (https://arxiv.org/abs/2605.12978).
"""

from __future__ import annotations

from typing import TypedDict

from kovara.lint import VaultLinter
from kovara.models import LintIssue
from kovara.vault import Vault
from kovara.voting import VoteStore


class Step(TypedDict):
    action: str
    paths: list[str]
    why: str
    command: str


class Plan(TypedDict):
    steps: list[Step]
    undo: str


# Wrong notes come before untidy ones: (lint code, action, command)
_ACTIONS = (
    ("NEEDS_REVIEW", "correct", "kovara-cli read {path}"),
    ("DISPUTED", "correct", "kovara-cli read {path}"),
    ("CONTRADICTION", "decide", "kovara-cli supersede {path} {target}"),
    ("STALE_CODE_REF", "check", "kovara-cli read {path}"),
    ("STALE_DEPENDENCY", "check", "kovara-cli read {path}"),
    ("DUPLICATE_TITLE", "merge", "kovara-cli merge {second} {path} --dry-run"),
    ("SIMILAR_DOCS", "merge", "kovara-cli merge {other} {path} --dry-run"),
    ("RELATIVE_DATE", "date", "kovara-cli update {path} --find TEXT --replace DATE"),
    ("LOW_UTILITY_NOISE", "sharpen or archive", "kovara-cli update {path} --summary TEXT"),
    ("VERBOSE_NOTE", "shorten or split", "kovara-cli read {path} --outline"),
)


def _step(issue: LintIssue, action: str, command: str) -> Step:
    paths = [issue.path or ""]
    names = {"path": issue.path, "other": "", "second": "", "target": ""} | issue.details
    if action == "merge":
        others = issue.details.get("duplicates") or [issue.details["other"]]
        paths += others
        names["second"] = others[0]
    elif action == "decide":
        paths.append(issue.details["target"])
    reasons = "; ".join(issue.details.get("reasons", ()))
    return {
        "action": action,
        "paths": paths,
        "why": f"{issue.message} Voters say: {reasons}" if reasons else issue.message,
        "command": command.format(**{k: v for k, v in names.items() if isinstance(v, str)}),
    }


def make_plan(vault: Vault, votes: VoteStore) -> Plan:
    issues = VaultLinter(vault, votes).run()
    steps: list[Step] = []
    seen: set[tuple[str, frozenset[str]]] = set()
    for code, action, command in _ACTIONS:
        for issue in issues:
            if issue.code != code:
                continue
            step = _step(issue, action, command)
            key = (action, frozenset(step["paths"]))
            if key not in seen:  # duplicates are reported for each of the notes
                seen.add(key)
                steps.append(step)
    if vault.git.is_repo:
        undo = "Review with `kovara-cli git diff`, undo with `kovara-cli git restore HEAD PATH`."
    else:
        undo = "Changes cannot be undone yet. Run `kovara-cli git init` first to keep a history."
    return {"steps": steps, "undo": undo}
