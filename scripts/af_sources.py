"""Legal open-access sources. Each collector asks one service where an open
copy of the article lives and returns a SourceReport.

Every report carries one state:

* ``ok``                       the service answered with at least one PDF link
* ``not_found``                the service answered: no (usable) copy, or the route
                               does not apply to this DOI
* ``blocked``                  401/403/429 or similar refusal
* ``skipped``                  not run, with the reason (``opt_in`` marks routes the
                               user has not switched on: CORE without a key, Zotero
                               not installed, guessed publisher links; ``link_out``
                               marks links on sites whose terms do not allow scripts,
                               handed to the user's browser instead, see af_policy)
* ``skipped_upstream_failed``  depends on an earlier source that failed
* ``error``                    network error, server error, malformed answer

Only these services are contacted. There is no scraping of search engines,
no browser automation and no paywall or bot-check circumvention. Every link,
whichever service supplied it, passes the host policy in af_policy before it
is fetched.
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
import af_policy
import af_publishers
import af_repo
from af_http import (
    BLOCKED,
    ERROR,
    NOT_FOUND,
    OK,
    SKIPPED,
    SKIPPED_UPSTREAM,
    FetchError,
    HttpClient,
    RedirectRefusedError,
)


@dataclass
class Candidate:
    source: str
    url: str
    note: str = ""
    # "" = the requested version; "latest" = the latest version of a versioned DOI
    # (OSF unversioned id, the Figshare item without its .vN), so not necessarily the
    # version asked for.
    version: str = ""
    # True for a link whose robots.txt must allow it: a PDF link read from a landing
    # page, and the opt-in publisher links. robots.txt is checked before the download
    # and for every redirect hop of it.
    robots: bool = False
    # True when the service does not say the link is a file (a "full text" link that
    # is often the article's web page). Such a link is fetched as a PDF only when its
    # address names a file; otherwise it goes the landing-page way (apply_host_policy).
    landing: bool = False


@dataclass
class SourceReport:
    source: str
    state: str
    reason: str = ""
    candidates: list[Candidate] = field(default_factory=list)
    elapsed_ms: int = 0
    opt_in: bool = False
    applicable: bool = True   # False: the route does not apply to this DOI; no service was asked
    browser_links: list[str] = field(default_factory=list)   # for the user's browser, never fetched

    @property
    def link_out(self) -> bool:
        """Skipped only because its links are on sites whose terms do not allow scripts."""
        return self.state == SKIPPED and bool(self.browser_links)

    def to_dict(self) -> dict:
        out = {"source": self.source, "state": self.state, "reason": self.reason,
               "links": len(self.candidates), "elapsed_ms": self.elapsed_ms}
        if self.opt_in:
            out["opt_in"] = True
        if not self.applicable:
            out["applicable"] = False
        if self.browser_links:
            out["browser_links"] = len(self.browser_links)
        if self.link_out:
            out["link_out"] = True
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

    def add_pmcid(self, raw: Any) -> None:
        pmcid = _norm_pmcid(raw)
        if pmcid and pmcid not in self.meta.setdefault("pmcids", []):
            self.meta["pmcids"].append(pmcid)

    def set_title(self, title: Any) -> None:
        if isinstance(title, list):
            title = title[0] if title else ""
        if title and not self.meta.get("title"):
            self.meta["title"] = html.unescape(re.sub(r"<[^>]+>", "", str(title))).strip()


def _q(text: str) -> str:
    return urllib.parse.quote(text, safe="")


def _doi_path(doi: str) -> str:
    """The DOI as a URL path: "?", "#", ";" and "%" escaped, so the whole DOI is the
    path (a raw "#" would end the URL there). "/" and parentheses stay readable."""
    return urllib.parse.quote(doi, safe="/()")


def _http_url(url: Any) -> str | None:
    """An http(s) link that the URL parser can read, else None: a malformed link
    ("http://[::1", a port above 65535) would raise ValueError in the host policy, outside
    any collector's error handling, and end the run."""
    if not url or not isinstance(url, str):
        return None
    url = html.unescape(url.strip())
    if not url.startswith(("http://", "https://")):
        return None
    try:
        urllib.parse.urlsplit(url).port   # .port raises ValueError for a bad host or port
    except ValueError:
        return None
    return url


def _joined_url(base: str, href: str) -> str | None:
    """A link read from a page, made absolute; None when it cannot be parsed (urljoin
    raises ValueError on "http://[::1"), so one bad link never loses the others."""
    try:
        return _http_url(urllib.parse.urljoin(base, html.unescape(href)))
    except ValueError:
        return None


# Characters that end or escape a quoted phrase in the Lucene / Solr / Elasticsearch
# query languages of Europe PMC, DOAJ, HAL and ERIC. A DOI with one is not sent: the
# query would ask for something else.
_QUERY_BREAKERS = ('"', "\\")


def _unquotable(source: str, doi: str) -> SourceReport | None:
    if any(ch in doi for ch in _QUERY_BREAKERS):
        return SourceReport(source, NOT_FOUND, "the DOI contains a quote or backslash, which this "
                            "service's search syntax cannot take inside a quoted phrase; not asked",
                            applicable=False)
    return None


def _text(raw: Any) -> str:
    """A field that should be a string; anything else (a number, a list) reads as "",
    so one malformed entry is skipped and the route goes on (review 2026-12-11, H7)."""
    return raw if isinstance(raw, str) else ""


def _norm_doi(raw: Any) -> str | None:
    return af_repo.normalize_doi(str(raw)) if raw else None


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
            landing = _http_url(loc.get("url_for_landing_page"))
            if landing and landing not in ctx.meta.setdefault("landing_urls", []):
                ctx.meta["landing_urls"].append(landing)
    why = "no open-access PDF location" if data.get("is_oa") is False else "no PDF link among open locations"
    return _report("unpaywall", cands, why)


def crossref(ctx: Context) -> SourceReport:
    data = ctx.http.json(f"{af_http.BASE_URLS['crossref']}/works/{_q(ctx.doi)}", polite=True)
    msg = (data or {}).get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        return SourceReport("crossref", ERROR, "unexpected answer shape")
    ctx.meta["crossref_known"] = True
    ctx.set_title(msg.get("title"))
    if msg.get("publisher"):
        ctx.meta.setdefault("publisher", msg.get("publisher"))
    for rel in ((msg.get("relation") or {}).get("has-preprint")) or []:
        if isinstance(rel, dict) and (rel.get("id-type") or "doi").lower() == "doi":
            pre = _norm_doi(rel.get("id"))
            if pre and pre != ctx.doi and pre not in ctx.meta.setdefault("preprint_dois", []):
                ctx.meta["preprint_dois"].append(pre)
    cands = []
    for link in msg.get("link") or []:
        if not isinstance(link, dict):
            continue
        ctype = _text(link.get("content-type")).lower()
        if ctype in ("application/pdf", "unspecified"):
            url = _http_url(link.get("URL"))
            if url:
                cands.append(Candidate("crossref", url, f"publisher link ({ctype})",
                                       landing=ctype == "unspecified"))
    return _report("crossref", cands, "no PDF links deposited with Crossref")


