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
    "ncbi_pmc": "https://pmc.ncbi.nlm.nih.gov",          # browser links only, never fetched
    "pmc_cloud": "https://pmc-oa-opendata.s3.amazonaws.com",
    "eutils": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
    "arxiv": "https://arxiv.org",
    "core": "https://api.core.ac.uk/v3",
    "osf": "https://osf.io",
    "doaj": "https://doaj.org/api",
    "zenodo": "https://zenodo.org/api",
    "doi": "https://doi.org",                            # Handle REST API only (/api/handles/)
    "handle": "https://hdl.handle.net",                  # Handle REST API only (/api/handles/)
    "datacite": "https://api.datacite.org",
    "figshare": "https://api.figshare.com/v2",
    "hal": "https://api.archives-ouvertes.fr",
    "eric": "https://api.ies.ed.gov/eric",
    "eric_files": "https://files.eric.ed.gov",
    "osti": "https://www.osti.gov/api/v1",
    "jalc": "https://api.japanlinkcenter.org",
    "biorxiv_api": "https://api.biorxiv.org",
    "biorxiv_site": "https://www.biorxiv.org",           # browser links only, never fetched
    "medrxiv_site": "https://www.medrxiv.org",           # browser links only, never fetched
    "openaire": "https://api.openaire.eu/graph/v2",
}

# Refuse URLs that resolve to private, loopback or link-local addresses: PDF
# links come from third-party API responses and must not reach the local network.
ALLOW_PRIVATE_HOSTS = False
MAX_BYTES = 100 * 1024 * 1024
DEFAULT_TIMEOUT = 30
MIN_INTERVAL_PER_HOST = 1.0   # seconds between two requests to the same host
# Longer pauses that a host's own terms or robots.txt ask for (checked 2026-12-10; see
# references/sources.md). A Crawl-delay read from robots.txt at run time is added per client.
HOST_MIN_INTERVAL: dict[str, float] = {
    "arxiv.org": 3.0,                      # arXiv API terms: one request every three seconds
    "export.arxiv.org": 3.0,
    "osf.io": 10.0,                        # osf.io/robots.txt Crawl-delay: 10
    "openknowledge.worldbank.org": 10.0,   # robots.txt Crawl-delay: 10
    "www.psycharchives.org": 2.0,          # robots.txt Crawl-delay: 2
    "philpapers.org": 2.0,
}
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

    def __init__(self, state: str, reason: str, status: int | None = None, retried: bool = False):
        super().__init__(reason)
        self.state = state
        self.reason = reason
        self.status = status
        self.retried = retried   # True when a 429 was already retried once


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


def canonical_host(hostname: str) -> str:
    """The host as the network layer reaches it: IDNA (nameprep: full-width letters,
    the ideographic full stop "。" and other dot forms, zero-width characters),
    lower case, no trailing dot. The host policy and the safety check both match this
    form, so a host spelled another way cannot slip past them. Raises UnsafeURL for a
    host with a percent sign (urllib unquotes it before connecting, so the host
    reached would not be the host checked) or one that IDNA cannot encode."""
    host = (hostname or "").strip()
    if "%" in host:
        raise UnsafeURL(f"percent-encoded host: {host!r}")
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise UnsafeURL(f"host cannot be encoded: {host!r}") from exc
    return host.lower().rstrip(".")


