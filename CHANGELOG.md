# Changelog

## 1.1.2 - 2026-12-22

- Fixed: a supplement could be stored as the article. For
  10.1097/ACM.0000000000001033 Unpaywall links to the article's supplementary
  tables; they print the article's title, so 1.1.1 reported them as `found`. A PDF
  whose first page opens with a common heading of supplementary material, a
  correction or retraction notice, or a peer review file, or that comes from an
  address that serves only supplements, is now `companion_file`: held in
  `quarantine/`, and the search goes on. `ingest_pdf.py` refuses it unless
  `--accept-mismatch` is given, and a copy in Zotero is skipped. Unusual headings
  can still get through. A correction or retraction notice that you ask for by its own
  DOI is still returned when its registered title says that it is one ("Retracted: ..."
  does not: articles carry that title too). `ingest_pdf.py` does not know the title, so it
  refuses such a notice, and `--accept-mismatch` stores it.
- Doubtful cases are `found_unverified`: such a heading behind a cover sheet, a
  notice of over 3 pages with no article behind it, or a file of 2-3 pages that
  opens as a notice but has an article heading further on.
- New: `cache_check.py --recheck` lists files stored by earlier versions that open
  this way, and names every file it could not read (then exit 3, `incomplete`). It
  changes nothing.
- New: `cache_check.py --set-aside <DOI>` moves one stored file to `quarantine/`, so
  that the right one can be fetched.
- Measured: 13 references of a healthcare review, of which 4 have a legal copy
  listed in OpenAlex. 1.1.1 fetched 2 of the 4; the other 2 sites refuse scripts
  (HTTP 403), so the tool hands over their links for the browser.

## 1.1.1 - 2026-12-19

Instructions only (`SKILL.md`); no script changed except the version number.

A test with OpenCode's free model, where it could not ask questions, found two
ways it stepped around the skill. Given a mistyped DOI, it found the DOI that
differs by one character and downloaded that article without asking. With no
email address set, it downloaded the PDF with `curl` and stored it with
`ingest_pdf.py`.

- New section "Rules that always hold". (1) Articles are fetched only with the
  skill's scripts, never another way. (2) The request is never swapped for
  another DOI, search hit or version without the user's yes. (3) When the user's
  answer is needed and the run cannot ask, the AI stops and reports what it needs.
- A DOI that all three DOI agencies the skill asks (Crossref, DataCite, JaLC)
  report as `404` is called likely mistyped, not "try again
  later"; a near match is only shown, never fetched. (Crossref and Unpaywall
  alone are not enough: both answer `404` for valid arXiv, Zenodo and OSF DOIs.)
- A file the script returns for the requested DOI, including another version of
  it, is not a swap: it is kept and reported.
- With no email set, the AI stops until the user gives one, and uses only an
  address the user gives, never one from git settings or the environment.
- Tests: the hygiene scan now skips every folder `.gitignore` excludes (it read a
  local, never-shipped folder as shipped), and a new test keeps the two lists in step.

## 1.1.0 - 2026-12-13

Each route's terms and robots.txt were read before it was added or kept; the
clause and its address are in `references/sources.md`. A site on the link-out list
(terms forbid scripts, or could not be read) is never fetched: its links are handed
to the browser (`try_in_browser`). The services link to many other sites whose terms
were not read: a link given as a PDF file is downloaded from them; a link that may
be a web page is read only on an allow-list of repositories, else it goes to the
browser.

Fixes:

- PMC is fetched only through the PMC Cloud Service bucket (the route PMC names for
  automated retrieval), highest version first. 1.0 fetched the PMC and Europe PMC
  websites, which their terms do not allow for scripts; those pages are now browser
  links, and a PMC id found in such a link is used for the Cloud route.
- Semantic Scholar: a DOI link or abstract page listed as `openAccessPdf` is not taken
  as a PDF; after HTTP 429 it waits and retries once, then reports `blocked` with a
  hint to get the free `S2_API_KEY`.
- OpenAlex: optional free `OPENALEX_API_KEY`, sent as `api_key` and kept out of the
  event log. `search_title.py` uses OpenAlex search only with a key (Crossref
  otherwise) and says so in `notes`.
- OSF: every OSF-hosted DOI prefix (MetaArXiv, INA-Rxiv, MindRxiv and others) and
  versioned ids (`osf.io/abc12_v1`, with the unversioned id as fallback).
- Per-host pauses from terms and robots.txt: arXiv 3 s, OSF 10 s, and the Crawl-delay
  of any repository whose landing page is read.
- A redirect to a site whose terms do not allow scripts is not followed.
- A test that ran `find_pdf.py` in a subprocess reached the real services; it now
  goes to a closed local port, so the suite is fully offline.