def openalex(ctx: Context) -> SourceReport:
    data = ctx.http.json(openalex_url(f"/works/doi:{_q(ctx.doi)}", ctx.settings), polite=True)
    if not isinstance(data, dict) or "id" not in data:
        return SourceReport("openalex", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title") or data.get("display_name"))
    record_doi = _norm_doi(data.get("doi"))
    if record_doi and record_doi != ctx.doi:
        # OpenAlex merged this DOI into another version's record (a preprint into its
        # journal article, or the reverse): its files may be that version. A found file
        # that prints this DOI is labelled with it (af_finder).
        # Only a journal-type record is "published"; a dataset, erratum or chapter is
        # not a version of the article, so it stays "unknown" (review 2026-12-11).
        # OpenAlex types repository records "article" too (a Zenodo or HAL deposit, live
        # 2026-12-11: a Zenodo deposit typed "article"), so "published" also needs the record's
        # own location to be a journal (consult round 2, 2026-12-11).
        kind = {"preprint": "preprint", "article": "published",
                "review": "published"}.get(str(data.get("type") or "").lower(), "unknown")
        primary = data.get("primary_location")
        source = primary.get("source") if isinstance(primary, dict) else None
        if kind == "published" and not (isinstance(source, dict) and source.get("type") == "journal"):
            kind = "unknown"
        ctx.meta.setdefault("merged_dois", {})[record_doi] = kind
    ids = data.get("ids") or {}
    if ids.get("pmcid"):
        ctx.add_pmcid(ids["pmcid"])
    pmid = re.search(r"(\d{1,9})/?$", str(ids.get("pmid") or ""))
    if pmid:
        ctx.meta.setdefault("pmid", pmid.group(1))
    cands = []
    best = data.get("best_oa_location") or {}
    locs = [best] + list(data.get("locations") or [])
    for loc in locs:
        if isinstance(loc, dict):
            link = _http_url(loc.get("pdf_url"))
            if link:
                cands.append(Candidate("openalex", link, "location pdf_url"))
            landing = _http_url(loc.get("landing_page_url"))
            if landing and landing not in ctx.meta.setdefault("landing_urls", []):
                ctx.meta["landing_urls"].append(landing)
    oa = _http_url((data.get("open_access") or {}).get("oa_url"))
    if oa and _pdf_like_url(oa):
        cands.append(Candidate("openalex", oa, "open_access.oa_url"))
    return _report("openalex", cands, "no open-access PDF location")


def openalex_url(path_and_query: str, settings: dict[str, str]) -> str:
    """OpenAlex address with the contact email and, when set, the user's free key.
    Without a key OpenAlex allows casual use; with one, a daily allowance."""
    sep = "&" if "?" in path_and_query else "?"
    url = f"{af_http.BASE_URLS['openalex']}{path_and_query}{sep}mailto={_q(settings['ACADEMIC_EMAIL'])}"
    if settings.get("OPENALEX_API_KEY"):
        url += f"&api_key={_q(settings['OPENALEX_API_KEY'])}"
    return url


S2_BACKOFF = 5.0   # seconds to wait once after a 429 that gave no usable Retry-After
S2_KEY_HINT = ("Semantic Scholar's shared pool is busy (HTTP 429). A free S2_API_KEY gives your "
               "own allowance: https://www.semanticscholar.org/product/api#api-key-form")
# Not PDF addresses: a DOI resolver or a known abstract page. Semantic Scholar lists
# them as openAccessPdf for some papers; fetching them gives an HTML page.
_S2_NOT_PDF = re.compile(r"^https?://(?:dx\.)?doi\.org/|^https?://(?:www\.)?osti\.gov/biblio/", re.I)


def semantic_scholar(ctx: Context) -> SourceReport:
    url = (f"{af_http.BASE_URLS['semantic_scholar']}/paper/DOI:{_q(ctx.doi)}"
           "?fields=title,openAccessPdf,externalIds")
    headers = {}
    if ctx.settings.get("S2_API_KEY"):
        headers["x-api-key"] = ctx.settings["S2_API_KEY"]
    try:
        data = ctx.http.json(url, headers=headers)
    except FetchError as exc:
        if exc.status != 429:
            raise
        if not exc.retried:
            # One more try after a pause, as the terms ask: never more than that.
            ctx.http.sleep(S2_BACKOFF)
            try:
                data = ctx.http.json(url, headers=headers)
            except FetchError as again:
                if again.status != 429:
                    raise
                return SourceReport("semantic_scholar", BLOCKED, S2_KEY_HINT)
        else:
            return SourceReport("semantic_scholar", BLOCKED, S2_KEY_HINT)
    if not isinstance(data, dict) or "paperId" not in data:
        return SourceReport("semantic_scholar", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title"))
    ext = data.get("externalIds") or {}
    ctx.meta["s2_external_ids"] = ext
    if ext.get("ArXiv"):
        ctx.meta["arxiv_id"] = str(ext["ArXiv"])
    if ext.get("PubMedCentral"):
        ctx.add_pmcid(ext["PubMedCentral"])
    if ext.get("PubMed"):
        ctx.meta.setdefault("pmid", str(ext["PubMed"]))
    cands = []
    link = _http_url((data.get("openAccessPdf") or {}).get("url"))
    if link and (_S2_NOT_PDF.match(link) or _resolver_handle(link)):
        if link not in ctx.meta.setdefault("landing_urls", []):
            ctx.meta["landing_urls"].append(link)   # repository_page may resolve it
        return SourceReport("semantic_scholar", NOT_FOUND,
                            f"openAccessPdf is a landing page, not a PDF ({link})")
    if link:
        cands.append(Candidate("semantic_scholar", link, "openAccessPdf"))
    return _report("semantic_scholar", cands, "no open-access PDF listed")


_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$")
# arXiv identifiers: new style 2101.00001(v2), old style hep-th/9901001 or math.GT/0309136(v1).
_ARXIV_ID = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7})(?:v\d+)?$", re.IGNORECASE)


