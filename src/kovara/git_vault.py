"""Opt-in Git versioning helpers for a Kovara Markdown vault."""

from __future__ import annotations

import subprocess

from kovara.config import KovaraConfig
from kovara.markdown import normalize_doc_path


class VaultGitError(RuntimeError):
    """Raised when a vault git operation fails."""


class VaultGit:
    """Optional git versioning wrapper for ~/.kovara/kb (never auto-pushes)."""

    def __init__(self, config: KovaraConfig) -> None:
        self.config = config
        self.root = config.vault_dir

    @property
    def is_repo(self) -> bool:
        return (self.root / ".git").exists()

    def _run(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if check and proc.returncode != 0:
            msg = proc.stderr.strip() or proc.stdout.strip() or f"git {' '.join(args)} failed"
            raise VaultGitError(msg)
        return proc

    def init_repo(self) -> dict[str, object]:
        """Initialize a local git repo inside the vault directory and commit existing notes."""
        self.config.ensure_dirs()
        created = False
        if not self.is_repo:
            self._run(["init", "-b", "main"])
            created = True
        gitignore = self.root / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(".DS_Store\n*.tmp\n", encoding="utf-8")

        self._run(["add", "-A"])
        status = self._run(["status", "--porcelain"]).stdout.strip()
        committed = False
        if status:
            self._run(["commit", "-m", "kovara: initialize vault history"])
            committed = True
        return {
            "vault_dir": str(self.root),
            "initialized": created,
            "committed_initial": committed,
        }

    def maybe_auto_commit(
        self,
        message: str,
        paths: list[str] | None = None,
        *,
        is_vote: bool = False,
    ) -> bool:
        """Commit touched vault files when git.auto_commit is enabled and vault is a git repo."""
        if not self.config.git.auto_commit or not self.is_repo:
            return False
        if is_vote and not self.config.git.commit_votes:
            return False

        if paths:
            self._run(["add", "-A", "--", *paths], check=False)
        else:
            self._run(["add", "-A"], check=False)

        diff = self._run(["diff", "--cached", "--quiet"], check=False)
        if diff.returncode == 0:
            return False
        res = self._run(["commit", "-m", message], check=False)
        return res.returncode == 0

    def history(
        self,
        doc_path: str | None = None,
        *,
        limit: int = 20,
        patch: bool = False,
    ) -> list[dict[str, str]]:
        """Return recent git commits touching the vault or a single note."""
        if not self.is_repo:
            raise VaultGitError(
                f"Vault {self.root} is not a git repository. Run `kovara-cli git init` first."
            )
        norm = normalize_doc_path(doc_path) if doc_path else None
        args = [
            "log",
            f"-n{max(1, limit)}",
            "--format=%H%x1f%h%x1f%aI%x1f%s",
        ]
        if norm:
            args.extend(["--follow", "--", norm])
        proc = self._run(args, check=False)
        if proc.returncode != 0:
            return []

        entries: list[dict[str, str]] = []
        for line in proc.stdout.splitlines():
            parts = line.split("\x1f", 3)
            if len(parts) != 4:
                continue
            entry: dict[str, str] = {
                "sha": parts[0],
                "short_sha": parts[1],
                "date": parts[2],
                "subject": parts[3],
            }
            if patch:
                show_args = ["show", "--format=", parts[0]]
                if norm:
                    show_args.extend(["--", norm])
                entry["patch"] = self._run(show_args, check=False).stdout
            entries.append(entry)
        return entries

    def restore(self, rev: str, doc_path: str | None = None) -> dict[str, str]:
        """Restore a file (or whole vault) from a git revision."""
        if not self.is_repo:
            raise VaultGitError(
                f"Vault {self.root} is not a git repository. Run `kovara-cli git init` first."
            )
        if doc_path:
            norm = normalize_doc_path(doc_path)
            self._run(["checkout", rev, "--", norm])
            self.maybe_auto_commit(f"kovara: restore {norm} from {rev}", [norm])
            return {"revision": rev, "path": norm}

        self._run(["checkout", rev, "--", "."])
        self.maybe_auto_commit(f"kovara: restore vault from {rev}")
        return {"revision": rev, "path": "."}