New routes: DataCite, Figshare (API), PsychArchives, HAL, ERIC, OSTI, PubMed LinkOut
(E-utilities), repository landing pages on an allow-list (World Bank Open Knowledge,
OSTI, Jxiv, Copernicus, PsychArchives), JaLC, bioRxiv / medRxiv metadata (PDF in the
browser), OpenAIRE (60 requests an hour), Europe PMC preprint records, and a link-out
list (SSRN, Persée, OpenEdition, TechRxiv, IMF eLibrary, J-STAGE, SSOAR, PhilPapers).

Preprint hop: when the requested version is not found, a preprint of it (Crossref
`has-preprint`, the bioRxiv published-version mapping) is looked for. A file found
this way that prints the preprint's DOI carries `version: "preprint"`, `version_doi`
and a note in capitals, and is stored under the preprint DOI. Every found file now carries `version`.

Cross-model review (2026-12-10), each finding reproduced by an offline test first:

- A "full text" link that may be a web page (DOAJ `fulltext`, CORE `fullTextLink`,
  DataCite `contentUrl`, Crossref `unspecified`, OpenAIRE instances) is no longer
  downloaded as a PDF unless its address names a file; and a `doi.org` or
  `hdl.handle.net` link from any service is resolved through the resolver's REST
  API, never fetched. Both go to `repository_page` (allow-list, robots.txt, every
  redirect hop) or to the browser. OpenAIRE now runs before `repository_page`.
- Host names are compared as the network reaches them: full-width letters, the
  ideographic full stop and other dot forms no longer slip past the link-out list
  or the redirect guard; a percent-encoded host is refused. PMC website paths are
  matched after percent-decoding and collapsing `//`, and `/pmc` itself matches.
- `--try-publisher-urls` asks the DOI REST API where the DOI leads instead of the
  web resolver, and fetches the publisher page and every PDF address (guessed ones
  included) only where the publisher's robots.txt allows it.
- Version labels say only what the file shows. New label `unknown`: the file does
  not print the requested DOI (a title match, an unconfirmed or unreadable file),
  so its version is not shown; 1.1 drafts labelled these `requested`. Zotero copies
  follow the same rule. Index entries without a `version` read as `requested` only
  when their identity was confirmed by the DOI.
- The preprint hop no longer labels a file `preprint` when the file prints another
  DOI: a file printing the journal DOI keeps `published`, one printing no DOI is
  `unknown` with a note naming the preprint.
- An `unreadable` PDF keeps the 1.0 rule (stored, labelled, `found_unverified`,
  never confirmed on a cache hit); it is now also `version: "unknown"`, and the docs
  say so.
- `repository_page` reports a resolver that did not answer even when another page
  was read (`error`, so the search is `incomplete`), and names the links it did not
  look at (over its limits, or on sites not on the allow-list). A malformed bioRxiv
  published-version answer, and malformed PubMed LinkOut entries, are `error`, not
  "no copy".
- robots.txt is read by article-finder's own RFC 9309 matcher, the same on every
  supported Python. Python's `urllib.robotparser` ignores `*` and `$` on 3.10-3.12
  and obeys the first matching line rather than the longest, so a wildcard
  Disallow (as on the World Bank, Jxiv and PsychArchives sites) was read as allowed.
- One repository landing page that fails no longer discards the PDF links found on
  the others; a page that refuses the script is reported as blocked, not "no PDF".
- The bioRxiv published-version lookup escapes the DOI in its URL.
- An OpenAlex record merged under another DOI labels that copy `published` only for
  an article or review; any other record type (dataset, erratum, chapter) is
  `unknown`.
- robots.txt is read more carefully: a byte-order mark no longer hides the first
  group; paths are compared in their percent-encoded form (`%2F` is not a `/`,
  `%7E` is `~`), `;` parameters are kept, and `//`, `.` and `..` in a link are
  resolved before matching. Many `*` in one rule no longer slow the run; only the
  first 500 KiB of a robots.txt is read; a `Crawl-delay` above 60 seconds is read as
  60, and a negative or non-numeric one is ignored. Hosts that differ only in letter
  case share one robots.txt. The site lists (link-out, PMC) also resolve `..`.
- One failing lookup no longer discards what others found: a PMC id whose listing
  fails, a bioRxiv or medRxiv server that is down, or one unreadable PDF link on a
  landing page. A malformed link from any service no longer stops the whole run.
- PubMed LinkOut reports "skipped" rather than "no PMID" when Europe PMC, OpenAlex
  or Semantic Scholar did not answer.
- DOIs containing `#`, `?`, `;` or `%` are escaped in the DOI links handed to your
  browser and in the publisher-page lookup. An arXiv id from Semantic Scholar is
  used only if it has the shape of an arXiv id. A DOI with a quote or backslash is
  not sent to the Europe PMC, DOAJ, HAL or ERIC search (it would break the query).
  ERIC records must carry exactly the requested DOI, not a longer one containing it.
- An OpenAlex merged record labels a copy `published` only when the record's own
  location is a journal (OpenAlex also types repository deposits as articles), and
  only when that merged DOI is the one DOI the file prints on page 1 (a comment
  printing its own DOI beside it stays `unknown`).