def arxiv(ctx: Context) -> SourceReport:
    match = _ARXIV_DOI.match(ctx.doi)
    arxiv_id = match.group(1) if match else ctx.meta.get("arxiv_id")
    if not arxiv_id:
        if ctx.failed("semantic_scholar"):
            return SourceReport("arxiv", SKIPPED_UPSTREAM,
                                "arXiv id comes from Semantic Scholar, which did not answer")
        return SourceReport("arxiv", NOT_FOUND, "no arXiv version known for this DOI", applicable=False)
    if not _ARXIV_ID.match(str(arxiv_id)):
        # From Semantic Scholar or the DOI: put into the URL path only when it is an id.
        return SourceReport("arxiv", NOT_FOUND, f"not an arXiv identifier: {str(arxiv_id)[:80]!r}")
    return _report("arxiv", [Candidate("arxiv", f"{af_http.BASE_URLS['arxiv']}/pdf/{arxiv_id}",
                                       "arXiv PDF")], "")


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
    """Europe PMC's REST search (its terms allow only its APIs for scripts; the
    website's PDF render is handed to the browser). Covers PubMed Central and the
    preprint records (source PPR). A PMC id is passed to the PMC Cloud route."""
    unsafe = _unquotable("europe_pmc", ctx.doi)
    if unsafe:
        return unsafe
    results = europe_pmc_search(ctx.http, f'DOI:"{ctx.doi}"')
    cands = []
    in_pmc = []
    for item in results:
        if _text(item.get("doi")).lower() != ctx.doi:
            continue
        ctx.set_title(item.get("title"))
        if item.get("pmid"):
            ctx.meta.setdefault("pmid", str(item["pmid"]))
        pmcid = _norm_pmcid(item.get("pmcid"))
        if pmcid:
            ctx.add_pmcid(pmcid)
            in_pmc.append(pmcid)
        for ft in ((item.get("fullTextUrlList") or {}).get("fullTextUrl")) or []:
            if (isinstance(ft, dict) and _text(ft.get("documentStyle")).lower() == "pdf"
                    and _text(ft.get("availabilityCode")).upper() in ("OA", "F")):
                link = _http_url(ft.get("url"))
                if link:
                    cands.append(Candidate("europe_pmc", link, "fullTextUrlList (open)"))
    empty = (f"full text is in PMC ({', '.join(in_pmc)}): the PMC route fetches it"
             if in_pmc else "no open full text in Europe PMC")
    return _report("europe_pmc", cands, empty)


_S3_KEY = re.compile(r"<Key>([^<]+)</Key>")


def pmc(ctx: Context) -> SourceReport:
    """PMC's open-access PDFs through the PMC Cloud Service (a public bucket), the
    route PMC names for automated retrieval. The PMC website is never fetched; when
    the bucket has no PDF, the article page is handed to the browser."""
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
    cands, browser, failures = [], [], []
    base = af_http.BASE_URLS["pmc_cloud"]
    for pmcid in list(dict.fromkeys(ids))[:3]:
        # One id whose listing fails keeps what the others gave (consult round 2).
        try:
            body, _, _, _ = ctx.http.request(f"{base}/?list-type=2&prefix={pmcid}.",
                                             accept="application/xml")
        except FetchError as exc:
            failures.append((pmcid, exc.state, exc.reason))
            continue
        text = body.decode("utf-8", errors="replace")
        if "<ListBucketResult" not in text:
            failures.append((pmcid, ERROR, "unexpected answer shape from the PMC Cloud listing"))
            continue
        versions = []
        for key in _S3_KEY.findall(text):
            match = re.fullmatch(rf"{pmcid}\.(\d+)/{pmcid}\.\1\.pdf", key.strip())
            if match:
                versions.append((int(match.group(1)), key.strip()))
        if versions:
            version, key = max(versions)
            cands.append(Candidate("pmc", f"{base}/{key}", f"PMC Cloud, version {version}"))
        else:
            browser.append(f"{af_http.BASE_URLS['ncbi_pmc']}/articles/{pmcid}/")
    rep = _report("pmc", cands, f"no PDF in the PMC Cloud open-access bucket for {', '.join(ids[:3])} "
                                "(the article may be outside the open-access subset)")
    if failures:
        note = "; ".join(f"{p}: {why}" for p, _, why in failures)
        if cands:
            rep.reason += f"; listing failed for {note}"
        else:
            # A listing that could not be read is not "no PDF".
            states = {st for _, st, _ in failures}
            rep.state = BLOCKED if states == {BLOCKED} else ERROR
            rep.reason = f"PMC Cloud listing failed for {note}" + (
                f"; no PDF for {', '.join(p for p in ids[:3] if p not in {f[0] for f in failures})}"
                if len(failures) < len(ids[:3]) else "")
    extra = len(dict.fromkeys(ids)) - 3
    if extra > 0:
        rep.reason += f"; {extra} more PMC id(s) not looked up (limit 3)"
    rep.browser_links = browser
    return rep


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
            cands.append(Candidate("core", link, name, landing=name == "fullTextLink"))
    return _report("core", cands, "no download link in CORE")


# Every OSF-hosted DOI, whatever the provider prefix (PsyArXiv 10.31234, SocArXiv
# 10.31235, MetaArXiv 10.31222, EdArXiv 10.35542, retired providers such as
# INA-Rxiv 10.31227, ...), with an optional version suffix (osf.io/abc12_v2).
_OSF_DOI = re.compile(r"^10\.(\d{4,9})/osf\.io/([a-z0-9]+(?:_v\d+)?)$")


def osf(ctx: Context) -> SourceReport:
    match = _OSF_DOI.match(ctx.doi)
    if not match:
        return SourceReport("osf", NOT_FOUND, "not an OSF-hosted DOI", applicable=False)
    slug = match.group(2)
    base = af_http.BASE_URLS["osf"]
    # osf.io/download/<id>/ serves the file for plain and versioned ids alike; the older
    # osf.io/<id>/download gives the HTML app page for a versioned id (live, 2026-12-10).
    cands = [Candidate("osf", f"{base}/download/{slug}/", "OSF download")]
    plain = re.sub(r"_v\d+$", "", slug)
    if plain != slug:
        cands.append(Candidate("osf", f"{base}/download/{plain}/", "OSF download (unversioned id, latest version)",
                               version="latest"))
    if match.group(1) == "31234":
        cands.append(Candidate("osf", f"{base}/preprints/psyarxiv/{slug}/download", "PsyArXiv"))
    return _report("osf", cands, "")


def doaj(ctx: Context) -> SourceReport:
    unsafe = _unquotable("doaj", ctx.doi)
    if unsafe:
        return unsafe
    query = _q(f'doi:"{ctx.doi}"')
    data = ctx.http.json(f"{af_http.BASE_URLS['doaj']}/search/articles/{query}")
    if not isinstance(data, dict) or "results" not in data:
        return SourceReport("doaj", ERROR, "unexpected answer shape")
    cands = []
    for item in data.get("results") or []:
        bib = item.get("bibjson") if isinstance(item, dict) else None
        if not isinstance(bib, dict):
            continue
        for link in bib.get("link") or []:
            if isinstance(link, dict) and _text(link.get("type")).lower() == "fulltext":
                url = _http_url(link.get("url"))
                if url:
                    cands.append(Candidate("doaj", url, "DOAJ full-text link", landing=True))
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
_PUBLISHER_PATTERNS = list(af_publishers.PDF_URL_PATTERNS)   # --try-publisher-urls only


