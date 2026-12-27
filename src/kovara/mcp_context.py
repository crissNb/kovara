"""MCP resources and prompts: context that the user picks, so it costs no tool descriptions."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from mcp.types import (
    Completion,
    CompletionArgument,
    CompletionContext,
    PromptReference,
    ResourceTemplateReference,
)

from kovara.lint import VaultLinter
from kovara.prime import build_brief
from kovara.reading import readable_text
from kovara.services import ServiceCache
from kovara.vault import DocNotFoundError
from kovara.workspace import workspace_for_server

_NOTE_URI = "kovara://note/{+path}"
_MARKDOWN = "text/markdown"
_MAX_LISTED = 500
_MAX_ISSUES = 40

_CAPTURE = """Look back at this session and save to Kovara what a later session could not find out
quickly by itself: causes of failures and what did not work, decisions with their reasons, and lasting
preferences I stated. Leave out what the code, its documentation or git already say, and credentials.

1. Search first. Extend the note that covers the topic, add a new one only if there is none.
2. Say in the summary what to do, not only what the note is about.
3. {save}
4. Rate the notes you used: {vote}

Then list what you saved, or say that nothing was worth keeping."""

_AUDIT = """These are the problems that Kovara found in its notes{rest}:

{issues}

Go through them with me. Check a claim against the code or its source before you change a note, and ask
me before you merge, archive or delete anything."""


def add_context(server: MCPServer, cache: ServiceCache, *, writable: bool, guess_workspace: bool) -> None:
    def active():
        return [doc for doc in cache.get().index.list_notes() if doc.status == "active"]

    @server.resource(
        "kovara://index/pinned",
        name="pinned",
        title="Pinned Kovara notes",
        description="Full text of the notes that always apply, such as the user's preferences.",
        mime_type=_MARKDOWN,
    )
    def pinned() -> str:
        vault = cache.get().vault
        notes = [vault.read(doc.path) for doc in active() if doc.pinned]
        return "\n\n---\n\n".join(f"`{n.path}`\n\n{readable_text(n)}" for n in notes) or "No pinned notes."

    @server.resource(
        "kovara://index/tree",
        name="tree",
        title="All Kovara notes",
        description="Path, title and summary of every active note.",
        mime_type=_MARKDOWN,
    )
    def tree() -> str:
        notes = active()
        lines = [f"- `{n.path}`: {n.title}. {n.summary}".rstrip() for n in notes[:_MAX_LISTED]]
        if len(notes) > _MAX_LISTED:
            lines.append(f"- and {len(notes) - _MAX_LISTED} more: use search_kb")
        return "\n".join(lines) or "No notes yet."

    @server.resource(
        _NOTE_URI,
        name="note",
        title="Kovara note",
        description="One note by its path, e.g. kovara://note/databases/sqlite-wal.md",
        mime_type=_MARKDOWN,
    )
    def note(path: str) -> str:
        services = cache.get()
        try:
            doc = services.vault.read(services.vault.find(path))
        except (DocNotFoundError, ValueError) as exc:
            raise ResourceNotFoundError(str(exc)) from exc
        services.usage.record("opened", [doc.path])
        return readable_text(doc)

    @server.completion()
    async def complete(
        ref: PromptReference | ResourceTemplateReference,
        argument: CompletionArgument,
        context: CompletionContext | None,
    ) -> Completion | None:
        if not isinstance(ref, ResourceTemplateReference) or ref.uri != _NOTE_URI:
            return None
        typed = argument.value.lower()
        return Completion(values=[n.path for n in active() if typed in n.path.lower()][:100])

    @server.prompt(title="Kovara: what is known about this project")
    def brief(cwd: str = "") -> str:
        """Start with the notes that matter for the current repository."""
        workspace, _ = workspace_for_server(cwd or None, guess=guess_workspace)
        return build_brief(cache.get().index, workspace, max_tokens=1000) or "Kovara has no notes yet."

    @server.prompt(title="Kovara: save what we learned")
    def capture() -> str:
        """Save the lessons, decisions and preferences of this session."""
        if writable:
            return _CAPTURE.format(
                save="Use upsert_kb.", vote="vote_kb, with what you checked as the reason."
            )
        return _CAPTURE.format(
            save="Use `kovara-cli add` or `kovara-cli update`; `--help` shows the options.",
            vote="`kovara-cli vote up|down PATH --reason WHY`.",
        )

    @server.prompt(title="Kovara: check the notes")
    def audit() -> str:
        """Go through outdated, disputed, duplicate and broken notes."""
        services = cache.get()
        issues = VaultLinter(services.vault, services.votes).run()
        if not issues:
            return "Kovara found no problems in its notes. Tell me so."
        order = {"error": 0, "warning": 1, "info": 2}
        issues.sort(key=lambda issue: order.get(issue.severity, 3))
        lines = [f"- [{i.code}] {i.path}: {i.message} {i.suggestion or ''}".rstrip() for i in issues]
        rest = f" (the {_MAX_ISSUES} most important of {len(lines)})" if len(lines) > _MAX_ISSUES else ""
        return _AUDIT.format(rest=rest, issues="\n".join(lines[:_MAX_ISSUES]))
