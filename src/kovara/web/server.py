"""FastAPI REST API and static SPA server for the Kovara Web UI."""

from __future__ import annotations

import contextlib
import os
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kovara import __version__
from kovara.authoring import add_note, change_note
from kovara.config import KovaraConfig
from kovara.git_vault import VaultGitError
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.locking import VaultLockTimeout
from kovara.markdown import edit_hash
from kovara.mcp_http import mcp_app, mcp_token
from kovara.mcp_server import create_mcp_server
from kovara.models import (
    KnowledgeDoc,
    NoteKind,
    NoteStatus,
    RelationType,
    Scope,
    VoteDirection,
    VoteEvent,
)
from kovara.reading import concerns
from kovara.services import ServiceCache
from kovara.vault import DocExistsError, DocNotFoundError, EditConflictError, Vault
from kovara.voting import VoteStore
from kovara.web.events import vault_changes
from kovara.web.security import DEV_ORIGINS, LocalGuard
from kovara.workspace import detect_workspace

STATIC_DIR = Path(__file__).resolve().parent / "static"


# First match wins, so subclasses come before their base class
_STATUS_OF: tuple[tuple[type[Exception], int], ...] = (
    (DocNotFoundError, 404),
    (DocExistsError, 409),
    (EditConflictError, 409),
    (VaultLockTimeout, 503),
    (VaultGitError, 400),
    (ValueError, 400),
)


class CreateDocRequest(BaseModel):
    path: str
    title: str
    summary: str = ""
    scope: Scope = "global"
    pinned: bool = False
    tags: list[str] = Field(default_factory=list)
    applies_to: list[str] = Field(default_factory=list)
    body: str = ""
    overwrite: bool = False


class SaveDocRequest(BaseModel):
    path: str
    raw: str | None = None
    expected_hash: str | None = None  # `content_hash` of the text that was edited
    title: str | None = None
    summary: str | None = None
    scope: Scope | None = None
    pinned: bool | None = None
    tags: list[str] | None = None
    applies_to: list[str] | None = None
    body: str | None = None
    kind: NoteKind | Literal[""] | None = None
    status: NoteStatus | None = None
    aliases: list[str] | None = None
    valid_from: str | None = None
    valid_until: str | None = None


class MoveDocRequest(BaseModel):
    src: str
    dst: str


class LinkRequest(BaseModel):
    src: str
    target: str
    type: RelationType = "related"
    note: str | None = None


class UnlinkRequest(BaseModel):
    src: str
    target: str
    type: str | None = None


class VoteRequest(BaseModel):
    path: str
    direction: VoteDirection
    reason: str | None = None
    by: str = "human"


class ResolveRequest(BaseModel):
    path: str
    reason: str | None = None


class SupersedeRequest(BaseModel):
    new: str
    old: str
    note: str | None = None