def publisher(ctx: Context) -> SourceReport:
    """Off by default (--try-publisher-urls). The publisher's own landing page
    link plus guessed PDF addresses for a few large publishers. These mostly
    work only on a campus network with a subscription; a 401/403 is 'blocked'."""
    if not ctx.try_publisher_urls:
        return SourceReport("publisher", SKIPPED,
                            "publisher pages not tried (opt in with --try-publisher-urls; "
                            "usually works only on a campus network)", opt_in=True)
    cands: list[Candidate] = []
    browser: list[str] = []
    landing_note = ""
    robots = _robots(ctx.http)
    try:
        # Where the DOI leads, from the DOI REST API (the web resolver is not fetched).
        landing = resolve_landing(ctx, f"{af_http.BASE_URLS['doi']}/{_doi_path(ctx.doi)}")
        blocked = af_policy.link_out(landing)
        allowed, why = (False, f"{blocked[0]}: {blocked[1]}") if blocked else robots.check(landing)
        if not allowed:
            browser.append(landing)
            raise FetchError(ERROR if robots.unreachable(landing) else BLOCKED, why)
        # The publisher page is read only where its robots.txt allows it, every redirect
        # hop included; the PDF links it names are robots-checked before download.
        body, _, final, _ = ctx.http.request(landing, accept="text/html,application/xhtml+xml",
                                             hop_check=af_policy.robots_hop_check(robots))
        text = body.decode("utf-8", errors="replace")
        ctx.meta["publisher_host"] = urllib.parse.urlparse(final).hostname
        for pattern in _META_PDF:
            for href in pattern.findall(text):
                link = _joined_url(final, href)
                if link:
                    cands.append(Candidate("publisher", link, "citation_pdf_url on landing page", robots=True))
    except FetchError as exc:
        landing_note = f"landing page: {exc.reason}; "
    quoted = urllib.parse.quote(ctx.doi, safe="/")
    for pattern in _PUBLISHER_PATTERNS:
        cands.append(Candidate("publisher", pattern.format(doi=quoted), "guessed publisher PDF address",
                               robots=True))
    rep = _report("publisher", cands, "no publisher link")
    rep.reason = landing_note + rep.reason
    rep.browser_links = browser
    return rep


def _pdf_like_url(url: str) -> bool:
    low = url.lower()
    return ".pdf" in low or "/pdf" in low or "pdf=" in low


def _file_like_url(url: str) -> bool:
    """The address names a file: a PDF, a repository download (OJS, Dataverse ...
    "/download"), or a DSpace bitstream. Anything else from a "full text" field is
    taken to be a web page."""
    path = urllib.parse.urlparse(url).path.lower()
    return _pdf_like_url(url) or "/download" in path or "/bitstream/" in path


# ── Routes added in 1.1 ────────────────────────────────────────────────────
def _robots(http: HttpClient) -> af_policy.Robots:
    robots = getattr(http, "robots", None)
    if robots is None:
        robots = af_policy.Robots(http)
        http.robots = robots
    return robots


_DOI_HOSTS = {"doi.org", "dx.doi.org", "www.doi.org"}
_HANDLE_HOSTS = {"hdl.handle.net"}
RESOLVE_MAX_LINKS = 3   # resolver links looked up per route, each at most two hops
MAX_LANDING_PAGES = 3   # allow-listed landing pages read per route


def _whole_handle(parts: urllib.parse.SplitResult, path: str) -> str:
    # A raw "?" or "#" in a resolver link is part of the handle (review 2026-12-11, H6):
    # urlsplit alone would cut it off as a query or fragment.
    return urllib.parse.unquote(path + (f"?{parts.query}" if parts.query else "")
                                + (f"#{parts.fragment}" if parts.fragment else ""))


def _resolver_handle(url: str) -> tuple[str, str] | None:
    """(API base, handle) when the link is a DOI or Handle resolver link, else None."""
    # urlsplit, not urlparse: a SICI DOI ("...co;2-o") keeps its ";2-o".
    parsed = urllib.parse.urlsplit(url)
    for key in ("doi", "handle"):
        base = af_http.BASE_URLS[key]
        if url.startswith(base + "/"):
            return base, _whole_handle(parsed, parsed.path[len(urllib.parse.urlsplit(base).path) + 1:])
    host = af_policy._host(url)
    if host in _DOI_HOSTS or host in _HANDLE_HOSTS:
        key = "doi" if host in _DOI_HOSTS else "handle"
        return af_http.BASE_URLS[key], _whole_handle(parsed, parsed.path.lstrip("/"))
    return None


def resolve_landing(ctx: Context, url: str) -> str:
    """The address a DOI or Handle resolver link points to, read from the resolver's
    documented REST API (doi.org/api/handles/<handle>), so the target is never fetched
    just to learn where it is: its host still has to pass the policy. At most two hops
    (a DOI that points to a handle, as World Bank DOIs do). Any other link is returned
    as is. Raises FetchError when the resolver does not answer or knows no address."""
    cache = ctx.meta.setdefault("resolved_links", {})
    for _ in range(2):
        hit = _resolver_handle(url)
        if hit is None:
            return url
        if url in cache:
            url = cache[url]
            continue
        base, handle = hit
        if not handle:
            raise FetchError(NOT_FOUND, "resolver link without a handle")
        api = f"{base}/api/handles/"
        # A redirect must stay on the resolver's REST API: its answer says where the link
        # leads, and that target still has to pass the policy before anything is fetched.
        data = ctx.http.json(f"{api}{urllib.parse.quote(handle, safe='/')}?type=URL",
                             hop_check=lambda hop, api=api: None if hop.startswith(api) else (
                                 ERROR, f"the resolver API redirected to {urllib.parse.urlparse(hop).hostname}; "
                                        "not followed"))
        values = data.get("values") if isinstance(data, dict) and data.get("responseCode") == 1 else None
        if not isinstance(values, list):
            raise FetchError(ERROR, "unexpected answer shape from the DOI / Handle resolver")
        target = next((_http_url((v.get("data") or {}).get("value")) for v in values
                       if isinstance(v, dict) and v.get("type") == "URL"
                       and isinstance(v.get("data"), dict)), None)
        if not target:
            raise FetchError(NOT_FOUND, f"the resolver lists no address for {handle}")
        cache[url] = target
        url = target
    return url


