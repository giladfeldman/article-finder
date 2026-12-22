"""The download cascade: repository cache, the user's Zotero library, then the
open-access sources in order, stopping at the first verified PDF.

Result statuses and exit codes:

* ``found``             0  a PDF whose identity was confirmed (DOI or title on page 1-2)
* ``found_unverified``  0  a PDF was stored but its identity could not be checked;
                           the ``identity`` field says why
* ``not_found``         1  every source that was asked answered "no copy"
* ``incomplete``        3  nothing found and at least one source was blocked, failed,
                           or was skipped for a reason other than an opt-in setting
* ``dry_run``           0  at least one link listed, nothing downloaded; with no link
                           listed the result is ``not_found`` (1) or ``incomplete`` (3)
* ``error``             2  bad input or configuration, or a corrupt repository

``version`` says which version a found file is, from what the file itself prints:
``requested`` (the file prints the DOI asked for); ``unknown`` (it does not: a title
match, an unconfirmed or unreadable file; it may be the preprint, the accepted
manuscript or the journal version); ``preprint`` (the journal version was not found,
but a preprint of it was and the file prints the preprint's DOI, given in
``version_doi``; the file is stored under that DOI); ``latest`` (a versioned DOI, OSF
``_vN`` or Figshare ``.vN``, answered with the item's latest version, which may be
another version, and the file does not print the requested DOI); ``published`` or
``preprint`` with ``version_doi`` also when OpenAlex merged the requested DOI with that
other version and the file prints the other version's DOI on page 1.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

import af_config
import af_identity
import af_policy
import af_repo
import af_sources
import af_zotero
from af_config import EXIT_ERROR, EXIT_FOUND, EXIT_INCOMPLETE, EXIT_NOT_FOUND, ConfigError
from af_http import BLOCKED, ERROR, NOT_FOUND, OK, SKIPPED, SKIPPED_UPSTREAM, FetchError, HttpClient
from af_sources import SourceReport

_PMID = re.compile(r"^\s*pmid\s*:?\s*(\d{1,9})\s*$", re.IGNORECASE)
INCOMPLETE_STATES = (BLOCKED, ERROR, SKIPPED_UPSTREAM)
MAX_PREPRINTS = 3          # preprint DOIs tried by the preprint hop
REQUESTED = "requested"    # version labels (see the module docstring)
UNKNOWN = "unknown"
NOT_IN_PREPRINT_HOP = ("publisher",)


@dataclass
class Options:
    dry_run: bool = False
    output_dir: Path | None = None
    try_publisher_urls: bool = False
    use_zotero: bool = True
    log_events: bool = True


@dataclass
class Attempt:
    source: str
    url: str
    outcome: str
    reason: str
    size_bytes: int = 0
    final_host: str = ""


@dataclass
class Result:
    input: str
    doi: str | None = None
    status: str = "error"
    exit_code: int = EXIT_ERROR
    path: str | None = None
    source: str | None = None
    version: str | None = None
    version_doi: str | None = None
    identity: dict | None = None
    repository: dict = field(default_factory=dict)
    title: str | None = None
    publisher: str | None = None
    sources: list[dict] = field(default_factory=list)
    attempts: list[dict] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)
    quarantined: list[dict] = field(default_factory=list)
    try_in_browser: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def found(self) -> bool:
        return self.status in ("found", "found_unverified")

    def to_dict(self) -> dict:
        out = asdict(self)
        out["found"] = self.found
        if not self.candidates:
            out.pop("candidates")
        if self.error is None:
            out.pop("error")
        if not self.try_in_browser:
            out.pop("try_in_browser")
        for key in ("version", "version_doi"):
            if out[key] is None:
                out.pop(key)
        return out


class Finder:
    def __init__(self, settings: dict[str, str], repo_root: af_config.RepoRoot,
                 http: HttpClient | None = None, *, interactive: bool | None = None):
        self.settings = settings
        self.root = repo_root
        self.interactive = interactive
        self._http = http
        self.repo: af_repo.Repository | None = None
        self._pmid: str | None = None

    # ── shared setup ───────────────────────────────────────────────────────
    def http(self) -> HttpClient:
        if self._http is None:
            email = af_config.require_email(self.settings, interactive=self.interactive)
            self._http = HttpClient(email)
        return self._http

    def open_repository(self) -> af_repo.Repository:
        if self.repo is None:
            af_config.ensure_repo_root(self.root)
            self.repo = af_repo.Repository.open(self.root.path)
        return self.repo

    def secrets(self) -> list[str]:
        return [self.settings.get(k, "") for k in ("ACADEMIC_EMAIL", "CORE_API_KEY", "S2_API_KEY",
                                                   "OPENALEX_API_KEY")]

    # ── one identifier ─────────────────────────────────────────────────────
    def find(self, identifier: str, opts: Options) -> Result:
        res = Result(input=identifier)
        res.repository = self.root.describe()
        started = time.monotonic()
        try:
            self._find(identifier, opts, res)
        except ConfigError as exc:
            res.status, res.exit_code, res.error = "error", EXIT_ERROR, str(exc)
        except FetchError as exc:
            res.status, res.exit_code, res.error = "incomplete", EXIT_INCOMPLETE, exc.reason
        if self.repo is not None:
            self.repo.reload()
            res.repository.update(self.repo.describe())
        if opts.log_events:
            self._log(res, opts, time.monotonic() - started)
        return res

    def _find(self, identifier: str, opts: Options, res: Result) -> None:
        repo = self.open_repository()
        res.repository.update(repo.describe())
        if self.root.created:
            res.notes.append(f"created a new, empty repository at {self.root.path}")
        if repo.state == af_repo.STATE_CORRUPT:
            raise ConfigError(f"the repository index cannot be read ({repo.detail}); "
                              f"fix or move {repo.index_path} first. Nothing was changed.")

        doi = self._resolve_identifier(identifier, res)
        if doi is None:
            return
        res.doi = doi

        # 1. repository cache
        status, info = repo.lookup(doi)
        if status == "hit":
            res.sources.append({"source": "repository", "state": OK, "reason": "cached",
                                "links": 0, "elapsed_ms": 0})
            res.status, res.exit_code = "found", EXIT_FOUND
            res.path, res.source, res.title = info["path"], "repository", info.get("title") or None
            res.version = info.get("version") or UNKNOWN
            res.version_doi = info.get("version_doi") or None
            verdict = info.get("identity", "unrecorded")
            res.identity = {"verdict": verdict, "method": "recorded when stored",
                            "detail": "from the repository index", "printed_dois": []}
            if verdict != af_identity.OK:
                res.status = "found_unverified"
            return
        if status in af_repo.Repository.BROKEN:
            raise ConfigError(f"the repository is damaged: {info['reason']}. Fix or remove that "
                              f"entry in {repo.index_path} first. Nothing was changed.")
        res.sources.append({"source": "repository", "state": NOT_FOUND,
                            "reason": info.get("reason", "not in the repository"),
                            "links": 0, "elapsed_ms": 0})

        ctx = af_sources.Context(doi=doi, http=self.http(), settings=self.settings,
                                 try_publisher_urls=opts.try_publisher_urls)
        if self._pmid:
            ctx.meta["pmid"] = self._pmid

        # 2. the user's own Zotero library: every attachment is checked; a wrong or
        #    cut-off copy is never returned, and an unreadable one does not stop the search
        if opts.use_zotero:
            zrep, copy = self._zotero(doi)
            ctx.reports["zotero"] = zrep
            res.sources.append(zrep.to_dict())
            if copy is not None and copy.path is not None:
                ident = copy.identity
                if opts.dry_run:
                    res.candidates.append({"source": "zotero", "url": str(copy.path),
                                           "note": f"PDF in your Zotero library "
                                                   f"(identity {ident.verdict})"})
                else:
                    res.status = "found" if ident.verdict == af_identity.OK else "found_unverified"
                    res.exit_code = EXIT_FOUND
                    res.path, res.source, res.identity = str(copy.path), "zotero", ident.to_dict()
                    # Only a file that prints the DOI shows it is the requested version.
                    res.version = REQUESTED if (ident.verdict == af_identity.OK
                                                and ident.method == "doi") else UNKNOWN
                    res.notes.append("returned the copy in your Zotero library (not copied)")
                    if copy.rejected:
                        res.notes.append("other Zotero attachments not used: " + "; ".join(copy.rejected))
                    return

        # 3. open-access sources, in order, stopping at the first good PDF
        tried: set[str] = set()
        found = False
        for name, fn in af_sources.COLLECTORS:
            if found:
                res.sources.append({"source": name, "state": SKIPPED,
                                    "reason": "not needed: already found", "links": 0,
                                    "elapsed_ms": 0})
                continue
            rep = af_sources.run_collector(name, fn, ctx)
            if opts.dry_run:
                res.candidates.extend({"source": c.source, "url": c.url, "note": c.note}
                                      for c in rep.candidates)
            else:
                found = self._download(rep, ctx, opts, res, tried)
            res.sources.append(rep.to_dict())
        res.title = res.title or ctx.meta.get("title")
        res.publisher = ctx.meta.get("publisher")

        reports = [ctx.reports[n] for n, _ in af_sources.COLLECTORS if n in ctx.reports] + (
            [ctx.reports["zotero"]] if "zotero" in ctx.reports else [])
        # 4. a preprint of the article, only when the requested version was not found
        if not found:
            found, hop_reports = self._preprint_hop(ctx, repo, opts, res, tried)
            reports.extend(hop_reports)
        if found:
            return
        if opts.dry_run:
            if res.candidates:
                res.status, res.exit_code = "dry_run", EXIT_FOUND
                return
            # Nothing listed is not a success: fall through to not_found / incomplete.
            res.notes.append("dry run: no link was listed")
        incomplete = [r for r in reports if r.state in INCOMPLETE_STATES
                      or (r.state == SKIPPED and not r.opt_in and not r.link_out)]
        if incomplete:
            res.status, res.exit_code = "incomplete", EXIT_INCOMPLETE
            res.notes.append("not found, but the search was incomplete: "
                             + ", ".join(f"{r.source} {r.state}" for r in incomplete))
        else:
            res.status, res.exit_code = "not_found", EXIT_NOT_FOUND
        if res.quarantined:
            res.notes.append(f"{len(res.quarantined)} PDF(s) were not the article "
                             "requested and were held in quarantine, not stored: "
                             + "; ".join(q["reason"] for q in res.quarantined))
        # Links that refused this script (bot checks, 403s) often open fine in
        # the user's own browser; hand them over instead of hiding them.
        # Links on sites whose terms do not allow scripts were never fetched: they are
        # handed over the same way.
        res.try_in_browser = list(dict.fromkeys(
            [a["url"] for a in res.attempts if a["outcome"] == BLOCKED]
            + [u for r in reports for u in r.browser_links]))
        if res.try_in_browser:
            res.notes.append(f"{len(res.try_in_browser)} link(s) refused this script or are on sites "
                             "that do not allow scripts, but may open in your own browser: see "
                             "try_in_browser; save the PDF and add it with ingest_pdf.py")

    def _preprint_hop(self, ctx: af_sources.Context, repo: af_repo.Repository, opts: Options,
                      res: Result, tried: set[str]) -> tuple[bool, list[SourceReport]]:
        """Look for a preprint of the requested article: Crossref's has-preprint relation
        and bioRxiv/medRxiv's published-version mapping. Each preprint DOI (at most
        three) is looked up in the repository, then through the same sources (no
        publisher pages, no further hops). A file found this way is labelled a preprint."""
        start = time.monotonic()
        pres = list(ctx.meta.get("preprint_dois") or [])
        problem = None
        partial: list[FetchError] = []
        try:
            pres += [d for d in af_sources.biorxiv_published(ctx.http, ctx.doi, partial) if d not in pres]
        except FetchError as exc:
            problem = exc
        if problem is None and partial:
            problem = partial[0]   # one server failed, the other answered: said in the reason
        pres = [d for d in pres if d != ctx.doi]
        over = pres[MAX_PREPRINTS:]
        pres = pres[:MAX_PREPRINTS]
        if problem is not None and not pres:
            hop = SourceReport("preprint_hop", problem.state, f"bioRxiv mapping: {problem.reason}")
        elif not pres:
            hop = SourceReport("preprint_hop", NOT_FOUND, "no preprint of this article is known",
                               applicable=False)
        else:
            hop = SourceReport("preprint_hop", OK, f"preprint(s) known: {', '.join(pres)}")
            if problem is not None:
                hop.reason += f"; bioRxiv mapping: {problem.reason}"
            if over:
                hop.reason += f"; {len(over)} more not tried (limit {MAX_PREPRINTS}): {', '.join(over)}"
        hop.elapsed_ms = int((time.monotonic() - start) * 1000)
        slot = len(res.sources)
        res.sources.append(hop.to_dict())
        reports = [hop]
        found = False
        for pre in pres:
            status, info = repo.lookup(pre)
            if status == "hit" and not opts.dry_run:
                res.status = "found" if info.get("identity") == af_identity.OK else "found_unverified"
                res.exit_code = EXIT_FOUND
                res.path, res.source = info["path"], "repository"
                res.identity = {"verdict": info.get("identity", "unrecorded"),
                                "method": "recorded when stored", "detail": "from the repository index",
                                "printed_dois": []}
                res.version, res.version_doi = info.get("version") or UNKNOWN, info.get("version_doi")
                found = True
            else:
                sub = af_sources.Context(doi=pre, http=ctx.http, settings=self.settings)
                sub.meta["version_of"] = ctx.doi
                sub.meta["fallback_title"] = ctx.meta.get("title")
                for name, fn in af_sources.COLLECTORS:
                    if found:
                        break
                    if name in NOT_IN_PREPRINT_HOP:
                        continue
                    srep = af_sources.run_collector(name, fn, sub)
                    srep.source = f"preprint:{name}"
                    for cand in srep.candidates:
                        cand.source = f"preprint:{cand.source}"
                    if opts.dry_run:
                        res.candidates.extend({"source": c.source, "url": c.url,
                                               "note": f"preprint {pre}: {c.note}"}
                                              for c in srep.candidates)
                    else:
                        found = self._download(srep, sub, opts, res, tried)
                    res.sources.append(srep.to_dict())
                    reports.append(srep)
            if found:
                self._label_hop(res, pre)
                break
        res.sources[slot] = hop.to_dict()
        return found, reports

    @staticmethod
    def _label_hop(res: Result, pre: str) -> None:
        """Label a file found by the preprint hop from what the file prints (the label
        _download or the index gave relative to the preprint DOI), never by the route
        alone: a file found through a preprint can print the journal DOI."""
        stored = f"It was found through the preprint {pre} and is stored under that DOI."
        if res.version == REQUESTED:   # the file prints the preprint's DOI
            res.version, res.version_doi = "preprint", pre
            res.notes.append(f"PREPRINT, not the journal version: the requested version was not "
                             f"found; this file is the preprint {pre}. Text, numbers and "
                             "conclusions may differ from the published article.")
        elif res.version == UNKNOWN:
            res.version_doi = None
            res.notes.append(f"VERSION UNKNOWN, FOUND THROUGH A PREPRINT: the requested version was "
                             f"not found. {stored} The file does not print {pre}, so it may be the "
                             "preprint or another version; text and numbers may differ from the "
                             "published article.")
        else:
            res.notes.append(f"{stored} The file is labelled from what it prints: "
                             f"{res.version}" + (f" ({res.version_doi})" if res.version_doi else "") + ".")

    def _resolve_identifier(self, identifier: str, res: Result) -> str | None:
        self._pmid = None
        doi = af_repo.normalize_doi(identifier)
        if doi:
            return doi
        pmid = _PMID.match(identifier or "")
        if not pmid:
            res.status, res.exit_code = "error", EXIT_ERROR
            res.error = ("not a DOI or PMID. For a title or author, find the DOI first "
                         "(search_title.py) and confirm it is the right article.")
            return None
        results = af_sources.europe_pmc_search(self.http(),
                                               f"EXT_ID:{pmid.group(1)} AND SRC:MED")
        for item in results:
            doi = af_repo.normalize_doi(item.get("doi"))
            if doi and str(item.get("pmid")) == pmid.group(1):
                res.notes.append(f"PMID {pmid.group(1)} is DOI {doi} (Europe PMC)")
                self._pmid = pmid.group(1)
                return doi
        res.status, res.exit_code = "not_found", EXIT_NOT_FOUND
        res.error = f"Europe PMC lists no DOI for PMID {pmid.group(1)}"
        return None

    def _zotero(self, doi: str) -> tuple[SourceReport, af_zotero.ZoteroCopy | None]:
        start = time.monotonic()
        data_dir, how = af_zotero.find_data_dir(self.settings)
        if data_dir is None:
            # An explicitly configured folder that is wrong is a real problem,
            # not an opt-in that the user simply has not set up.
            explicit = bool(self.settings.get("ZOTERO_DATA_DIR"))
            return SourceReport("zotero", SKIPPED, how, opt_in=not explicit), None
        try:
            paths = af_zotero.lookup_all(data_dir, doi)
            title = af_zotero.lookup_title(data_dir, doi) if paths else None
        except Exception as exc:  # noqa: BLE001 - sqlite errors, unreadable files: reported as error
            return SourceReport("zotero", ERROR,
                                f"could not read the Zotero database: {type(exc).__name__}: {exc}"), None
        if not paths:
            ms = int((time.monotonic() - start) * 1000)
            return SourceReport("zotero", NOT_FOUND, f"no PDF for this DOI ({how})", elapsed_ms=ms), None
        copy = af_zotero.choose_copy(paths, doi, title)
        ms = int((time.monotonic() - start) * 1000)
        if copy.path is not None:
            return SourceReport("zotero", OK, f"PDF in Zotero ({how}); identity "
                                f"{copy.identity.verdict}", elapsed_ms=ms), copy
        # No usable copy: cut-off or unreadable files leave the answer open (error);
        # only different articles prove that Zotero holds no copy of this one.
        state = ERROR if copy.failed else NOT_FOUND
        return SourceReport("zotero", state, "no usable Zotero copy: " + "; ".join(copy.rejected),
                            elapsed_ms=ms), copy

    def _download(self, rep: SourceReport, ctx: af_sources.Context, opts: Options,
                  res: Result, tried: set[str]) -> bool:
        if rep.state != OK:
            return False
        outcomes = []
        for cand in rep.candidates:
            if cand.url in tried:
                continue
            tried.add(cand.url)
            att = Attempt(cand.source, cand.url, ERROR, "")
            # A PDF link read from a landing page had its robots.txt checked; so does
            # every redirect hop of its download.
            hop = None
            if cand.robots:
                robots = af_sources._robots(ctx.http)
                allowed, why = robots.check(cand.url)
                if not allowed:
                    att.outcome = ERROR if robots.unreachable(cand.url) else BLOCKED
                    att.reason = f"{why}; not fetched"
                    res.attempts.append(asdict(att))
                    outcomes.append(att)
                    continue
                hop = af_policy.robots_hop_check(robots)
            try:
                data, ctype, final = ctx.http.pdf(cand.url, hop_check=hop)
            except FetchError as exc:
                att.outcome, att.reason = exc.state, exc.reason
                res.attempts.append(asdict(att))
                outcomes.append(att)
                continue
            att.size_bytes, att.final_host = len(data), urllib.parse.urlparse(final).hostname or ""
            ok, why = af_identity.check_format(data, ctype)
            if not ok:
                att.outcome, att.reason = BLOCKED, f"did not serve a PDF: {why}"
                res.attempts.append(asdict(att))
                outcomes.append(att)
                continue
            ident = af_identity.check_identity(data, ctx.doi,
                                               ctx.meta.get("title") or ctx.meta.get("fallback_title"),
                                               urls=(cand.url, final))
            if ident.verdict in (af_identity.WRONG, af_identity.COMPANION, af_identity.TRUNCATED):
                att.outcome = ident.verdict
                att.reason = ident.detail
                held = self._holding_repo(opts).quarantine(ctx.doi, data, {
                    "verdict": ident.verdict, "reason": ident.detail,
                    "printed_dois": ident.printed_dois, "source": cand.source,
                    "source_url": cand.url, "final_url": final})
                res.quarantined.append(held)
                res.attempts.append(asdict(att))
                outcomes.append(att)
                continue
            att.outcome, att.reason = OK, f"{why}; identity {ident.verdict}: {ident.detail}"
            res.attempts.append(asdict(att))
            version, version_doi = self._version(ctx, cand, ident)
            path = self._store(ctx, data, cand, final, ident, opts, version, version_doi)
            res.status = "found" if ident.verdict == af_identity.OK else "found_unverified"
            res.exit_code = EXIT_FOUND
            res.path, res.source, res.identity = str(path), cand.source, ident.to_dict()
            res.version, res.version_doi = version, version_doi
            if version == "latest":
                res.notes.append(f"LATEST VERSION: {ctx.doi} names one version; this file is the "
                                 "item's latest version and does not print the requested DOI, so it "
                                 "may be a different version")
            elif version == UNKNOWN:
                res.notes.append(f"VERSION UNKNOWN: the file does not print {ctx.doi}, so it does not "
                                 "show which version it is (preprint, accepted manuscript or journal "
                                 "version)")
            elif version_doi and version_doi == ctx.meta.get("version_of"):
                # preprint hop: the file prints the requested DOI itself (consult round 3, 2026-12-11)
                res.notes.append(f"{version.upper()} VERSION: this file prints {version_doi}, the DOI "
                                 f"requested; it was found through the preprint {ctx.doi}")
            elif version != REQUESTED:
                res.notes.append(f"{version.upper()} VERSION: OpenAlex merges {ctx.doi} with "
                                 f"{version_doi}, and this file prints {version_doi}: it is that "
                                 f"{version} version, not the one requested")
            rep.reason = f"downloaded ({ident.verdict})"
            ctx.meta["pdf_host"] = att.final_host
            return True
        if not outcomes:
            # Every link was already tried for an earlier source; that source carries the
            # outcome. This one adds nothing and must not read as "ok".
            rep.state = NOT_FOUND
            rep.reason = f"all {len(rep.candidates)} link(s) already tried via an earlier source"
        else:
            states = {a.outcome for a in outcomes}
            if BLOCKED in states:
                rep.state = BLOCKED
            elif states & {ERROR, af_identity.TRUNCATED}:
                rep.state = ERROR
            else:
                rep.state = NOT_FOUND
            rep.reason = "; ".join(sorted({f"{a.outcome}: {a.reason}" for a in outcomes}))[:500]
        return False

    @staticmethod
    def _version(ctx: af_sources.Context, cand, ident) -> tuple[str, str | None]:
        """Which version the stored file is, from what the file itself prints."""
        if ident.verdict == af_identity.OK and ident.method == "doi":
            return REQUESTED, None   # the requested DOI is printed
        merged = ctx.meta.get("merged_dois") or {}
        # The merged DOI labels the file only when it is the one DOI page 1 prints (the
        # requested DOI aside): a comment or reply that shares the title prints its own
        # DOI next to the article's (consult round 2, 2026-12-11). The identity verdict is
        # never OK here (page 1 does not print the requested DOI), so it cannot be the test.
        printed = [d for d in dict.fromkeys(ident.printed_dois) if d != ctx.doi]
        if len(printed) == 1 and printed[0] in merged:
            return merged[printed[0]], printed[0]
        if cand.version:
            return cand.version, None
        # A title match, an unconfirmed or an unreadable file does not show its version.
        return UNKNOWN, None

    def _holding_repo(self, opts: Options) -> af_repo.Repository:
        if opts.output_dir is not None:
            return af_repo.Repository(root=opts.output_dir, state=af_repo.STATE_EMPTY)
        return self.open_repository()

    def _store(self, ctx, data: bytes, cand, final: str, ident, opts: Options,
               version: str = REQUESTED, version_doi: str | None = None) -> Path:
        if opts.output_dir is not None:
            dest = opts.output_dir / f"{af_repo.doi_to_stem(ctx.doi)}.pdf"
            self._holding_repo(opts).write_atomic(dest, data)
            return dest
        return self.open_repository().add(ctx.doi, data, {
            "source": cand.source, "source_url": cand.url, "final_url": final,
            "title": ctx.meta.get("title") or ctx.meta.get("fallback_title") or "",
            "identity": ident.verdict, "identity_detail": ident.detail,
            **({"version_of": ctx.meta["version_of"]} if ctx.meta.get("version_of") else {}),
            **({"version": version} if version != REQUESTED else {}),
            **({"version_doi": version_doi} if version_doi else {})})

    def _log(self, res: Result, opts: Options, seconds: float) -> None:
        prefix = res.doi.split("/", 1)[0] if res.doi else None
        pdf_host = urllib.parse.urlparse(res.attempts[-1]["url"]).hostname if (
            res.found and res.attempts) else None
        af_config.log_event({
            "tool": "find_pdf", "doi_prefix": prefix, "status": res.status,
            "exit_code": res.exit_code, "dry_run": opts.dry_run,
            "pdf_host": pdf_host, "publisher": res.publisher, "source": res.source,
            "identity": (res.identity or {}).get("verdict"),
            "sources": [{"source": s["source"], "state": s["state"],
                         "elapsed_ms": s.get("elapsed_ms", 0)} for s in res.sources],
            "seconds": round(seconds, 2),
        }, secrets=self.secrets())
