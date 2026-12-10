"""Legal open-access sources. Each collector asks one service where an open
copy of the article lives and returns a SourceReport.

Every report carries one state:

* ``ok``                       the service answered with at least one PDF link
* ``not_found``                the service answered: no (usable) copy, or the route
                               does not apply to this DOI
* ``blocked``                  401/403/429 or similar refusal
* ``skipped``                  not run, with the reason (``opt_in`` marks routes the
                               user has not switched on: CORE without a key, Zotero
                               not installed, guessed publisher links)
* ``skipped_upstream_failed``  depends on an earlier source that failed
* ``error``                    network error, server error, malformed answer

Only these services are contacted. There is no scraping of search engines,
no browser automation and no paywall or bot-check circumvention.
"""
from __future__ import annotations

import html
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import af_http
from af_http import BLOCKED, ERROR, NOT_FOUND, OK, SKIPPED, SKIPPED_UPSTREAM, FetchError, HttpClient


@dataclass
class Candidate:
    source: str
    url: str
    note: str = ""


@dataclass
class SourceReport:
    source: str
    state: str
    reason: str = ""
    candidates: list[Candidate] = field(default_factory=list)
    elapsed_ms: int = 0
    opt_in: bool = False
    applicable: bool = True   # False: the route does not apply to this DOI; no service was asked

    def to_dict(self) -> dict:
        out = {"source": self.source, "state": self.state, "reason": self.reason,
               "links": len(self.candidates), "elapsed_ms": self.elapsed_ms}
        if self.opt_in:
            out["opt_in"] = True
        if not self.applicable:
            out["applicable"] = False
        return out


@dataclass
class Context:
    doi: str
    http: HttpClient
    settings: dict[str, str]
    try_publisher_urls: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    reports: dict[str, SourceReport] = field(default_factory=dict)

    def failed(self, source: str) -> bool:
        rep = self.reports.get(source)
        return rep is None or rep.state in (BLOCKED, ERROR, SKIPPED, SKIPPED_UPSTREAM)

    def set_title(self, title: Any) -> None:
        if isinstance(title, list):
            title = title[0] if title else ""
        if title and not self.meta.get("title"):
            self.meta["title"] = html.unescape(re.sub(r"<[^>]+>", "", str(title))).strip()


def _q(text: str) -> str:
    return urllib.parse.quote(text, safe="")


def _http_url(url: Any) -> str | None:
    if not url or not isinstance(url, str):
        return None
    url = html.unescape(url.strip())
    return url if url.startswith(("http://", "https://")) else None


def _report(source: str, cands: list[Candidate], empty_reason: str) -> SourceReport:
    seen, unique = set(), []
    for c in cands:
        if c.url not in seen:
            seen.add(c.url)
            unique.append(c)
    if unique:
        return SourceReport(source, OK, f"{len(unique)} link(s)", unique)
    return SourceReport(source, NOT_FOUND, empty_reason)