def _landing_pdf(ctx: Context, source: str, url: str, note: str) -> SourceReport:
    """Read citation_pdf_url from a landing page, only on a repository whose terms
    and robots.txt allow it (af_policy.LANDING_ALLOW). Any other landing page is
    handed to the browser (link-out host) or not used (unlisted host). A DOI or
    Handle resolver link is first resolved to its target through the resolver's API."""
    url = resolve_landing(ctx, url)
    blocked = af_policy.link_out(url)
    if blocked:
        return SourceReport(source, SKIPPED, f"{blocked[0]}: {blocked[1]}; open it in your browser",
                            browser_links=[url])
    if not af_policy.landing_allowed(url):
        return SourceReport(source, NOT_FOUND,
                            f"landing page on {urllib.parse.urlparse(url).hostname}, a site not on "
                            "the list of repositories whose terms allow scripts")
    robots = _robots(ctx.http)
    allowed, why = robots.check(url)
    if not allowed and robots.unreachable(url):
        return SourceReport(source, ERROR, f"{why}; try again later, or open the page in your browser",
                            browser_links=[url])
    if not allowed:
        return SourceReport(source, SKIPPED, f"{why}; open the page in your browser", browser_links=[url])
    try:
        # Every redirect hop must pass the same tests as the first URL.
        body, ctype, final, _ = ctx.http.request(url, accept="text/html,application/xhtml+xml",
                                                 hop_check=af_policy.landing_hop_check(robots))
    except RedirectRefusedError as exc:
        state = ERROR if exc.state == ERROR else SKIPPED
        return SourceReport(source, state, f"{exc.reason}; open the page in your browser", browser_links=[url])
    if "html" not in (ctype or "").lower() and body[:5] == b"%PDF-":
        return _report(source, [Candidate(source, url, note, robots=True)], "")
    text = body.decode("utf-8", errors="replace")
    cands, browser, unreachable = [], [], False
    for pattern in _META_PDF:
        for href in pattern.findall(text):
            link = _joined_url(final, href)
            if not link:
                continue
            if af_policy.link_out(link):
                cands.append(Candidate(source, link, f"citation_pdf_url on {note}"))   # to the browser
                continue
            # The PDF path is checked against robots.txt as the landing page was.
            allowed, why = robots.check(link)
            if allowed:
                cands.append(Candidate(source, link, f"citation_pdf_url on {note}", robots=True))
            elif link not in browser:
                browser.append(link)
                unreachable = unreachable or robots.unreachable(link)
    rep = _report(source, cands, f"{note} lists no PDF")
    if browser:
        rep.browser_links = browser
        if not cands:
            rep.state = ERROR if unreachable else SKIPPED
            rep.reason = (f"the PDF on {note}: robots.txt " +
                          ("could not be fetched; try again later, or" if unreachable else "disallows it;")
                          + " open it in your browser")
    return rep


_BIORXIV_DOI = re.compile(r"^10\.1101/\d{4}\.\d{2}\.\d{2}\.\d+$|^10\.1101/\d{6}$")


def _version_number(raw: Any) -> int:
    text = str(raw if raw is not None else "").strip()
    return int(text) if text.isascii() and text.isdigit() else 0


def _biorxiv_details(ctx: Context, doi: str) -> tuple[str, int, str] | None:
    """(server, latest version, title) from the bioRxiv/medRxiv API, or None. A server
    that fails does not stop the other from being asked; the failure is raised only
    when neither knows the DOI (consult round 2, 2026-12-11)."""
    problem: FetchError | None = None
    for server in ("biorxiv", "medrxiv"):
        try:
            data = ctx.http.json(f"{af_http.BASE_URLS['biorxiv_api']}/details/{server}/{_doi_path(doi)}/na/json")
        except FetchError as exc:
            if exc.state != NOT_FOUND:
                problem = problem or exc
            continue
        if not isinstance(data, dict) or "collection" not in data:
            problem = problem or FetchError(ERROR, "unexpected answer shape from the bioRxiv API")
            continue
        rows = [r for r in data.get("collection") or [] if isinstance(r, dict)]
        if rows:
            # A version that is not a whole number ("2a") counts as 0; it never ends the route.
            best = max(rows, key=lambda r: _version_number(r.get("version")))
            name = str(best.get("server") or server).lower()
            return ("medrxiv" if "med" in name else "biorxiv"), _version_number(best.get("version")) or 1, \
                str(best.get("title") or "")
    if problem is not None:
        raise problem
    return None


def biorxiv(ctx: Context) -> SourceReport:
    """bioRxiv and medRxiv: the public API gives the title and latest version. The
    PDF itself is handed to the browser: openRxiv's machine-access policy could not
    be read (403), so the site is not fetched by this script."""
    if not _BIORXIV_DOI.match(ctx.doi):
        return SourceReport("biorxiv", NOT_FOUND, "not a bioRxiv / medRxiv DOI", applicable=False)
    found = _biorxiv_details(ctx, ctx.doi)
    if found is None:
        return SourceReport("biorxiv", NOT_FOUND, "the bioRxiv API does not know this DOI")
    server, version, title = found
    ctx.set_title(title)
    link = f"{af_http.BASE_URLS[server + '_site']}/content/{ctx.doi}v{version}"
    return SourceReport("biorxiv", SKIPPED, f"{server} version {version}: the site's terms for scripts "
                        "could not be read, so the PDF is for your browser", browser_links=[link])


def biorxiv_published(http: HttpClient, doi: str, problems: list[FetchError] | None = None) -> list[str]:
    """bioRxiv/medRxiv preprint DOIs whose journal version is this DOI. A server that
    fails keeps what the other found: its failure goes to ``problems`` when given, and
    is raised only when nothing was found (consult round 2, 2026-12-11)."""
    out: list[str] = []
    failed: list[FetchError] = []
    for server in ("biorxiv", "medrxiv"):
        try:
            data = http.json(f"{af_http.BASE_URLS['biorxiv_api']}/pubs/{server}/{_doi_path(doi)}/na/json")
        except FetchError as exc:
            if exc.state != NOT_FOUND:
                failed.append(exc)
            continue
        # Live 2026-12-10: the answer always carries "collection" (an empty list when
        # there is no mapping). Anything else is a malformed answer, not "no preprint".
        if not isinstance(data, dict) or not isinstance(data.get("collection"), list):
            failed.append(FetchError(ERROR, "unexpected answer shape from the bioRxiv published-version API"))
            continue
        for row in data["collection"]:
            if isinstance(row, dict) and _norm_doi(row.get("published_doi")) == doi:
                pre = _norm_doi(row.get("biorxiv_doi") or row.get("preprint_doi"))
                if pre and pre not in out:
                    out.append(pre)
    if failed and not out:
        raise failed[0]
    if problems is not None:
        problems.extend(failed)
    return out


