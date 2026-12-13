"""Shared fixtures: a local HTTP fixture server standing in for every service,
and an isolated home, config folder and repository for each test.

No test touches the network: every base URL points at 127.0.0.1.
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
TESTS = ROOT / "tests"
for p in (str(SCRIPTS), str(TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import af_http  # noqa: E402

EMAIL = "tester@example.org"
SERVICES = list(af_http.BASE_URLS)


class FixtureServer:
    """Routes are (method-less) path prefixes under /<service>/..., checked in order.
    A response is (status, content_type, body_bytes[, extra_headers]) or a callable
    taking the request path and returning one."""

    def __init__(self):
        self.routes: list[tuple[str, object]] = []
        self.requests: list[dict] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep test output quiet
                return

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                path = urllib.parse.unquote(parsed.path)
                server.requests.append({"path": path, "query": urllib.parse.unquote(parsed.query),
                                        "headers": dict(self.headers)})
                resp = (404, "application/json", b'{"error": "not found"}')
                for prefix, r in server.routes:
                    if path.startswith(prefix):
                        resp = r(path) if callable(r) else r
                        break
                status, ctype, body = resp[:3]
                extra = resp[3] if len(resp) > 3 else {}
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, service: str, rest: str = "") -> str:
        return f"{self.base}/{service}{rest}"

    def route(self, prefix: str, response) -> None:
        self.routes.append((prefix, response))

    def json(self, prefix: str, data, status: int = 200) -> None:
        self.route(prefix, (status, "application/json", json.dumps(data).encode()))

    def pdf(self, prefix: str, data: bytes, ctype: str = "application/pdf") -> None:
        self.route(prefix, (200, ctype, data))

    def hits(self, prefix: str) -> list[dict]:
        return [r for r in self.requests if r["path"].startswith(prefix)]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    srv = FixtureServer()
    yield srv
    srv.close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Isolated home and config folder; a repository whose path has a space and
    non-ASCII characters; the contact email set; nothing from the real machine."""
    h = tmp_path / "home dir"
    h.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("APPDATA", str(h / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    cfg = h / "config"
    monkeypatch.setenv("ARTICLE_FINDER_CONFIG_DIR", str(cfg))
    repo = tmp_path / "Repo ü 文献"
    repo.mkdir()
    monkeypatch.setenv("ARTICLE_REPOSITORY", str(repo))
    monkeypatch.setenv("ACADEMIC_EMAIL", EMAIL)
    for var in ("ZOTERO_DATA_DIR", "CORE_API_KEY", "S2_API_KEY", "OPENALEX_API_KEY",
                "ARTICLE_FINDER_NO_EVENTS"):
        monkeypatch.delenv(var, raising=False)
    return {"home": h, "config": cfg, "repo": repo}


@pytest.fixture
def net(server, home, monkeypatch):
    """Every service base URL redirected to the fixture server."""
    for name in SERVICES:
        monkeypatch.setitem(af_http.BASE_URLS, name, server.url(name))
    monkeypatch.setattr(af_http, "ALLOW_PRIVATE_HOSTS", True)
    monkeypatch.setattr(af_http, "MIN_INTERVAL_PER_HOST", 0.0)
    monkeypatch.setattr(af_http, "MAX_RETRY_AFTER", 0.5)
    return server


def run_find(args: list[str], capsys) -> tuple[int, list[dict], str]:
    import find_pdf
    code = find_pdf.main(args)
    out, err = capsys.readouterr()
    docs = [json.loads(line) for line in out.splitlines() if line.strip().startswith("{")]
    if "--pretty" in args:
        docs = [json.loads(out)]
    return code, docs, err


def by_source(doc: dict) -> dict[str, dict]:
    return {s["source"]: s for s in doc["sources"]}