def assert_safe_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURL(f"unsupported URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise UnsafeURL("URL has no host")
    canonical_host(parsed.hostname)
    if ALLOW_PRIVATE_HOSTS:
        return
    if parsed.port and parsed.port not in (80, 443):
        raise UnsafeURL(f"unsupported port {parsed.port}")
    if not _host_is_public(parsed.hostname):
        raise UnsafeURL(f"{parsed.hostname} does not resolve to a public address")


# Set by af_policy: returns (site, why) for a URL on a site whose terms do not allow
# scripts, else None. A redirect there is not followed.
REDIRECT_GUARD: Callable[[str], tuple[str, str] | None] | None = None


class LinkOutRedirect(Exception):
    pass


# A per-request check of every redirect hop, on top of REDIRECT_GUARD: returns
# (state, reason) to refuse the hop, else None. Landing pages use it to require that
# every hop is on an allow-listed repository whose robots.txt allows the path.
HopCheck = Callable[[str], tuple[str, str] | None]


class RedirectRefused(Exception):
    def __init__(self, state: str, reason: str):
        super().__init__(reason)
        self.state = state
        self.reason = reason


class RedirectRefusedError(FetchError):
    """A redirect hop refused by the request's own hop check: the target was not fetched."""


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_safe_url(newurl)
        blocked = REDIRECT_GUARD(newurl) if REDIRECT_GUARD is not None else None
        if blocked:
            raise LinkOutRedirect(f"redirected to {blocked[0]}, whose terms do not allow scripts "
                                  f"({blocked[1]})")
        hop_check = getattr(req, "af_hop_check", None)
        if hop_check is not None:
            refused = hop_check(newurl)
            if refused:
                raise RedirectRefused(*refused)
        if code == 308:
            # Python 3.10's handler follows only 301-303 and 307 (308 came in 3.11); a 308
            # keeps the method exactly as a 307 does. osf.io/download/<id> answers 308.
            code = 307
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and hop_check is not None:
            new.af_hop_check = hop_check   # every later hop is checked too
        return new

    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302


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
        self.host_interval: dict[str, float] = {}   # Crawl-delay learned from robots.txt
        self._opener = urllib.request.build_opener(_SafeRedirect())

    def user_agent(self, polite: bool) -> str:
        base = f"article-finder/{VERSION} (+https://github.com/giladfeldman/article-finder)"
        return f"{base[:-1]}; mailto:{self.email})" if polite else base

    @staticmethod
    def _host_key(host: str) -> str:
        """One key per host however it is spelled, so a pause cannot be skipped by
        writing the host another way (upper case, full-width letters, a trailing dot)."""
        try:
            return canonical_host((host or "").rsplit("@", 1)[-1].split(":")[0])
        except UnsafeURL:
            return (host or "").lower()

    def interval_for(self, host: str) -> float:
        name = self._host_key(host)
        return max(self.min_interval, HOST_MIN_INTERVAL.get(name, 0.0),
                   self.host_interval.get(name, 0.0))

    def _pace(self, host: str) -> None:
        host = self._host_key(host)
        last = self._last.get(host)
        interval = self.interval_for(host)
        if last is not None and interval > 0:
            wait = interval - (time.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self._last[host] = time.monotonic()

    def request(self, url: str, *, headers: dict[str, str] | None = None,
                polite: bool = False, accept: str = "*/*",
                hop_check: HopCheck | None = None) -> tuple[bytes, str, str, int]:
        """Return (body, content_type, final_url, status) or raise FetchError.
        ``hop_check`` is asked about every redirect hop (see HopCheck)."""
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
            if hop_check is not None:
                req.af_hop_check = hop_check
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
                raise FetchError(state, f"HTTP {exc.code} {label}".strip(), exc.code,
                                 retried=attempt == 2) from exc
            except UnsafeURL as exc:
                raise FetchError(ERROR, f"refused unsafe redirect: {exc}") from exc
            except LinkOutRedirect as exc:
                raise FetchError(BLOCKED, str(exc)) from exc
            except RedirectRefused as exc:
                raise RedirectRefusedError(exc.state, exc.reason) from exc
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
        raise FetchError(BLOCKED, "HTTP 429 rate limited", 429, retried=True)

    def json(self, url: str, *, headers: dict[str, str] | None = None,
             polite: bool = False, hop_check: HopCheck | None = None) -> Any:
        body, _, _, _ = self.request(url, headers=headers, polite=polite,
                                     accept="application/json", hop_check=hop_check)
        try:
            return json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(ERROR, f"malformed JSON from {urllib.parse.urlparse(url).netloc}") from exc

    def pdf(self, url: str, *, hop_check: HopCheck | None = None) -> tuple[bytes, str, str]:
        body, ctype, final, _ = self.request(
            url, accept="application/pdf,application/octet-stream;q=0.9,*/*;q=0.1",
            hop_check=hop_check)
        return body, ctype, final


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return 2.0
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