def hal(ctx: Context) -> SourceReport:
    """HAL, the French national open archive, through its search API (robots.txt
    asks bulk users to use it)."""
    unsafe = _unquotable("hal", ctx.doi)
    if unsafe:
        return unsafe
    query = _q(f'doiId_s:"{ctx.doi}"')
    data = ctx.http.json(f"{af_http.BASE_URLS['hal']}/search/?q={query}"
                         "&fl=doiId_s,fileMain_s,files_s,title_s&wt=json&rows=5")
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        return SourceReport("hal", ERROR, "unexpected answer shape")
    cands = []
    for doc in data["response"].get("docs") or []:
        if not isinstance(doc, dict) or _norm_doi(doc.get("doiId_s")) != ctx.doi:
            continue
        ctx.set_title(doc.get("title_s"))
        main = _http_url(doc.get("fileMain_s"))
        if main:
            cands.append(Candidate("hal", main, "HAL main file"))
        for f in doc.get("files_s") or []:
            link = _http_url(f)
            if link and link.lower().endswith(".pdf"):
                cands.append(Candidate("hal", link, "HAL file"))
    return _report("hal", cands, "no file deposited in HAL for this DOI")


OPENAIRE_PER_HOUR = 60   # OpenAIRE Graph API terms: 60 requests per hour without a token


def openaire(ctx: Context) -> SourceReport:
    """OpenAIRE Graph: open copies in European repositories. Its terms allow 60
    requests an hour without a token; this run keeps count and stops asking at 60."""
    now = time.monotonic()
    calls = [s for s in getattr(ctx.http, "openaire_calls", []) if now - s < 3600]
    ctx.http.openaire_calls = calls   # one client per run, so the count is per run
    if len(calls) >= OPENAIRE_PER_HOUR:
        return SourceReport("openaire", SKIPPED, f"OpenAIRE allows {OPENAIRE_PER_HOUR} requests per hour "
                            "without a token; this run has used them")
    calls.append(now)
    data = ctx.http.json(f"{af_http.BASE_URLS['openaire']}/researchProducts?pid={_q(ctx.doi)}")
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return SourceReport("openaire", ERROR, "unexpected answer shape")
    cands = []
    for item in data["results"]:
        if not isinstance(item, dict):
            continue
        pids = {_norm_doi(p.get("value")) for p in item.get("pids") or []
                if isinstance(p, dict) and _text(p.get("scheme")).lower() == "doi"}
        if ctx.doi not in pids:
            continue
        for inst in item.get("instances") or []:
            if not isinstance(inst, dict):
                continue
            right = inst.get("accessRight")
            if not isinstance(right, dict) or _text(right.get("label")).upper() != "OPEN":
                continue
            for raw in inst.get("urls") or []:
                link = _http_url(raw)
                if link:
                    # instance URLs are mostly item pages and resolver links
                    cands.append(Candidate("openaire", link, "OpenAIRE open instance", landing=True))
    return _report("openaire", cands, "no open copy listed in OpenAIRE")


def datacite(ctx: Context) -> SourceReport:
    """DataCite: DOIs from repositories (Zenodo, Figshare, institutional archives,
    PsychArchives, ...). Asked only when Crossref does not know the DOI."""
    if ctx.meta.get("crossref_known"):
        return SourceReport("datacite", NOT_FOUND, "a Crossref DOI; DataCite not asked", applicable=False)
    data = ctx.http.json(f"{af_http.BASE_URLS['datacite']}/dois/{_q(ctx.doi)}")
    attrs = ((data or {}).get("data") or {}).get("attributes") if isinstance(data, dict) else None
    if not isinstance(attrs, dict):
        return SourceReport("datacite", ERROR, "unexpected answer shape")
    ctx.meta["datacite_known"] = True
    ctx.set_title([t.get("title") for t in attrs.get("titles") or [] if isinstance(t, dict)][:1])
    landing = _http_url(attrs.get("url"))
    if landing:
        ctx.meta["datacite_url"] = landing
    cands = []
    for raw in attrs.get("contentUrl") or []:
        link = _http_url(raw)
        if link:
            cands.append(Candidate("datacite", link, "DataCite contentUrl", landing=True))
    return _report("datacite", cands, "DataCite lists no file address for this DOI")


_FIGSHARE_DOI = re.compile(r"^10\.6084/m9\.figshare\.(\d+)(?:\.v\d+)?$")


def figshare(ctx: Context) -> SourceReport:
    """Figshare items through the Figshare API (its docs ask for at most one request a
    second; the figshare.com website itself is behind a bot check and not used)."""
    match = _FIGSHARE_DOI.match(ctx.doi)
    if not match:
        return SourceReport("figshare", NOT_FOUND, "not a Figshare DOI", applicable=False)
    data = ctx.http.json(f"{af_http.BASE_URLS['figshare']}/articles/{match.group(1)}")
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        return SourceReport("figshare", ERROR, "unexpected answer shape")
    ctx.set_title(data.get("title"))
    # /articles/<id> is the item's latest version; a DOI ending .vN names one version.
    latest = "latest" if ctx.doi != f"10.6084/m9.figshare.{match.group(1)}" else ""
    cands = []
    for f in data["files"]:
        if isinstance(f, dict) and str(f.get("name", "")).lower().endswith(".pdf"):
            link = _http_url(f.get("download_url"))
            if link:
                cands.append(Candidate("figshare", link, f"file {f.get('name')}"
                                       + (" (latest version of the item)" if latest else ""),
                                       version=latest))
    return _report("figshare", cands, "the Figshare item has no PDF file")


def psycharchives(ctx: Context) -> SourceReport:
    """PsychArchives (ZPID): the DataCite landing page's citation_pdf_url, with
    robots.txt checked and its Crawl-delay kept."""
    if not ctx.doi.startswith("10.23668/"):
        return SourceReport("psycharchives", NOT_FOUND, "not a PsychArchives DOI", applicable=False)
    landing = ctx.meta.get("datacite_url")
    if not landing:
        if ctx.failed("datacite"):
            return SourceReport("psycharchives", SKIPPED_UPSTREAM,
                                "the item page comes from DataCite, which did not answer")
        return SourceReport("psycharchives", NOT_FOUND, "DataCite gives no item page")
    return _landing_pdf(ctx, "psycharchives", landing, "PsychArchives item page")


