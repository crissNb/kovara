"""FastAPI REST API and static SPA server for the Kovara Web UI."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kovara import __version__
from kovara.config import KovaraConfig
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.lint import VaultLinter
from kovara.markdown import utc_now_iso
from kovara.models import RelationType, Scope, VoteDirection
from kovara.vault import DocExistsError, DocNotFoundError, Vault
from kovara.voting import VoteStore
from kovara.workspace import build_origin_from_workspace, detect_workspace

STATIC_DIR = Path(__file__).resolve().parent / "static"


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
    title: str | None = None
    summary: str | None = None
    scope: Scope | None = None
    pinned: bool | None = None
    tags: list[str] | None = None
    applies_to: list[str] | None = None
    body: str | None = None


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


def create_app(config: KovaraConfig | None = None) -> FastAPI:
    """Create the FastAPI app bound to cached singleton Kovara services."""
    app = FastAPI(title="Kovara", version=__version__)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:7337",
            "http://localhost:7337",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    state: dict[str, object] = {
        "cfg": None,
        "cfg_mtime": None,
        "vault": None,
        "index": None,
        "graph": None,
        "votes": None,
    }

    def _services() -> tuple[KovaraConfig, Vault, SearchIndex, KnowledgeGraph, VoteStore]:
        cfg = config or KovaraConfig.load()
        cfg_mtime = cfg.config_path.stat().st_mtime_ns if cfg.config_path.is_file() else None
        if (
            state["vault"] is None
            or state["index"] is None
            or state["cfg_mtime"] != cfg_mtime
            or (config is None and state["cfg"] != cfg)
        ):
            vault = Vault(cfg)
            index = SearchIndex(vault, cfg)
            graph = KnowledgeGraph(vault)
            votes = VoteStore(vault, index)
            state["cfg"] = cfg
            state["cfg_mtime"] = cfg_mtime
            state["vault"] = vault
            state["index"] = index
            state["graph"] = graph
            state["votes"] = votes
        return (
            state["cfg"],  # type: ignore[return-value]
            state["vault"],  # type: ignore[return-value]
            state["index"],  # type: ignore[return-value]
            state["graph"],  # type: ignore[return-value]
            state["votes"],  # type: ignore[return-value]
        )

    @app.get("/api/info")
    def get_info():
        cfg, vault, _, _, _ = _services()
        docs = vault.list_docs()
        dirs = {d.directory for d in docs if d.directory}
        ws = detect_workspace()
        return {
            "version": __version__,
            "home": str(cfg.home),
            "vault_dir": str(cfg.vault_dir),
            "doc_count": len(docs),
            "dir_count": len(dirs),
            "needs_review_count": sum(1 for d in docs if d.votes.needs_review),
            "embeddings": {
                "provider": cfg.embeddings.provider,
                "model": cfg.embeddings.model,
            },
            "workspace": ws.model_dump(),
        }

    @app.get("/api/tree")
    def get_tree(directory: str = ""):
        _, vault, _, _, _ = _services()
        try:
            return vault.tree(directory).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/docs")
    def list_docs(directory: str = "", scope: Scope | None = None):
        _, vault, _, _, _ = _services()
        try:
            docs = vault.list_docs(directory)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if scope is not None:
            docs = [d for d in docs if d.scope == scope]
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
        _, vault, _, graph, votes = _services()
        try:
            resolved, _ = vault.resolve_ref(path)
            doc = vault.read(resolved or path)
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "doc": doc.model_dump(),
            "adjacent": vault.adjacent(doc.path).model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
            "votes_history": [e.model_dump() for e in votes.history(doc.path, limit=25)],
        }

    @app.post("/api/doc", status_code=201)
    def create_doc(payload: CreateDocRequest):
        _, vault, index, _, _ = _services()
        ws = detect_workspace()
        origin = build_origin_from_workspace(ws, captured_at=utc_now_iso())
        applies_to = list(payload.applies_to)
        if payload.scope == "project" and not applies_to and origin.repo:
            applies_to = [origin.repo]
        try:
            doc = vault.create(
                payload.path,
                title=payload.title,
                summary=payload.summary,
                scope=payload.scope,
                pinned=payload.pinned,
                tags=payload.tags,
                applies_to=applies_to,
                origin=origin,
                body=payload.body,
                overwrite=payload.overwrite,
            )
        except DocExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        index.sync(force=False)
        return doc.model_dump()

    @app.put("/api/doc")
    def save_doc(payload: SaveDocRequest):
        _, vault, index, _, _ = _services()
        try:
            if payload.raw is not None:
                doc = vault.write_raw(payload.path, payload.raw, must_exist=True)
            else:
                doc = vault.update(
                    payload.path,
                    title=payload.title,
                    summary=payload.summary,
                    scope=payload.scope,
                    pinned=payload.pinned,
                    tags=payload.tags,
                    applies_to=payload.applies_to,
                    body=payload.body,
                )
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        index.sync(force=False)
        return doc.model_dump()

    @app.post("/api/doc/move")
    def move_doc(payload: MoveDocRequest):
        _, vault, index, _, votes = _services()
        try:
            moved, rewritten = vault.move(payload.src, payload.dst)
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DocExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        votes.migrate_path(payload.src, moved.path)
        index.sync(force=False)
        return {"doc": moved.model_dump(), "rewritten_backlinks": rewritten}

    @app.delete("/api/doc")
    def delete_doc(path: str = Query(...)):
        _, vault, index, _, _ = _services()
        try:
            deleted = vault.delete(path)
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        index.sync(force=False)
        return {"deleted": deleted}

    @app.post("/api/doc/link")
    def add_link(payload: LinkRequest):
        _, vault, index, graph, _ = _services()
        try:
            doc = vault.add_relation(
                payload.src,
                payload.target,
                rel_type=payload.type,
                note=payload.note,
            )
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        index.sync(force=False)
        return {
            "doc": doc.model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
        }

    @app.post("/api/doc/unlink")
    def remove_link(payload: UnlinkRequest):
        _, vault, index, graph, _ = _services()
        try:
            doc = vault.remove_relation(payload.src, payload.target, rel_type=payload.type)
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        index.sync(force=False)
        return {
            "doc": doc.model_dump(),
            "relations": graph.relations_for(doc.path, depth=1).model_dump(),
        }

    @app.post("/api/vote")
    def vote_doc(payload: VoteRequest):
        _, _, _, _, votes = _services()
        try:
            doc, event = votes.vote(
                payload.path,
                payload.direction,
                reason=payload.reason,
                by=payload.by,
            )
        except DocNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "path": doc.path,
            "votes": doc.votes.model_dump(),
            "needs_review": doc.votes.needs_review,
            "event": event.model_dump(),
            "votes_history": [e.model_dump() for e in votes.history(doc.path, limit=25)],
        }

    @app.get("/api/search")
    def search_docs(
        q: str = "",
        scope: Scope | None = None,
        directory: str = "",
        tag: str | None = None,
        all_projects: bool = True,
        limit: int = Query(20, ge=1, le=50),
        mode: Literal["auto", "fts", "hybrid"] = "auto",
    ):
        _, _, index, _, _ = _services()
        try:
            hits = index.search(
                q,
                cwd=str(Path.cwd()),
                limit=limit,
                include_all_projects=all_projects,
                directory=directory,
                tag=tag,
                scope_filter=scope,
                mode=mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        try:
            data = graph.build_graph(
                flatten=flatten,
                include_hierarchy=hierarchy,
                include_relations=relations,
                scope=scope,
                directory=directory,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
