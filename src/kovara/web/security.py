"""Request guard for the local Web UI.

Notes are fed to coding agents, so a page that can write to this API can inject prompts into
every later session. Three independent checks keep other origins out:

1. ``Host`` must name this server, which defeats DNS rebinding.
2. Writes must come from our own origin (Fetch Metadata, falling back to ``Origin``).
3. The API needs a token that is random per launch, delivered as a strict cookie.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, urlencode, urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOKEN_HEADER = "x-kovara-token"
DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
_SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; connect-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _is_wildcard(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip("[]")).is_unspecified
    except ValueError:
        return host == ""


class LocalGuard:
    """Pure ASGI middleware, so streaming responses pass through unbuffered."""

    def __init__(self, app: ASGIApp, *, host: str, port: int, token: str, dev: bool = False, mcp_token: str | None = None) -> None:
        self.app = app
        self.token = token
        self.mcp_token = mcp_token  # opens /mcp only
        self.dev = dev
        self.loopback = is_loopback(host)
        self.cookie_name = f"kovara_session_{port}"  # cookies are shared across ports
        # A wildcard bind is reachable under names we cannot know; the token still protects it
        self.allowed_hosts: set[str] | None = None
        if not _is_wildcard(host):
            bracketed = f"[{host}]" if ":" in host and not host.startswith("[") else host
            names = {*_LOOPBACK_NAMES, bracketed.lower()} if self.loopback else {bracketed.lower()}
            self.allowed_hosts = {f"{name}:{port}" for name in names}
            if port == 80:
                self.allowed_hosts |= names

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        host = headers.get("host", "").lower()
        if self.allowed_hosts is not None and host not in self.allowed_hosts:
            await self._reject(send, 421, "Unrecognized Host header.")
            return
        if scope.get("method", "GET") not in _SAFE_METHODS and not self._same_origin(headers, host):
            await self._reject(send, 403, "Cross-origin request blocked.")
            return

        query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
        authorized = self._authorized(headers)
        if scope["path"].startswith(("/api/", "/mcp")):
            if scope["path"] == "/mcp" and self._is_bearer(headers, self.mcp_token):
                authorized = True
            if not (authorized or self.dev):
                await self._reject(send, 401, "Session expired. Reload the Kovara page.")
                return
            await self.app(scope, receive, self._with_headers(send))
            return

        if "token" in query and self._matches(query.pop("token")):
            suffix = f"?{urlencode(query)}" if query else ""
            await self._respond(
                send, 303, b"", {"location": f"{scope['path']}{suffix}", "set-cookie": self._cookie()}
            )
            return
        if not (authorized or self.loopback or scope["path"].startswith("/assets/")):
            await self._reject(send, 401, "Open the URL printed by `kovara-cli web`.")
            return
        extra = {} if authorized else {"set-cookie": self._cookie()} if self.loopback else {}
        await self.app(scope, receive, self._with_headers(send, extra))

    def _same_origin(self, headers: Headers, host: str) -> bool:
        origin = headers.get("origin")
        if self.dev and origin in DEV_ORIGINS:
            return True
        fetch_site = headers.get("sec-fetch-site")
        if fetch_site is not None:
            return fetch_site in ("same-origin", "none")
        # Neither header: not a browser, and the token is still required
        return origin is None or urlsplit(origin).netloc.lower() == host

    @staticmethod
    def _is_bearer(headers: Headers, token: str | None) -> bool:
        scheme, _, credential = headers.get("authorization", "").partition(" ")
        return (
            token is not None
            and scheme.lower() == "bearer"
            and hmac.compare_digest(credential.strip().encode(), token.encode())
        )

    def _matches(self, candidate: str | None) -> bool:
        return candidate is not None and hmac.compare_digest(
            candidate.encode(), self.token.encode()
        )

    def _authorized(self, headers: Headers) -> bool:
        if self._matches(headers.get(TOKEN_HEADER)):
            return True
        if self._is_bearer(headers, self.token):
            return True
        try:
            morsel = SimpleCookie(headers.get("cookie", "")).get(self.cookie_name)
        except CookieError:
            return False
        return morsel is not None and self._matches(morsel.value)

    def _cookie(self) -> str:
        return f"{self.cookie_name}={self.token}; Path=/; HttpOnly; SameSite=Strict"

    @staticmethod
    def _with_headers(send: Send, extra: dict[str, str] | None = None) -> Send:
        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in _SECURITY_HEADERS.items():
                    headers.setdefault(key, value)
                for key, value in (extra or {}).items():
                    headers.append(key, value)
            await send(message)

        return _send

    async def _reject(self, send: Send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode()
        await self._respond(send, status, body, {"content-type": "application/json"})

    async def _respond(self, send: Send, status: int, body: bytes, headers: dict[str, str]) -> None:
        raw = [(k.encode(), v.encode("latin-1")) for k, v in headers.items()]
        raw.append((b"content-length", str(len(body)).encode()))
        guarded = self._with_headers(send)
        await guarded({"type": "http.response.start", "status": status, "headers": raw})
        await guarded({"type": "http.response.body", "body": body})