- Landing pages handed to your browser no longer use up the three-page limit, so an
  allow-listed repository page listed after them is still read. A DOI or Handle
  link containing a raw `#` or `?` is looked up whole.
- One malformed entry in an answer from bioRxiv (a version like "2a"), Crossref,
  Europe PMC, DOAJ or OpenAIRE is skipped instead of failing the whole route.
- robots.txt: any 4xx other than 401, 402, 403, 407, 429 and 451 counts as "no
  robots.txt" (RFC 9309); a `//` in a rule matches as it does in the path; a
  robots.txt over 500 KiB with no line break in its first 500 KiB refuses the site
  instead of allowing everything, and a rule ending exactly at 500 KiB is kept.

The README gains "How it finds articles" and "Sources we deliberately do not use".

## 1.0.0 - 2026-12-10

First public release.

- Legal open-access sources only: Unpaywall (every open location), Crossref links,
  OpenAlex, Semantic Scholar, arXiv, Europe PMC / PMC, CORE (with a key), OSF /
  PsyArXiv, DOAJ, Zenodo, and the user's own Zotero library. Publisher pages and
  guessed publisher PDF addresses are opt-in (`--try-publisher-urls`).
- Every source reports one state: ok, not_found, blocked, skipped (with reason),
  skipped_upstream_failed, error.
- Identity check on every PDF (DOI or title on the first pages): ok, wrong_article,
  truncated, unreadable, unverified. Wrong and cut-off files are quarantined. A title
  match counts as confirmed only when page 1 prints no other DOI; when it does (a
  comment, erratum, reply or preprint with the same title), the file is kept as
  `found_unverified` and the detail names the DOI(s) page 1 prints and the title score.
  The same holds when the requested DOI is printed only on page 2 while page 1 prints
  another DOI (a comment citing the article).
  A requested DOI seen only on page 2 confirms the article only if the known title
  also matches, so a comment citing it in a reference list is not confirmed.
  A DOI broken across lines at "10." or at the slash is still seen on page 1, and a
  DOI is never matched across a line break inside a run of letters or digits.
- Zotero copies get the same identity check, in `find_pdf.py` and `cache_check.py`:
  every PDF attachment is tried (a verified one preferred), a wrong or cut-off file is
  never returned, and an unreadable one is skipped with its reason instead of ending
  the search. `cache_check.py` reports a copy it cannot confirm as `hit_unverified`.
  An attachment whose file is missing on disk (or a linked file relative to an unknown
  base folder) is named with its reason and leaves the run incomplete (exit 3) instead
  of reading "no PDF in Zotero"; linked files resolve through Zotero's base folder.
- A damaged repository is an error (exit 2), never a miss: an index entry that is
  malformed or points outside the repository root, or whose file is missing, empty or
  of another size than the index recorded.
- A 200 answer that lacks the field every real answer carries (Unpaywall, OpenAlex,
  Semantic Scholar, Europe PMC, DOAJ) is an `error`, never "no results". A response
  over the 100 MB cap is refused with an error instead of being cut. A link with a
  space or control character is one failed link, not a failed search.
- A dry run exits 0 only when it listed at least one link (a Zotero copy included);
  with nothing listed it reports `not_found` (1) or `incomplete` (3).
- Every command turns an unexpected failure into one JSON error line and exit 2,
  never exit 1 (which means "not found"); a closed output pipe also exits 2.
  `ingest_pdf.py --batch` reports an unreadable file as that item's error and goes on
  with the rest. A piped batch on stdin is read as UTF-8 (BOM dropped) whatever the
  console code page.
- `search_title.py` exits 1 when no candidate shares a word with the title; shared
  stopwords do not count as a match.
- Source labels: PMC is `skipped_upstream_failed` when either OpenAlex or Semantic
  Scholar did not answer; a source whose links were all tried already reads
  `not_found`, not `ok`.
- Exit codes 0 found, 1 not found, 3 incomplete, 2 error, also for batches.
- PMID input (through Europe PMC); `search_title.py` for title lookups.
- Settings and the event log live in the user config folder, not the install folder.
- Stored file names for very long or lookalike DOIs are bounded and collision-free.
- Installers for Claude Code, Codex and OpenCode that copy files and record the
  install folder in SKILL.md. They never touch a different skill of the same name
  unless asked (`--replace`), keep the previous copy on update, and never delete:
  a folder that cannot be moved in one step leaves everything unchanged. They stop
  loudly instead of nesting the new copy if the install folder reappears before the
  final move, keep the staging marker until that move succeeded, and never merge a
  backup into an earlier one made in the same second. `install.sh --agents "claude codex"`
  installs both. Python's
  cache files from using the skill do not count as a change, so re-running the
  installer on an unchanged copy makes no backup.
- The installers clean up only their own leftovers: a staging folder is removed only
  if it carries the installer's marker and is over an hour old, so a concurrent run
  or a folder that merely has the name is never touched.
- README for first-time users: a five-step quick start, example requests, how to
  update and remove, and a troubleshooting table.
