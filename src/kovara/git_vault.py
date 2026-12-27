"""Opt-in Git versioning helpers for a Kovara Markdown vault."""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Sequence

from kovara.config import KovaraConfig
from kovara.locking import vault_file_lock
from kovara.markdown import normalize_doc_path

logger = logging.getLogger(__name__)

# Set while git runs a hook; inheriting them would redirect our commands to that repository
_REPO_ENV_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR")


def clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _REPO_ENV_VARS}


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
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                timeout=10.0,
                check=False,
                env=clean_git_env() | {"GIT_LITERAL_PATHSPECS": "1"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VaultGitError(f"git {args[0]} failed: {exc}") from exc
        if check and proc.returncode != 0:
            msg = proc.stderr.strip() or proc.stdout.strip() or f"git {' '.join(args)} failed"
            raise VaultGitError(msg)
        return proc

    def _require_repo(self) -> None:
        if not self.is_repo:
            raise VaultGitError(
                f"Vault {self.root} is not a git repository. Run `kovara-cli git init` first."
            )

    def _commit(self, message: str, paths: Sequence[str] = ()) -> None:
        """Commit staged changes (or only ``paths``) in the background, unaffected by settings for code repos.

        Global hooks, signing prompts, or a missing identity would otherwise fail or hang every
        vault write. Anything configured in the vault repository itself still applies.
        """
        overrides: list[str] = []
        if not self._local_config("core.hooksPath"):
            git_dir = self._run(["rev-parse", "--absolute-git-dir"]).stdout.strip()
            overrides += ["-c", f"core.hooksPath={git_dir}/hooks"]
        if not self._local_config("commit.gpgsign"):
            overrides += ["-c", "commit.gpgsign=false"]
        if self._run(["var", "GIT_COMMITTER_IDENT"], check=False).returncode != 0:
            overrides += ["-c", "user.name=Kovara", "-c", "user.email=kovara@localhost"]
        self._run([*overrides, "commit", "-m", message, "--", *paths])

    def _local_config(self, key: str) -> bool:
        return self._run(["config", "--local", "--get", key], check=False).returncode == 0

    def _has_staged_changes(self) -> bool:
        return self._run(["diff", "--cached", "--quiet"], check=False).returncode != 0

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
            self._commit("kovara: initialize vault history")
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

        try:
            # One call per path: git stages nothing if any pathspec in a call is unknown
            for path in paths or ["."]:
                self._run(["add", "-A", "--", path], check=False)
            if not self._has_staged_changes():
                return False
            self._commit(message)
        except VaultGitError as exc:
            logger.warning("Note saved, but the vault auto-commit failed: %s", exc)
            return False
        return True

    def history(
        self,
        doc_path: str | None = None,
        *,
        limit: int = 20,
        patch: bool = False,
    ) -> list[dict[str, str]]:
        """Return recent git commits touching the vault or a single note."""
        self._require_repo()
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
        self._require_repo()
        target = normalize_doc_path(doc_path) if doc_path else "."
        with vault_file_lock(self.config.lock_path):
            commit = self._resolve_commit(rev)
            self._require_in_commit(commit, rev, target)
            # Uncommitted edits would be overwritten for good, so commit them first
            self._run(["add", "-A", "--", target], check=False)
            if self._has_staged_changes():
                self._commit(f"kovara: snapshot before restoring {target}")
            self._run(["checkout", commit, "--", target])
            self.maybe_auto_commit(f"kovara: restore {target} from {rev}", [target])
        return {"revision": rev, "path": target}

    def preview_restore(self, rev: str, doc_path: str | None = None) -> str:
        """What ``restore`` would change, as a unified diff."""
        self._require_repo()
        target = normalize_doc_path(doc_path) if doc_path else "."
        commit = self._resolve_commit(rev)
        self._require_in_commit(commit, rev, target)
        return self._diff("-R", commit, "--", target)

    def _require_in_commit(self, commit: str, rev: str, target: str) -> None:
        found = self._run(["ls-tree", "--name-only", commit, "--", target], check=False).stdout
        if target != "." and not found.strip():
            raise VaultGitError(f"{target} does not exist in revision {rev}.")

    def status(self) -> list[dict[str, str]]:
        """Files that differ from the last commit."""
        self._require_repo()
        fields = self._run(
            ["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"]
        ).stdout.split("\0")
        changes = []
        for field in filter(None, fields):
            code, path = field[:2], field[3:]
            state = "new" if code in ("??", "A ", "AM") else "modified"
            changes.append({"path": path, "state": "deleted" if "D" in code else state})
        return sorted(changes, key=lambda change: change["path"])

    def diff(self, doc_path: str | None = None) -> str:
        """Changes to committed files since the last commit, as a unified diff."""
        self._require_repo()
        target = normalize_doc_path(doc_path) if doc_path else "."
        return self._diff("HEAD", "--", target)

    def _diff(self, *args: str) -> str:
        # Configured diff programs could run anything and need not print a diff
        return self._run(["diff", "--no-color", "--no-ext-diff", "--no-textconv", *args]).stdout

    def commit(self, message: str, doc_paths: Sequence[str] = ()) -> list[str]:
        """Commit the given notes (default: everything) and return the files in the commit."""
        self._require_repo()
        if not message.strip():
            raise VaultGitError("The commit message is empty.")
        wanted = {normalize_doc_path(path) for path in doc_paths}
        with vault_file_lock(self.config.lock_path):
            changed = [c["path"] for c in self.status() if not wanted or c["path"] in wanted]
            if changed:
                self._run(["add", "-A", "--", *changed])
                self._commit(message, changed)
        return changed

    def forget(self, path: str) -> None:
        """Drop the old spelling after a rename that only changes case, which git cannot see."""
        if self.is_repo and self.config.git.auto_commit:
            self._run(["rm", "--cached", "--quiet", "--ignore-unmatch", "--", path], check=False)

    def _resolve_commit(self, rev: str) -> str:
        """Resolve untrusted input to a commit SHA so it can never be parsed as an option."""
        proc = self._run(
            ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"],
            check=False,
        )
        sha = proc.stdout.strip()
        if not rev.strip() or proc.returncode != 0 or not sha:
            raise VaultGitError(f"Unknown git revision: {rev!r}")
        return sha
