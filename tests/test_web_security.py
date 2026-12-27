"""The Web UI writes notes that agents later obey, so only its own pages may call the API."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from kovara.config import KovaraConfig
from kovara.services import ServiceCache
from kovara.web.server import create_app

LOCAL = "http://127.0.0.1:7337"
NOTE = {"path": "n/a", "title": "A", "body": "x"}


def _client(cfg: KovaraConfig, base_url: str = LOCAL, **kwargs) -> TestClient:
    return TestClient(create_app(cfg, **kwargs), base_url=base_url, follow_redirects=False)


@pytest.mark.parametrize("host", ["evil.example", "evil.example:7337", "127.0.0.1:9999", ""])
def test_foreign_host_header_is_rejected(kovara_config: KovaraConfig, host: str):
    client = _client(kovara_config, token="t")
    headers = {"host": host, "x-kovara-token": "t"}
    assert client.get("/api/info", headers=headers).status_code == 421
    assert client.get("/", headers=headers).status_code == 421


@pytest.mark.parametrize("host", ["127.0.0.1:7337", "localhost:7337", "[::1]:7337"])
def test_loopback_page_load_starts_a_session(kovara_config: KovaraConfig, host: str):
    client = _client(kovara_config, base_url=f"http://{host}")
    assert client.get("/api/info").status_code == 401
    page = client.get("/")
    cookie = page.headers["set-cookie"].lower()
    assert "kovara_session_7337=" in cookie
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/info").status_code == 200


def test_every_launch_uses_a_new_token(kovara_config: KovaraConfig):
    first, second = _client(kovara_config), _client(kovara_config)
    first.get("/")
    second.cookies.update(first.cookies)
    assert second.get("/api/info").status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},  # another localhost port is "same-site"
        {"origin": "http://localhost:5173"},
        {"origin": "null"},
    ],
)
def test_writes_from_other_origins_are_rejected(kovara_config: KovaraConfig, headers: dict):
    client = _client(kovara_config)
    client.get("/")
    assert client.post("/api/doc", json=NOTE, headers=headers).status_code == 403
    assert client.post("/api/doc", json=NOTE, headers={"origin": LOCAL}).status_code == 201


def test_vite_origin_needs_explicit_dev_mode(kovara_config: KovaraConfig, monkeypatch):
    vite = {"origin": "http://localhost:5173"}
    normal = _client(kovara_config)
    normal.get("/")
    assert "access-control-allow-origin" not in normal.get("/api/info", headers=vite).headers

    dev = _client(kovara_config, dev=True)
    assert dev.post("/api/doc", json=NOTE, headers=vite).status_code == 201
    assert dev.get("/api/info", headers=vite).headers["access-control-allow-origin"] == vite["origin"]
    assert dev.get("/api/info", headers={"host": "evil.example"}).status_code == 421

    monkeypatch.setenv("KOVARA_DEV_CORS", "1")
    assert _client(kovara_config).get("/api/info", headers=vite).status_code == 200


@pytest.mark.parametrize("bind", ["0.0.0.0", "192.168.1.20"])
def test_non_loopback_bind_requires_the_printed_token(kovara_config: KovaraConfig, bind: str):
    client = _client(kovara_config, "http://192.168.1.20:7337", host=bind, token="s3cret")
    assert client.get("/").status_code == 401
    assert client.get("/?token=wrong").status_code == 401
    assert client.get("/api/info").status_code == 401

    login = client.get("/?token=s3cret")
    assert login.status_code == 303
    assert "token" not in login.headers["location"]
    assert client.get("/").status_code == 200
    assert client.get("/api/info").status_code == 200


def test_token_header_works_for_scripts(kovara_config: KovaraConfig):
    client = _client(kovara_config, token="s3cret")
    assert client.get("/api/info", headers={"x-kovara-token": "s3cret"}).status_code == 200
    assert client.get("/api/info", headers={"authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/api/info", headers={"x-kovara-token": "nope"}).status_code == 401


def test_pages_cannot_be_framed_and_scripts_are_same_origin(kovara_config: KovaraConfig):
    headers = _client(kovara_config).get("/").headers
    csp = headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self'" in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"


def test_service_cache_builds_once_under_concurrency(kovara_config: KovaraConfig):
    cache = ServiceCache(kovara_config)
    barrier = threading.Barrier(8)
    built: list[int] = []

    def _get() -> None:
        barrier.wait()
        built.append(id(cache.get().index))

    threads = [threading.Thread(target=_get) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(built) == 8 and len(set(built)) == 1


def test_service_cache_reloads_when_config_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("KOVARA_HOME", str(tmp_path))
    cache = ServiceCache()
    first = cache.get()
    assert cache.get() is first
    (tmp_path / "config.toml").write_text("[freshness]\ngrace_days = 7\n")
    assert cache.get().config.freshness.grace_days == 7