def pubmed_linkout(ctx: Context) -> SourceReport:
    """PubMed LinkOut through NCBI E-utilities (NCBI's policy: at most 3 requests a
    second; tool name sent, no email). Free full-text PDF links are tried; free
    landing pages go to the browser unless their repository is on the allow-list."""
    pmid = ctx.meta.get("pmid")
    if not pmid:
        # Each of them may be the only one that knows the PMID, so "no PMID" is proven
        # only when all three answered (as in pmc; consult round 2, 2026-12-11).
        failed = [s for s in ("europe_pmc", "openalex", "semantic_scholar") if ctx.failed(s)]
        if failed:
            return SourceReport("pubmed_linkout", SKIPPED_UPSTREAM,
                                "the PMID comes from Europe PMC, OpenAlex and Semantic Scholar; "
                                f"{' and '.join(failed)} did not answer")
        return SourceReport("pubmed_linkout", NOT_FOUND, "no PMID known for this DOI", applicable=False)
    url = (f"{af_http.BASE_URLS['eutils']}/elink.fcgi?dbfrom=pubmed&cmd=llinks&id={_q(str(pmid))}"
           "&retmode=json&tool=article-finder")
    data = ctx.http.json(url)
    if not isinstance(data, dict) or not isinstance(data.get("linksets"), list):
        return SourceReport("pubmed_linkout", ERROR, "unexpected answer shape")
    cands, browser, malformed, landing = [], [], 0, 0

    def items(parent: Any, key: str) -> list:
        """parent[key] as a list; a wrong shape is counted, never read as "no links"."""
        nonlocal malformed
        if not isinstance(parent, dict):
            malformed += 1
            return []
        value = parent.get(key)
        if value is None:
            return []
        if not isinstance(value, list):
            malformed += 1
            return []
        return value

    for linkset in data["linksets"]:
        for idurl in items(linkset, "idurllist"):
            for obj in items(idurl, "objurls"):
                if not isinstance(obj, dict):
                    malformed += 1
                    continue
                attrs = " | ".join(str(a) for a in obj.get("attributes") or []).lower()
                link = _http_url((obj.get("url") or {}).get("value") if isinstance(obj.get("url"), dict)
                                 else obj.get("url"))
                if not link or "free" not in attrs or "subscription" in attrs or "fee" in attrs:
                    continue
                if "pdf" in attrs or _pdf_like_url(link):
                    cands.append(Candidate("pubmed_linkout", link, "PubMed LinkOut, free full-text PDF"))
                elif af_policy.landing_allowed(link) or _resolver_handle(link):
                    # a doi.org / hdl.handle.net link is resolved by repository_page
                    # through the resolver's REST API, then must pass the same rules
                    ctx.meta.setdefault("landing_urls", []).append(link)
                    landing += 1
                else:
                    browser.append(link)
    if malformed and not (cands or browser or landing):
        return SourceReport("pubmed_linkout", ERROR,
                            f"unexpected answer shape: {malformed} malformed entr(y/ies) in linksets")
    rep = _report("pubmed_linkout", cands, "no free full-text PDF among PubMed's links")
    if landing and not cands:
        rep.reason = f"{landing} free landing page(s) passed to repository_page"
    if malformed:
        rep.reason += f"; {malformed} malformed entr(y/ies) in linksets skipped"
    rep.browser_links = browser
    return rep


def eric(ctx: Context) -> SourceReport:
    """ERIC, the US education research database: its API by DOI, then the full text
    file ERIC holds with the author's permission (e_fulltextauth = 1)."""
    unsafe = _unquotable("eric", ctx.doi)
    if unsafe:
        return unsafe
    query = _q(f'url:"{ctx.doi}"')
    data = ctx.http.json(f"{af_http.BASE_URLS['eric']}/?search={query}"
                         "&fields=id,e_fulltextauth,title,url&format=json&rows=5")
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        return SourceReport("eric", ERROR, "unexpected answer shape")
    cands = []
    for doc in data["response"].get("docs") or []:
        # ERIC's "url" is the DOI link (https://doi.org/..., http://dx.doi.org/...): the
        # DOI must be exactly the one asked for, never a longer DOI that contains it.
        if not isinstance(doc, dict) or _norm_doi(doc.get("url")) != ctx.doi:
            continue
        ctx.set_title(doc.get("title"))
        eric_id = str(doc.get("id") or "")
        if re.fullmatch(r"E[DJ]\d+", eric_id) and str(doc.get("e_fulltextauth")) == "1":
            cands.append(Candidate("eric", f"{af_http.BASE_URLS['eric_files']}/fulltext/{eric_id}.pdf",
                                   f"ERIC full text {eric_id}"))
    return _report("eric", cands, "ERIC holds no full text for this DOI")


def osti(ctx: Context) -> SourceReport:
    """OSTI.GOV, US Department of Energy research: its API by DOI, then the record's
    full-text link."""
    data = ctx.http.json(f"{af_http.BASE_URLS['osti']}/records?doi={_q(ctx.doi)}")
    if not isinstance(data, list):
        return SourceReport("osti", ERROR, "unexpected answer shape")
    cands = []
    for rec in data:
        if not isinstance(rec, dict) or _norm_doi(rec.get("doi")) != ctx.doi:
            continue
        ctx.set_title(rec.get("title"))
        for link in rec.get("links") or []:
            if isinstance(link, dict) and (link.get("rel") or "").lower() == "fulltext":
                href = _http_url(link.get("href"))
                if href:
                    cands.append(Candidate("osti", href, "OSTI full text"))
    return _report("osti", cands, "OSTI has no full text for this DOI")


def repository_page(ctx: Context) -> SourceReport:
    """Landing pages that OpenAlex, Unpaywall or PubMed point to, followed only on
    repositories whose terms allow it; on sites whose terms do not, handed to the
    browser. Publisher landing pages are never read here."""
    urls, failures, asked, not_asked = [], [], 0, 0
    for raw in dict.fromkeys(ctx.meta.get("landing_urls") or []):
        # OpenAlex and Unpaywall often give only https://doi.org/<doi>; World Bank DOIs
        # point on to a hdl.handle.net link. The resolver's API says where they lead.
        if _resolver_handle(raw):
            if asked >= RESOLVE_MAX_LINKS:
                not_asked += 1
                continue
            asked += 1
            try:
                raw = resolve_landing(ctx, raw)
            except FetchError as exc:
                failures.append(exc)
                continue
        if raw not in urls:
            urls.append(raw)
    usable = [u for u in urls if af_policy.landing_allowed(u) or af_policy.link_out(u)]
    # Link-out pages are never fetched (they go to the browser), so only pages that
    # would be read use the cap (review 2026-12-11, H5).
    to_read = [u for u in usable if not af_policy.link_out(u)]
    skipped_pages = set(to_read[MAX_LANDING_PAGES:])
    # What was not looked at is said, never dropped silently (consult 2026-12-10, D1).
    dropped = []
    if not_asked:
        dropped.append(f"{not_asked} more resolver link(s) not looked up (limit {RESOLVE_MAX_LINKS})")
    if skipped_pages:
        dropped.append(f"{len(skipped_pages)} more landing page(s) not read "
                       f"(limit {MAX_LANDING_PAGES})")
    unlisted = len(urls) - len(usable)
    if unlisted:
        dropped.append(f"{unlisted} landing page(s) on sites not on the allow-list not read")
    # A resolver that did not answer leaves the search open, whatever else was found.
    bad = next((f for f in failures if f.state != NOT_FOUND), None)
    resolver_note = f"the DOI / Handle resolver: {bad.reason}" if bad else ""
    if not usable:
        if bad:
            return SourceReport("repository_page", bad.state, "; ".join([resolver_note] + dropped))
        return SourceReport("repository_page", NOT_FOUND,
                            "; ".join(["no repository landing page on the allow-list"] + dropped),
                            applicable=asked > 0)
    cands, browser, reasons, states = [], [], [], []
    for url in (u for u in usable if u not in skipped_pages):
        try:
            sub = _landing_pdf(ctx, "repository_page", url, "repository page")
        except FetchError as exc:
            # One page that fails keeps what the other pages gave (review 2026-12-11).
            sub = SourceReport("repository_page", exc.state, exc.reason)
        cands.extend(sub.candidates)
        browser.extend(sub.browser_links)
        reasons.append(sub.reason)
        states.append(sub.state)
    rep = _report("repository_page", cands, "; ".join(reasons))
    if not cands and (ERROR in states or (bad and bad.state == ERROR)):
        rep.state = ERROR   # a page or resolver that could not be checked is not an answer
    elif not cands and bad:
        rep.state = bad.state
    elif not cands and BLOCKED in states:
        rep.state = BLOCKED   # a page that refused this script is not "no PDF"
    elif not cands and browser:
        rep.state = SKIPPED
    extra = [n for n in [resolver_note] + dropped if n]
    if extra:
        rep.reason = "; ".join([rep.reason] + extra)
    rep.browser_links = browser
    return rep


