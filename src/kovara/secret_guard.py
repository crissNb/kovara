"""High-confidence credential detection for notes that many agents will read.

Provider patterns follow the default gitleaks rules (MIT). Precision matters more than recall:
a guard that flags documentation about secrets teaches agents to pass --allow-secrets.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

_PROVIDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern))
    for label, pattern in (
        ("private key", r"-----BEGIN[ A-Z0-9_-]{0,100}PRIVATE KEY(?: BLOCK)?-----\s*[\w+/=]{20,}"),
        ("Anthropic API key", r"\bsk-ant-(?:api|admin)\d{2}-[\w-]{93}AA\b"),
        (
            "OpenAI API key",
            (r"\bsk-(?:(?:proj|svcacct|admin)-[\w-]{58,74}T3BlbkFJ[\w-]{58,74}"
            r"|[a-zA-Z0-9]{20}T3BlbkFJ[a-zA-Z0-9]{20})\b"),
        ),
        ("GitHub token", r"\bgh[pousr]_[0-9a-zA-Z]{36}\b"),
        ("GitHub fine-grained token", r"\bgithub_pat_\w{82}\b"),
        ("GitLab token", r"\bglpat-[\w-]{20}"),
        ("AWS access key", r"\b(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b"),
        ("Google API key", r"\bAIza[\w-]{35}\b"),
        ("Slack token", r"\bxox[abpers]-[0-9]{10,13}-[0-9]{10,13}[a-zA-Z0-9-]*"),
        ("Stripe live key", r"\b[sr]k_(?:live|prod)_[a-zA-Z0-9]{10,99}\b"),
        ("npm token", r"\bnpm_[a-zA-Z0-9]{36}\b"),
        ("PyPI token", r"\bpypi-AgEIcHlwaS5vcmc[\w-]{50,}"),
        ("Hugging Face token", r"\bhf_[a-zA-Z]{34}\b"),
        ("SendGrid API key", r"\bSG\.[\w=.-]{66}"),
        ("DigitalOcean token", r"\bdop_v1_[a-f0-9]{64}\b"),
        ("JSON Web Token", r"\bey[a-zA-Z0-9]{17,}\.ey[a-zA-Z0-9/\\_-]{17,}\.[a-zA-Z0-9/\\_-]{10,}"),
    )
)
# Text every match contains. Looking for it first makes checking a whole vault several times faster
_MARKERS = {
    "private key": "-----BEGIN",
    "Anthropic API key": "sk-ant-",
    "OpenAI API key": "T3BlbkFJ",
    "GitHub fine-grained token": "github_pat_",
    "GitLab token": "glpat-",
    "Google API key": "AIza",
    "Slack token": "xox",
    "Stripe live key": "k_",
    "npm token": "npm_",
    "PyPI token": "pypi-AgEIcHlwaS5vcmc",
    "Hugging Face token": "hf_",
    "SendGrid API key": "SG.",
    "DigitalOcean token": "dop_v1_",
}
_ASSIGNED_NAME_RE = re.compile(r"[kK][eE][yY]|[sS][eE][cC][rR]|[tT][oO][kK]|[pP][aA][sS][sS]")
_URL_CREDENTIALS_RE = re.compile(r"\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"<>]*:([^\s@/'\"<>]{3,})@[\w.-]")
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b[\w-]*(?:api[_-]?key|secret|token|passw(?:or)?d)[\w-]*[\"']?\s*[:=]\s*[\"']?"
    r"([A-Za-z0-9+/_-]{20,})"
)
_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:pass(?:word|wd)?|secret|pwd|token|user|example|changeme|x{3,}|your.*|my.*)$|[$*{}%]"
)


@dataclass(frozen=True, slots=True)
class SecretFinding:
    label: str
    line: int
    value: str = field(repr=False)


class SecretDetectedError(ValueError):
    """Raised instead of storing something that looks like a live credential."""

    def __init__(self, findings: list[SecretFinding]) -> None:
        kinds = ", ".join(f"{f.label} (line {f.line})" for f in findings)
        super().__init__(
            f"Refusing to store a possible secret: {kinds}. Remove it, or pass --allow-secrets "
            "to kovara-cli if it is not real."
        )
        self.findings = findings


def _entropy(value: str) -> float:
    return -sum(
        n / len(value) * math.log2(n / len(value)) for n in Counter(value).values()
    )


def _looks_random(value: str) -> bool:
    has_digits = sum(c.isdigit() for c in value) >= 2
    return has_digits and any(c.isalpha() for c in value) and _entropy(value) >= 3.5


def find_secrets(text: str) -> list[SecretFinding]:
    """Return likely credentials in reading order, at most one per overlapping span."""
    matches: list[tuple[int, int, str, str]] = []
    for label, pattern in _PROVIDER_PATTERNS:
        if _MARKERS.get(label, "") not in text:
            continue
        for m in pattern.finditer(text):
            if not m.group(0).endswith("EXAMPLE"):
                matches.append((m.start(), m.end(), label, m.group(0)))
    for m in _URL_CREDENTIALS_RE.finditer(text) if "://" in text else ():
        if not _PLACEHOLDER_RE.search(m.group(1)):
            matches.append((m.start(), m.end(), "credentials in a URL", m.group(1)))
    for m in _ASSIGNMENT_RE.finditer(text) if _ASSIGNED_NAME_RE.search(text) else ():
        if _looks_random(m.group(1)):
            matches.append((m.start(1), m.end(1), "hard-coded credential", m.group(1)))

    findings: list[SecretFinding] = []
    taken: list[tuple[int, int]] = []
    for start, end, label, value in matches:  # provider matches come first and win overlaps
        if any(start < e and s < end for s, e in taken):
            continue
        taken.append((start, end))
        findings.append(SecretFinding(label, text.count("\n", 0, start) + 1, value))
    return sorted(findings, key=lambda f: f.line)


def reject_new_secrets(text: str, previous: str = "") -> None:
    """Raise if ``text`` adds a secret, so notes that already hold one stay editable."""
    added = [f for f in find_secrets(text) if f.value not in previous]
    if added:
        raise SecretDetectedError(added)