class RestoreRequest(BaseModel):
    path: str
    rev: str


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def create_app(
    config: KovaraConfig | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 7337,
    token: str | None = None,
    dev: bool = False,
) -> FastAPI:
    """Create the FastAPI app for one launch, guarded for the address it will be bound to."""
    dev = dev or _env_flag("KOVARA_DEV_CORS")
    mcp_server = create_mcp_server(config, shared=True)
    mcp_routes = mcp_app(mcp_server).routes

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Kovara",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.router.routes.extend(mcp_routes)
    app.add_middleware(
        LocalGuard,
        host=host,
        port=port,
        token=token or secrets.token_urlsafe(32),
        dev=dev,
        mcp_token=mcp_token(config or KovaraConfig.load()),
    )
    if dev:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(DEV_ORIGINS),
            allow_methods=["*"],
            allow_headers=["*"],
        )

    async def _explain(_: Request, exc: Exception) -> JSONResponse:
        status = next(code for kind, code in _STATUS_OF if isinstance(exc, kind))
        return JSONResponse({"detail": str(exc)}, status_code=status)

    for kind, _status in _STATUS_OF:
        app.add_exception_handler(kind, _explain)

    cache = ServiceCache(config)

    def _services() -> tuple[KovaraConfig, Vault, SearchIndex, KnowledgeGraph, VoteStore]:
        s = cache.get()
        return s.config, s.vault, s.index, s.graph, s.votes

    @app.get("/api/info")
    def get_info():
        cfg, _, index, _, _ = _services()
        docs = index.list_notes()
        dirs = {d.directory for d in docs if d.directory}
        ws = detect_workspace()
        return {
            "version": __version__,
            "home": str(cfg.home),
            "vault_dir": str(cfg.vault_dir),
            "doc_count": len(docs),
            "dir_count": len(dirs),
            "needs_review_count": sum(1 for d in docs if d.votes.needs_review),
            "git_enabled": cfg.vault_dir.joinpath(".git").exists(),
            "embeddings": {
                "provider": cfg.embeddings.provider,
                "model": cfg.embeddings.model,
            },
            "workspace": ws.model_dump(),
        }

    @app.get("/api/tree")
    def get_tree(directory: str = ""):
        _, vault, index, _, _ = _services()
        return vault.tree(directory, notes=index.list_notes(directory)).model_dump()

    @app.get("/api/docs")
    def list_docs(directory: str = "", scope: Scope | None = None):
        _, _, index, _, _ = _services()
        docs = index.list_notes(directory, scope)
        return [
            {
                "path": d.path,
                "title": d.title,
                "summary": d.summary,
                "scope": d.scope,
                "pinned": d.pinned,
                "tags": d.tags,
                "votes": d.votes.model_dump(),
                "needs_review": d.votes.needs_review,
                "origin_repo": d.origin.repo if d.origin else None,
                "updated_at": d.updated_at,
                "verified_at": d.verified_at,
            }
            for d in docs
        ]

    @app.get("/api/doc")
    def get_doc(path: str = Query(..., description="Vault-relative document path")):
        _, vault, index, graph, votes = _services()
        resolved, _ = vault.resolve_ref(path)
        doc = vault.read(resolved or path)
        votes.assess(doc)
        index.sync()
        edges = index.get_indexed_edges(doc.path)
        return {
            "doc": doc.model_dump(),
            "content_hash": edit_hash(doc.raw),
            "concerns": [
                c.model_dump() for c in concerns(doc, index, votes, *edges, workspace=None)
            ],
            "adjacent": vault.adjacent(doc.path).model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
            "votes_history": [e.model_dump() for e in votes.history(doc.path, limit=25)],
        }

    @app.post("/api/doc", status_code=201)
    def create_doc(payload: CreateDocRequest):
        # The folder this server was started in says nothing about where the note belongs
        _, vault, index, _, _ = _services()
        fields = payload.model_dump()
        doc, _ = add_note(vault, index, fields.pop("path"), **fields, workspace=None, by="human")
        return doc.model_dump()

    @app.put("/api/doc")
    def save_doc(payload: SaveDocRequest):
        _, vault, index, _, _ = _services()
        if payload.raw is not None:
            doc = vault.write_raw(
                payload.path, payload.raw, must_exist=True, expected_hash=payload.expected_hash
            )
            index.sync(force=False)
        else:
            changes = payload.model_dump(exclude={"path", "raw"})
            doc = change_note(vault, index, payload.path, **changes, workspace=None)
        return doc.model_dump()

    @app.post("/api/doc/move")
    def move_doc(payload: MoveDocRequest):
        _, vault, index, _, _ = _services()
        moved, rewritten = vault.move(payload.src, payload.dst)

        index.sync(force=False)
        return {"doc": moved.model_dump(), "rewritten_backlinks": rewritten}

    @app.delete("/api/doc")
    def delete_doc(path: str = Query(...)):
        _, vault, index, _, _ = _services()
        deleted = vault.delete(path)

        index.sync(force=False)
        return {"deleted": deleted}

    @app.post("/api/doc/link")
    def add_link(payload: LinkRequest):
        _, vault, index, graph, _ = _services()
        doc = vault.add_relation(
            payload.src,
            payload.target,
            rel_type=payload.type,
            note=payload.note,
        )

        index.sync(force=False)
        return {
            "doc": doc.model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
        }

    @app.post("/api/doc/unlink")
    def remove_link(payload: UnlinkRequest):
        _, vault, index, graph, _ = _services()
        doc = vault.remove_relation(payload.src, payload.target, rel_type=payload.type)

        index.sync(force=False)
        return {
            "doc": doc.model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
        }

    @app.post("/api/vote")
    def vote_doc(payload: VoteRequest):
        _, _, _, _, votes = _services()
        doc, event = votes.vote(
            payload.path,
            payload.direction,
            reason=payload.reason,
            by=payload.by,
        )

        return _after_vote(doc, event)

    def _after_vote(doc: KnowledgeDoc, event: VoteEvent) -> dict[str, object]:
        history = _services()[-1].history(doc.path, limit=25)
        return {
            "path": doc.path,
            "votes": doc.votes.model_dump(),
            "needs_review": doc.votes.needs_review,
            "disputed": doc.votes.disputed,
            "event": event.model_dump(),
            "votes_history": [e.model_dump() for e in history],
        }

    @app.post("/api/resolve")
    def resolve_doc(payload: ResolveRequest):
        _, _, _, _, votes = _services()
        return _after_vote(*votes.resolve(payload.path, reason=payload.reason, by="human"))

    @app.post("/api/doc/supersede")
    def supersede_doc(payload: SupersedeRequest):
        _, vault, index, _, _ = _services()
        doc = vault.supersede(payload.new, payload.old, note=payload.note)
        index.sync(force=False)
        return doc.model_dump()

    @app.post("/api/prune")
    def prune_folders():
        return {"removed": _services()[1].prune_empty_dirs()}

    @app.get("/api/git/history")
    def git_history(path: str, limit: int = Query(20, ge=1, le=100)):
        return _services()[1].git.history(path, limit=limit)

    @app.get("/api/git/preview")
    def git_preview(path: str, rev: str):
        """What restoring this version would change, as a unified diff."""
        return {"diff": _services()[1].git.preview_restore(rev, path)}

    @app.post("/api/git/restore")
    def git_restore(payload: RestoreRequest):
        _, vault, index, _, _ = _services()
        vault.git.restore(payload.rev, payload.path)
        index.sync(force=False)
        return {"doc": vault.read(payload.path).model_dump()}

    @app.get("/api/events")
    def get_events():
        return StreamingResponse(
            vault_changes(_services()[0]),
            media_type="text/event-stream",
            headers={"cache-control": "no-cache"},
        )

    @app.get("/api/search")
    def search_docs(
        q: str = "",
        scope: Scope | None = None,
        directory: str = "",
        tag: str | None = None,
        kind: NoteKind | None = None,
        all_projects: bool = True,
        limit: int = Query(20, ge=1, le=50),
        mode: Literal["auto", "fts", "hybrid"] = "auto",
    ):
        _, _, index, _, _ = _services()
        hits = index.search(
            q,
            cwd=str(Path.cwd()),
            limit=limit,
            include_all_projects=all_projects,
            directory=directory,
            tag=tag,
            scope_filter=scope,
            kind=kind,
            mode=mode,
        )
        return [h.model_dump() for h in hits]

    @app.get("/api/graph")
    def get_graph(
        flatten: bool = False,
        hierarchy: bool = True,
        relations: bool = True,
        scope: Scope | None = None,
        directory: str = "",
    ):
        _, _, _, graph, _ = _services()
        data = graph.build_graph(
            flatten=flatten,
            include_hierarchy=hierarchy,
            include_relations=relations,
            scope=scope,
            directory=directory,
        )
        return data.model_dump()

    @app.get("/api/lint")
    def get_lint():
        _, vault, _, _, votes = _services()
        issues = VaultLinter(vault, votes).run()
        return [i.model_dump() for i in issues]

    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        index_html = STATIC_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(str(index_html))
        return HTMLResponse(
            "<!doctype html><html><body style='font-family:system-ui;padding:2rem'>"
            "<h2>Kovara Web UI assets not built yet</h2>"
            "<p>Run <code>cd web && npm install && npm run build</code> to build the frontend.</p>"
            "</body></html>",
            status_code=200,
        )

    return app