def _jalc_path(doi: str) -> str:
    # The JaLC API wants the DOI URL-encoded twice ("/" as %252F).
    return urllib.parse.quote(urllib.parse.quote(doi, safe=""), safe="")


def jalc(ctx: Context) -> SourceReport:
    """Japan Link Center: metadata for Japanese DOIs that neither Crossref nor
    DataCite knows (J-STAGE, Jxiv, university repositories). One request per DOI;
    its terms forbid mass downloading. The landing page is followed only on an
    allow-listed repository (Jxiv); J-STAGE forbids scripts and goes to the browser."""
    if ctx.meta.get("crossref_known") or ctx.meta.get("datacite_known"):
        return SourceReport("jalc", NOT_FOUND, "a Crossref or DataCite DOI; JaLC not asked",
                            applicable=False)
    data = ctx.http.json(f"{af_http.BASE_URLS['jalc']}/dois/{_jalc_path(ctx.doi)}")
    info = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        return SourceReport("jalc", ERROR, "unexpected answer shape")
    titles = [t.get("title") for t in info.get("title_list") or [] if isinstance(t, dict)]
    ctx.set_title(titles[:1])
    landing = _http_url(info.get("url"))
    if not landing:
        return SourceReport("jalc", NOT_FOUND, "JaLC gives no landing page")
    return _landing_pdf(ctx, "jalc", landing, "JaLC landing page")


# DOI prefixes whose only copy is on a site that does not allow scripts.
LINK_OUT_PREFIXES = {
    "10.2139": "SSRN",
    "10.3406": "Persée",
    "10.4000": "OpenEdition",
    "10.36227": "TechRxiv",
    "10.5089": "IMF eLibrary",
}


def link_out(ctx: Context) -> SourceReport:
    """Articles whose home site does not allow scripts (see af_policy): the DOI link
    is handed to the browser; nothing is fetched."""
    site = LINK_OUT_PREFIXES.get(ctx.doi.split("/", 1)[0])
    if not site:
        return SourceReport("link_out", NOT_FOUND, "this DOI prefix is not on the browser-only list", applicable=False)
    return SourceReport("link_out", SKIPPED, f"{site} does not allow scripts; open the DOI link in your "
                        "browser", browser_links=[f"{af_http.BASE_URLS['doi']}/{_doi_path(ctx.doi)}"])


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
    ("datacite", datacite),
    ("figshare", figshare),
    ("psycharchives", psycharchives),
    ("hal", hal),
    ("eric", eric),
    ("osti", osti),
    ("pubmed_linkout", pubmed_linkout),
    # OpenAIRE's instance links are mostly item pages and resolver links: it runs before
    # repository_page, which reads them under the landing-page rules.
    ("openaire", openaire),
    ("repository_page", repository_page),
    ("jalc", jalc),
    ("biorxiv", biorxiv),
    ("link_out", link_out),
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
    apply_host_policy(rep, ctx)
    rep.elapsed_ms = int((time.monotonic() - start) * 1000)
    ctx.reports[name] = rep
    return rep


def apply_host_policy(rep: SourceReport, ctx: Context) -> None:
    """Take every link on a site whose terms do not allow scripts out of the list to
    fetch, whichever service supplied it, and hand it to the browser instead. A PMC
    id in a PMC or Europe PMC web link is kept for the PMC Cloud route."""
    keep, names, to_landing, to_browser = [], [], 0, 0
    for cand in rep.candidates:
        pmcid = af_policy.pmcid_from_url(cand.url)
        if pmcid:
            ctx.add_pmcid(pmcid)
        blocked = af_policy.link_out(cand.url)
        if blocked:
            names.append(blocked[0])
            if cand.url not in rep.browser_links:
                rep.browser_links.append(cand.url)
        elif _resolver_handle(cand.url) or (cand.landing and not _file_like_url(cand.url)):
            # A DOI / Handle resolver link, or a "full text" link that names no file, is a
            # web page: it is never fetched as a PDF (a fetch would follow its redirects
            # to any host). repository_page reads it under the landing-page rules (the
            # resolver's REST API, the allow-list, robots.txt, every hop); when that route
            # has already run, or the page is not on the allow-list, it goes to the browser.
            if "repository_page" not in ctx.reports and (
                    _resolver_handle(cand.url) or af_policy.landing_allowed(cand.url)):
                if cand.url not in ctx.meta.setdefault("landing_urls", []):
                    ctx.meta["landing_urls"].append(cand.url)
                to_landing += 1
            else:
                if cand.url not in rep.browser_links:
                    rep.browser_links.append(cand.url)
                to_browser += 1
        else:
            keep.append(cand)
    if len(keep) == len(rep.candidates):
        return
    rep.candidates = keep
    notes = []
    sites = ", ".join(dict.fromkeys(names))
    if names:
        notes.append(f"link(s) on {sites} left for your browser")
    if to_landing:
        notes.append(f"{to_landing} link(s) to a web page, not a file, passed to repository_page")
    if to_browser:
        notes.append(f"{to_browser} link(s) to a web page, not a file, on a site not on the list of "
                     "repositories whose pages are read: left for your browser")
    if not keep and rep.state == OK and not (to_landing or to_browser):
        rep.state = SKIPPED
        rep.reason = f"only link(s) on {sites}, whose terms do not allow scripts; open in your browser"
    elif not keep and rep.state == OK:
        rep.state = NOT_FOUND
        rep.reason = "; ".join(notes)
    else:
        rep.reason = "; ".join([rep.reason] + notes).lstrip("; ")
