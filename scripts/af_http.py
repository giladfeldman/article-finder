"""HTTP access: one place for every service base URL, a polite client, and the
mapping from HTTP results to the per-source outcome states.

Tests point BASE_URLS at a local fixture server and set ALLOW_PRIVATE_HOSTS.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from af_config import VERSION

BASE_URLS: dict[str, str] = {
    "unpaywall": "https://api.unpaywall.org/v2",
    "crossref": "https://api.crossref.org",
    "openalex": "https://api.openalex.org",
    "semantic_scholar": "https://api.semanticscholar.org/graph/v1",
    "europe_pmc_api": "https://www.ebi.ac.uk/europepmc/webservices/rest",
    "europe_pmc_site": "https://europepmc.org",
    "ncbi_pmc": "https://pmc.ncbi.nlm.nih.gov",
    "arxiv": "https://arxiv.org",
    "core": "https://api.core.ac.uk/v3",
    "osf": "https://osf.io",
    "doaj": "https://doaj.org/api",
    "zenodo": "https://zenodo.org/api",
    "doi": "https://doi.org",
}

# Refuse URLs that resolve to private, loopback or link-local addresses: PDF
# links come from third-party API responses and must not reach the local network.
ALLOW_PRIVATE_HOSTS = False
MAX_BYTES = 100 * 1024 * 1024
DEFAULT_TIMEOUT = 30
MIN_INTERVAL_PER_HOST = 1.0   # seconds between two requests to the same host
MAX_RETRY_AFTER = 10.0        # one retry after a 429, if the wait is at most this

# Outcome states, shared by every source.
OK = "ok"
NOT_FOUND = "not_found"
BLOCKED = "blocked"
SKIPPED = "skipped"
SKIPPED_UPSTREAM = "skipped_upstream_failed"
ERROR = "error"


class UnsafeURL(ValueError):
    pass


class HostNotFound(OSError):
    """DNS lookup failed: a network problem or a dead host, not an unsafe URL."""


class FetchError(Exception):
    """A request that did not produce a usable response, already classified."""

    def __init__(self, state: str, reason: str, status: int | None = None):
        super().__init__(reason)
        self.state = state
        self.reason = reason
        self.status = status


def _host_is_public(hostname: str) -> bool:
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise HostNotFound(f"{hostname} does not resolve (DNS lookup failed)") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            return False
    return True


def assert_safe_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURL(f"unsupported URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise UnsafeURL("URL has no host")
    if ALLOW_PRIVATE_HOSTS:
        return
    if parsed.port and parsed.port not in (80, 443):
        raise UnsafeURL(f"unsupported port {parsed.port}")
    if not _host_is_public(parsed.hostname):
        raise UnsafeURL(f"{parsed.hostname} does not resolve to a public address")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_safe_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def classify_status(status: int) -> str:
    if status in (401, 402, 403, 407, 429, 451):
        return BLOCKED
    if status in (404, 410):
        return NOT_FOUND
    return ERROR


class HttpClient:
    """urllib client with a per-host pause, one polite retry after 429, and
    the contact email only where a service asks for it."""

    def __init__(self, email: str, *, timeout: int = DEFAULT_TIMEOUT,
                 sleep: Callable[[float], None] = time.sleep,
                 min_interval: float | None = None):
        self.email = email
        self.timeout = timeout
        self.sleep = sleep
        self.min_interval = MIN_INTERVAL_PER_HOST if min_interval is None else min_interval
        self._last: dict[str, float] = {}
        self._opener = urllib.request.build_opener(_SafeRedirect())

    def user_agent(self, polite: bool) -> str:
        base = f"article-finder/{VERSION} (+https://github.com/giladfeldman/article-finder)"
        return f"{base[:-1]}; mailto:{self.email})" if polite else base

    def _pace(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None and self.min_interval > 0:
            wait = self.min_interval - (time.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self._last[host] = time.monotonic()

    def request(self, url: str, *, headers: dict[str, str] | None = None,
                polite: bool = False, accept: str = "*/*") -> tuple[bytes, str, str, int]:
        """Return (body, content_type, final_url, status) or raise FetchError."""
        try:
            assert_safe_url(url)
        except UnsafeURL as exc:
            raise FetchError(ERROR, f"refused unsafe URL: {exc}") from exc
        except HostNotFound as exc:
            raise FetchError(ERROR, f"network error: {exc}") from exc
        req_headers = {"User-Agent": self.user_agent(polite), "Accept": accept}
        req_headers.update(headers or {})
        host = urllib.parse.urlparse(url).netloc
        for attempt in (1, 2):
            self._pace(host)
            req = urllib.request.Request(url, headers=req_headers)
            try:
                with self._opener.open(req, timeout=self.timeout) as resp:
                    body = resp.read(MAX_BYTES + 1)
                    if len(body) > MAX_BYTES:
                        # Cutting it would hand a cut-off file to the identity check.
                        raise FetchError(ERROR, f"response larger than {MAX_BYTES // (1024 * 1024)} MB")
                    return (body, resp.headers.get("content-type", ""),
                            resp.geturl() or url, resp.status)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 1:
                    wait = _retry_after(exc.headers.get("Retry-After"))
                    if wait is not None and wait <= MAX_RETRY_AFTER:
                        self.sleep(wait)
                        continue
                state = classify_status(exc.code)
                label = "rate limited" if exc.code == 429 else (exc.reason or "")
                raise FetchError(state, f"HTTP {exc.code} {label}".strip(), exc.code) from exc
            except UnsafeURL as exc:
                raise FetchError(ERROR, f"refused unsafe redirect: {exc}") from exc
            except HostNotFound as exc:
                raise FetchError(ERROR, f"network error on redirect: {exc}") from exc
            except urllib.error.URLError as exc:
                raise FetchError(ERROR, f"network error: {exc.reason}") from exc
            except TimeoutError as exc:
                raise FetchError(ERROR, "timed out") from exc
            except (ConnectionError, OSError) as exc:
                raise FetchError(ERROR, f"connection error: {exc}") from exc
            except (http.client.HTTPException, ValueError) as exc:
                # InvalidURL (a space or control character in a link), IncompleteRead, a
                # malformed status line: this one link failed, the search goes on.
                raise FetchError(ERROR, f"bad response or link: {type(exc).__name__}: {exc}") from exc
        raise FetchError(BLOCKED, "HTTP 429 rate limited", 429)

    def json(self, url: str, *, headers: dict[str, str] | None = None,
             polite: bool = False) -> Any:
        body, _, _, _ = self.request(url, headers=headers, polite=polite,
                                     accept="application/json")
        try:
            return json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(ERROR, f"malformed JSON from {urllib.parse.urlparse(url).netloc}") from exc

    def pdf(self, url: str) -> tuple[bytes, str, str]:
        body, ctype, final, _ = self.request(
            url, accept="application/pdf,application/octet-stream;q=0.9,*/*;q=0.1")
        return body, ctype, final


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return 2.0
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
