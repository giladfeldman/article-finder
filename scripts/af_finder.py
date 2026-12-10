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
"""
from __future__ import annotations

import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

import af_config
import af_identity
import af_repo
import af_sources
import af_zotero
from af_config import EXIT_ERROR, EXIT_FOUND, EXIT_INCOMPLETE, EXIT_NOT_FOUND, ConfigError
from af_http import BLOCKED, ERROR, NOT_FOUND, OK, SKIPPED, SKIPPED_UPSTREAM, FetchError, HttpClient
from af_sources import SourceReport

_PMID = re.compile(r"^\s*pmid\s*:?\s*(\d{1,9})\s*$", re.IGNORECASE)
INCOMPLETE_STATES = (BLOCKED, ERROR, SKIPPED_UPSTREAM)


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
        return out


class Finder:
    def __init__(self, settings: dict[str, str], repo_root: af_config.RepoRoot,
                 http: HttpClient | None = None, *, interactive: bool | None = None):
        self.settings = settings
        self.root = repo_root
        self.interactive = interactive
        self._http = http
        self.repo: af_repo.Repository | None = None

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
        return [self.settings.get(k, "") for k in ("ACADEMIC_EMAIL", "CORE_API_KEY", "S2_API_KEY")]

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

        if found:
            return
        reports = [ctx.reports[n] for n, _ in af_sources.COLLECTORS] + (
            [ctx.reports["zotero"]] if "zotero" in ctx.reports else [])
        if opts.dry_run:
            if res.candidates:
                res.status, res.exit_code = "dry_run", EXIT_FOUND
                return
            # Nothing listed is not a success: fall through to not_found / incomplete.
            res.notes.append("dry run: no link was listed")
        incomplete = [r for r in reports
                      if r.state in INCOMPLETE_STATES or (r.state == SKIPPED and not r.opt_in)]
        if incomplete:
            res.status, res.exit_code = "incomplete", EXIT_INCOMPLETE
            res.notes.append("not found, but the search was incomplete: "
                             + ", ".join(f"{r.source} {r.state}" for r in incomplete))
        else:
            res.status, res.exit_code = "not_found", EXIT_NOT_FOUND
        if res.quarantined:
            res.notes.append(f"{len(res.quarantined)} PDF(s) were a different article "
                             "and were held in quarantine, not stored")
        # Links that refused this script (bot checks, 403s) often open fine in
        # the user's own browser; hand them over instead of hiding them.
        res.try_in_browser = list(dict.fromkeys(
            a["url"] for a in res.attempts if a["outcome"] == BLOCKED))
        if res.try_in_browser:
            res.notes.append(f"{len(res.try_in_browser)} link(s) refused this script but may "
                             "open in your own browser: see try_in_browser; save the PDF and "
                             "add it with ingest_pdf.py")

    def _resolve_identifier(self, identifier: str, res: Result) -> str | None:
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
        except Exception as exc:  # noqa: BLE001 - sqlite errors, unreadable files: reported as error
            return SourceReport("zotero", ERROR,
                                f"could not read the Zotero database: {type(exc).__name__}: {exc}"), None
        if not paths:
            ms = int((time.monotonic() - start) * 1000)
            return SourceReport("zotero", NOT_FOUND, f"no PDF for this DOI ({how})", elapsed_ms=ms), None
        copy = af_zotero.choose_copy(paths, doi)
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
            try:
                data, ctype, final = ctx.http.pdf(cand.url)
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
            ident = af_identity.check_identity(data, ctx.doi, ctx.meta.get("title"))
            if ident.verdict in (af_identity.WRONG, af_identity.TRUNCATED):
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
            path = self._store(ctx, data, cand, final, ident, opts)
            res.status = "found" if ident.verdict == af_identity.OK else "found_unverified"
            res.exit_code = EXIT_FOUND
            res.path, res.source, res.identity = str(path), cand.source, ident.to_dict()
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

    def _holding_repo(self, opts: Options) -> af_repo.Repository:
        if opts.output_dir is not None:
            return af_repo.Repository(root=opts.output_dir, state=af_repo.STATE_EMPTY)
        return self.open_repository()

    def _store(self, ctx, data: bytes, cand, final: str, ident, opts: Options) -> Path:
        if opts.output_dir is not None:
            dest = opts.output_dir / f"{af_repo.doi_to_stem(ctx.doi)}.pdf"
            self._holding_repo(opts).write_atomic(dest, data)
            return dest
        return self.open_repository().add(ctx.doi, data, {
            "source": cand.source, "source_url": cand.url, "final_url": final,
            "title": ctx.meta.get("title") or "", "identity": ident.verdict,
            "identity_detail": ident.detail})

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