# ── Collectors ─────────────────────────────────────────────────────────────
def unpaywall(ctx: Context) -> SourceReport:
    email = ctx.settings["ACADEMIC_EMAIL"]
    url = f"{af_http.BASE_URLS['unpaywall']}/{_q(ctx.doi)}?email={_q(email)}"
    data = ctx.http.json(url)
    if not isinstance(data, dict) or "is_oa" not in data:
        return SourceReport("unpaywall", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title"))
    cands = []
    locations = [data.get("best_oa_location") or {}] + list(data.get("oa_locations") or [])
    for loc in locations:
        if isinstance(loc, dict):
            link = _http_url(loc.get("url_for_pdf"))
            if link:
                cands.append(Candidate("unpaywall", link,
                                       f"{loc.get('host_type') or ''} {loc.get('version') or ''}".strip()))
    why = "no open-access PDF location" if data.get("is_oa") is False else "no PDF link among open locations"
    return _report("unpaywall", cands, why)


def crossref(ctx: Context) -> SourceReport:
    data = ctx.http.json(f"{af_http.BASE_URLS['crossref']}/works/{_q(ctx.doi)}", polite=True)
    msg = (data or {}).get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        return SourceReport("crossref", ERROR, "unexpected answer shape")
    ctx.set_title(msg.get("title"))
    if msg.get("publisher"):
        ctx.meta.setdefault("publisher", msg.get("publisher"))
    cands = []
    for link in msg.get("link") or []:
        if not isinstance(link, dict):
            continue
        ctype = (link.get("content-type") or "").lower()
        if ctype in ("application/pdf", "unspecified"):
            url = _http_url(link.get("URL"))
            if url:
                cands.append(Candidate("crossref", url, f"publisher link ({ctype})"))
    return _report("crossref", cands, "no PDF links deposited with Crossref")


def openalex(ctx: Context) -> SourceReport:
    email = ctx.settings["ACADEMIC_EMAIL"]
    url = f"{af_http.BASE_URLS['openalex']}/works/doi:{_q(ctx.doi)}?mailto={_q(email)}"
    data = ctx.http.json(url, polite=True)
    if not isinstance(data, dict) or "id" not in data:
        return SourceReport("openalex", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title") or data.get("display_name"))
    ids = data.get("ids") or {}
    if ids.get("pmcid"):
        ctx.meta.setdefault("pmcids", []).append(str(ids["pmcid"]))
    cands = []
    best = data.get("best_oa_location") or {}
    locs = [best] + list(data.get("locations") or [])
    for loc in locs:
        if isinstance(loc, dict):
            link = _http_url(loc.get("pdf_url"))
            if link:
                cands.append(Candidate("openalex", link, "location pdf_url"))
    oa = _http_url((data.get("open_access") or {}).get("oa_url"))
    if oa and _pdf_like_url(oa):
        cands.append(Candidate("openalex", oa, "open_access.oa_url"))
    return _report("openalex", cands, "no open-access PDF location")


def semantic_scholar(ctx: Context) -> SourceReport:
    url = (f"{af_http.BASE_URLS['semantic_scholar']}/paper/DOI:{_q(ctx.doi)}"
           "?fields=title,openAccessPdf,externalIds")
    headers = {}
    if ctx.settings.get("S2_API_KEY"):
        headers["x-api-key"] = ctx.settings["S2_API_KEY"]
    data = ctx.http.json(url, headers=headers)
    if not isinstance(data, dict) or "paperId" not in data:
        return SourceReport("semantic_scholar", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title"))
    ext = data.get("externalIds") or {}
    ctx.meta["s2_external_ids"] = ext
    if ext.get("ArXiv"):
        ctx.meta["arxiv_id"] = str(ext["ArXiv"])
    if ext.get("PubMedCentral"):
        ctx.meta.setdefault("pmcids", []).append(str(ext["PubMedCentral"]))
    cands = []
    link = _http_url((data.get("openAccessPdf") or {}).get("url"))
    if link:
        cands.append(Candidate("semantic_scholar", link, "openAccessPdf"))
    return _report("semantic_scholar", cands, "no open-access PDF listed")


_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$")


def arxiv(ctx: Context) -> SourceReport:
    match = _ARXIV_DOI.match(ctx.doi)
    arxiv_id = match.group(1) if match else ctx.meta.get("arxiv_id")
    if not arxiv_id:
        if ctx.failed("semantic_scholar"):
            return SourceReport("arxiv", SKIPPED_UPSTREAM,
                                "arXiv id comes from Semantic Scholar, which did not answer")
        return SourceReport("arxiv", NOT_FOUND, "no arXiv version known for this DOI", applicable=False)
    return _report("arxiv", [Candidate("arxiv", f"{af_http.BASE_URLS['arxiv']}/pdf/{arxiv_id}",
                                       "arXiv PDF")], "")


def _pmc_links(pmcid: str, source: str) -> list[Candidate]:
    # Europe PMC's render URL first: NCBI's own PDF link often refuses scripts.
    return [Candidate(source, f"{af_http.BASE_URLS['europe_pmc_site']}/articles/{pmcid}?pdf=render",
                      "Europe PMC render"),
            Candidate(source, f"{af_http.BASE_URLS['ncbi_pmc']}/articles/{pmcid}/pdf/", "PMC")]


def _norm_pmcid(raw: Any) -> str | None:
    """Accept every shape the services use for a PMC id: "PMC2874058",
    "2874058", and links such as OpenAlex's ".../pmc/articles/2874058".
    Only called on fields that hold a PMC id, so bare digits are safe."""
    text = str(raw or "").strip().rstrip("/")
    match = re.search(r"PMC(\d+)", text, re.IGNORECASE)
    if not match:
        match = re.search(r"(?:^|/pmc/articles/)(\d+)$", text, re.IGNORECASE)
    return f"PMC{match.group(1)}" if match else None


def europe_pmc_search(http: HttpClient, query: str) -> list[dict]:
    url = (f"{af_http.BASE_URLS['europe_pmc_api']}/search?query={_q(query)}"
           "&format=json&resultType=core&pageSize=5")
    data = http.json(url)
    if not isinstance(data, dict) or "resultList" not in data:
        raise FetchError(ERROR, "unexpected answer shape from Europe PMC")
    results = ((data.get("resultList") or {}).get("result")) or []
    return [r for r in results if isinstance(r, dict)]


def europe_pmc(ctx: Context) -> SourceReport:
    results = europe_pmc_search(ctx.http, f'DOI:"{ctx.doi}"')
    cands = []
    for item in results:
        if (item.get("doi") or "").lower() != ctx.doi:
            continue
        ctx.set_title(item.get("title"))
        pmcid = _norm_pmcid(item.get("pmcid"))
        if pmcid and item.get("isOpenAccess", "Y") in ("Y", "y", True):
            cands.extend(_pmc_links(pmcid, "europe_pmc"))
        for ft in ((item.get("fullTextUrlList") or {}).get("fullTextUrl")) or []:
            if (isinstance(ft, dict) and (ft.get("documentStyle") or "").lower() == "pdf"
                    and (ft.get("availabilityCode") or "").upper() in ("OA", "F")):
                link = _http_url(ft.get("url"))
                if link:
                    cands.append(Candidate("europe_pmc", link, "fullTextUrlList (open)"))
    return _report("europe_pmc", cands, "no open full text in Europe PMC")


def pmc(ctx: Context) -> SourceReport:
    ids = [p for p in (_norm_pmcid(x) for x in ctx.meta.get("pmcids", [])) if p]
    if not ids:
        # Either service may be the only one that knows the PMC id, so "no id" is proven
        # only when both answered.
        failed = [s for s in ("openalex", "semantic_scholar") if ctx.failed(s)]
        if failed:
            return SourceReport("pmc", SKIPPED_UPSTREAM,
                                "PMC id comes from OpenAlex and Semantic Scholar; "
                                f"{' and '.join(failed)} did not answer")
        return SourceReport("pmc", NOT_FOUND, "no PMC id known for this DOI", applicable=False)
    cands = []
    for pmcid in dict.fromkeys(ids):
        cands.extend(_pmc_links(pmcid, "pmc"))
    return _report("pmc", cands, "")


def core(ctx: Context) -> SourceReport:
    key = ctx.settings.get("CORE_API_KEY")
    if not key:
        return SourceReport("core", SKIPPED, "no CORE_API_KEY (free key: https://core.ac.uk/services/api)",
                            opt_in=True)
    data = ctx.http.json(f"{af_http.BASE_URLS['core']}/outputs/doi/{_q(ctx.doi)}",
                         headers={"Authorization": f"Bearer {key}"})
    if not isinstance(data, dict):
        return SourceReport("core", ERROR, "unexpected answer shape")
    cands = []
    for name in ("downloadUrl", "fullTextLink"):
        link = _http_url(data.get(name))
        if link:
            cands.append(Candidate("core", link, name))
    return _report("core", cands, "no download link in CORE")


_OSF_DOI = re.compile(r"^10\.(31234|31219|17605|31235|31236|35542)/osf\.io/([a-z0-9_]+)$")


def osf(ctx: Context) -> SourceReport:
    match = _OSF_DOI.match(ctx.doi)
    if not match:
        return SourceReport("osf", NOT_FOUND, "not an OSF / PsyArXiv DOI", applicable=False)
    slug = match.group(2)
    base = af_http.BASE_URLS["osf"]
    cands = [Candidate("osf", f"{base}/{slug}/download", "OSF download")]
    if match.group(1) == "31234":
        cands.append(Candidate("osf", f"{base}/preprints/psyarxiv/{slug}/download", "PsyArXiv"))
    return _report("osf", cands, "")


def doaj(ctx: Context) -> SourceReport:
    query = _q(f'doi:"{ctx.doi}"')
    data = ctx.http.json(f"{af_http.BASE_URLS['doaj']}/search/articles/{query}")
    if not isinstance(data, dict) or "results" not in data:
        return SourceReport("doaj", ERROR, "unexpected answer shape")
    cands = []
    for item in data.get("results") or []:
        bib = (item or {}).get("bibjson") or {}
        for link in bib.get("link") or []:
            if isinstance(link, dict) and (link.get("type") or "").lower() == "fulltext":
                url = _http_url(link.get("url"))
                if url:
                    cands.append(Candidate("doaj", url, "DOAJ full-text link"))
    return _report("doaj", cands, "not in the Directory of Open Access Journals")


_ZENODO_DOI = re.compile(r"^10\.5281/zenodo\.(\d+)$")


def zenodo(ctx: Context) -> SourceReport:
    match = _ZENODO_DOI.match(ctx.doi)
    if not match:
        return SourceReport("zenodo", NOT_FOUND, "not a Zenodo DOI", applicable=False)
    data = ctx.http.json(f"{af_http.BASE_URLS['zenodo']}/records/{match.group(1)}")
    if not isinstance(data, dict):
        return SourceReport("zenodo", ERROR, "unexpected answer shape")
    ctx.set_title((data.get("metadata") or {}).get("title"))
    cands = []
    for f in data.get("files") or []:
        if isinstance(f, dict) and str(f.get("key", "")).lower().endswith(".pdf"):
            link = _http_url((f.get("links") or {}).get("self"))
            if link:
                cands.append(Candidate("zenodo", link, f"file {f.get('key')}"))
    return _report("zenodo", cands, "record has no PDF file")


_META_PDF = [
    re.compile(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']citation_pdf_url', re.I),
]
_PUBLISHER_PATTERNS = [
    "https://journals.sagepub.com/doi/pdf/{doi}",
    "https://onlinelibrary.wiley.com/doi/pdf/{doi}",
    "https://www.tandfonline.com/doi/pdf/{doi}",
    "https://royalsocietypublishing.org/doi/pdf/{doi}",
    "https://link.springer.com/content/pdf/{doi}.pdf",
]


def publisher(ctx: Context) -> SourceReport:
    """Off by default (--try-publisher-urls). The publisher's own landing page
    link plus guessed PDF addresses for a few large publishers. These mostly
    work only on a campus network with a subscription; a 401/403 is 'blocked'."""
    if not ctx.try_publisher_urls:
        return SourceReport("publisher", SKIPPED,
                            "publisher pages not tried (opt in with --try-publisher-urls; "
                            "usually works only on a campus network)", opt_in=True)
    cands: list[Candidate] = []
    landing_note = ""
    try:
        body, _, final, _ = ctx.http.request(f"{af_http.BASE_URLS['doi']}/{urllib.parse.quote(ctx.doi)}",
                                             accept="text/html,application/xhtml+xml")
        text = body.decode("utf-8", errors="replace")
        ctx.meta["publisher_host"] = urllib.parse.urlparse(final).hostname
        for pattern in _META_PDF:
            for href in pattern.findall(text):
                link = _http_url(urllib.parse.urljoin(final, html.unescape(href)))
                if link:
                    cands.append(Candidate("publisher", link, "citation_pdf_url on landing page"))
    except FetchError as exc:
        landing_note = f"landing page: {exc.reason}; "
    quoted = urllib.parse.quote(ctx.doi, safe="/")
    for pattern in _PUBLISHER_PATTERNS:
        cands.append(Candidate("publisher", pattern.format(doi=quoted), "guessed publisher PDF address"))
    rep = _report("publisher", cands, "no publisher link")
    rep.reason = landing_note + rep.reason
    return rep


def _pdf_like_url(url: str) -> bool:
    low = url.lower()
    return ".pdf" in low or "/pdf" in low or "pdf=" in low


COLLECTORS: list[tuple[str, Callable[[Context], SourceReport]]] = [
    ("unpaywall", unpaywall),
    ("crossref", crossref),
    ("openalex", openalex),
    ("semantic_scholar", semantic_scholar),
    ("arxiv", arxiv),
    ("europe_pmc", europe_pmc),
    ("pmc", pmc),
    ("core", core),
    ("osf", osf),
    ("doaj", doaj),
    ("zenodo", zenodo),
    ("publisher", publisher),
]


def run_collector(name: str, fn: Callable[[Context], SourceReport], ctx: Context) -> SourceReport:
    start = time.monotonic()
    try:
        rep = fn(ctx)
    except FetchError as exc:
        rep = SourceReport(name, exc.state, exc.reason)
    except Exception as exc:  # noqa: BLE001 - a parsing bug in one source must not hide the others
        rep = SourceReport(name, ERROR, f"{type(exc).__name__}: {exc}")
    rep.elapsed_ms = int((time.monotonic() - start) * 1000)
    ctx.reports[name] = rep
    return rep
