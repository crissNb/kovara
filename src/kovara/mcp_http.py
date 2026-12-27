"""The MCP server over HTTP, so that several agents share one running process.

Notes steer coding agents and may be private, so every request needs a token, also on this computer.
The token stays the same across restarts because it is written into the agents' configuration.
"""

from __future__ import annotations

import os
import secrets
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.types import ASGIApp

from kovara.config import KovaraConfig
from kovara.locking import vault_file_lock
from kovara.mcp_server import create_mcp_server
from kovara.web.security import LocalGuard, is_loopback


def mcp_token(config: KovaraConfig) -> str:
    if given := os.environ.get("KOVARA_MCP_TOKEN", "").strip():
        return given
    config.ensure_dirs()
    file = config.home / "mcp_token"
    with vault_file_lock(config.lock_path):
        if file.is_file() and (saved := file.read_text(encoding="utf-8").strip()):
            return saved
        token = secrets.token_urlsafe(32)
        file.touch(mode=0o600)
        file.write_text(token + "\n", encoding="utf-8")
        return token


def mcp_app(server: MCPServer) -> Starlette:
    """The endpoint without protection; LocalGuard has to check host, origin and token."""
    return server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def create_http_app(
    config: KovaraConfig,
    *,
    host: str,
    port: int,
    writable: bool | None = None,
    app: bool | None = None,
) -> ASGIApp:
    server = create_mcp_server(config, writable=writable, app=app, shared=True)
    return LocalGuard(mcp_app(server), host=host, port=port, token=mcp_token(config))


def serve(
    config: KovaraConfig,
    *,
    host: str,
    port: int,
    writable: bool | None = None,
    app: bool | None = None,
) -> None:
    import uvicorn

    http_app = create_http_app(config, host=host, port=port, writable=writable, app=app)
    shown = f"[{host}]" if ":" in host else host
    lines = [f"Kovara MCP server: http://{shown}:{port}/mcp"]
    if "KOVARA_MCP_TOKEN" not in os.environ:
        lines.append(f"Send the token in {config.home / 'mcp_token'} as `Authorization: Bearer <token>`.")
    if not is_loopback(host):
        lines.append("Warning: other computers can connect, and the connection is not encrypted.")
    print("\n".join(lines), file=sys.stderr, flush=True)
    uvicorn.run(http_app, host=host, port=port, log_level="warning")
