# Changelog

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
