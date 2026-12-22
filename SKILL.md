---
name: article-finder
description: Find and download legal open-access PDFs of academic articles by DOI or PMID (Unpaywall, OpenAlex, Crossref, Semantic Scholar, arXiv, Europe PMC/PMC, CORE, OSF preprints, DOAJ, Zenodo, DataCite, HAL, ERIC, OSTI, OpenAIRE and more, your own Zotero library, and a preprint when the journal version is not open), check each file is the right article, and keep them in a local article repository with a cache. Use when the user asks to find, fetch, download or get the PDF or full text of a paper, or gives a DOI, PMID or paper title and wants the article.
license: AGPL-3.0-only
---

# article-finder

SKILL_DIR: (not set by an installer; use the folder that contains this SKILL.md)

Every command below starts with `SKILL_DIR`. Replace it with the path on the
`SKILL_DIR:` line above (quote it; it may contain spaces).

Run the scripts with `uv run` when `uv` is available (it installs the one
optional dependency, `pypdf`, automatically). Otherwise use `python3` (or `python`
on Windows); without `pypdf` the identity check falls back to the `pdftotext`
program, and without either it is reported as `unverified`.

## What this skill will and will not do

- Only legal open-access routes and the user's own Zotero library. It never
  scrapes search engines, never drives a browser, never solves bot checks and
  never works around a paywall. If an article is closed access, say so and
  suggest the user's library, interlibrary loan, or emailing the author.
- Each service's terms were read where they could be (see
  `references/sources.md`). The links the services return point to many other
  sites whose terms were not all read: a site on the known list of sites whose terms
  do not allow scripts, or could not be read, is never contacted (its link goes to
  `try_in_browser`); a link given as a PDF file is downloaded from wherever it is;
  a link that may be a web page is read only on a short allow-list of repositories
  (robots.txt checked), else it goes to `try_in_browser`. Do not tell the user that
  every site's terms were checked.
- It sends the user's contact email to Unpaywall, Crossref and OpenAlex only.
- It needs internet access. If every source reports a network error and you run
  in a sandbox without network, ask the user to allow network access for this
  command rather than reporting the article as unavailable.

## Rules that always hold

1. **Fetch only with this skill's scripts.** Never download an article any other
   way (curl, wget, a web fetch, a browser tool, your own code), not even when a
   script stops, fails or finds nothing. Step 4 (`ingest_pdf.py`) is only for a
   PDF the user saved or named themselves, never for one you downloaded or found
   on disk on your own.
2. **Never swap the request for another without the user's yes.** Not a DOI that
   differs by a character, not a search hit, not a different version or a related
   paper. Show what you found (DOI, title, first authors, year, journal) and ask.
   Do not download it before they say yes. This is about what *you* choose to
   fetch: a file `find_pdf.py` returns for the DOI it was given (any `version`,
   e.g. the preprint) is not a swap. Keep it and report it as Step 3 says.
3. **When you need the user and cannot ask, stop.** If a step needs their answer
   (their email address, which paper they meant) and this run has no way to ask
   them (a one-shot command, no reply possible), stop there and report what you
   need from them. Do not guess, invent or work around it.

## Step 1 - Already have it?

```
uv run "SKILL_DIR/scripts/cache_check.py" "<DOI>"
```

Exit 0 = already stored (the JSON `path` is the file); status `hit_unverified`
means it could not be confirmed to be the right article (say so). Exit 1 = not
stored. Exit 3 = the repository is missing or empty, or Zotero could not be
read, so a miss proves nothing; mention the `repository.root` and `chosen_by` it
printed. Exit 2 = the repository is corrupt or damaged (unreadable index, an
entry whose file is missing, empty or of another size than recorded, or that
points outside the repository): stop and
tell the user.

## Step 2 - Turn the request into a DOI

- DOI or `https://doi.org/...` link: use it as given.
- PubMed ID: pass it as `PMID:12345678` (resolved through Europe PMC).
- Title, author or citation text: run
  `uv run "SKILL_DIR/scripts/search_title.py" "<title>" --author "<surname>" --year <year>`,
  then **show the user the best candidate (title, first authors, year, journal)
  and confirm it is the right paper before downloading.** Never pick a DOI by
  title similarity alone.

## Step 3 - Download

```
uv run "SKILL_DIR/scripts/find_pdf.py" "<DOI>" --pretty
uv run "SKILL_DIR/scripts/find_pdf.py" --batch dois.txt        # one per line, JSON line per item
uv run "SKILL_DIR/scripts/find_pdf.py" "<DOI>" --dry-run --pretty  # list links only (exit 0 only if a link was listed)
```

If the command stops with exit 2 and asks for an email, ask the user for their
email address and run `uv run "SKILL_DIR/scripts/find_pdf.py" --set-email <their email>`
once. Use only an address the user gives you for this: never invent one or take
it from git settings, the environment or other files. Until they give one, stop:
do not fetch the article another way (rules 1 and 3).

If the `crossref`, `datacite` and `jalc` sources all report `HTTP 404` in
`sources`, none of the three main DOI agencies knows the DOI: it is most likely
mistyped (or, rarely, registered with a smaller agency). Say so, even if the
status is `incomplete`, instead of "try again later". If any of
the three knows the DOI, it is registered: do not call it mistyped. You may look
up a near match, but only to show it to the user and ask (rule 2).

Read the JSON and report, in plain words:

| `status` (exit code) | What to tell the user |
|---|---|
| `found` (0) | The file `path`, the `source`, and that its identity was confirmed (`identity.method`: the DOI on the first pages, or the title when page 1 prints no other DOI). If `version` is `preprint`, say plainly that this is **the preprint** (`version_doi`), not the journal version, and that text and numbers may differ. If it is `published`, the file is the journal version (`version_doi`) of the preprint asked for. If it is `latest`, the DOI names one version (OSF `_vN`, Figshare `.vN`) and the file is the item's latest version, which may differ. If it is `unknown`, the file does not print the requested DOI (a title match), so say it is the right article but its version (preprint, accepted manuscript, journal version) is not shown. `requested` means the file prints the DOI asked for. |
| `found_unverified` (0) | The file `path`, and that it **could not be confirmed** to be the right article (`identity.detail`; verdict `unreadable` means the PDF's text could not be read at all). If the detail names a different DOI on page 1, it may be a comment, erratum, reply or preprint with the same title. Its `version` is `unknown` unless it is `latest`, `published` or `preprint` (see above). Suggest they open it and check. |
| `not_found` (1) | Every source that was asked had no open copy. Likely closed access, unless `try_in_browser` is present: then a free copy may be open there (an SSRN or bioRxiv DOI is `not_found` here because those sites do not allow scripts, not because the article is closed). |
| `incomplete` (3) | Not found, but some sources were blocked, failed or were skipped (list them from `sources` with their `reason`). Trying again later may help. |
| `error` (2) | Show the `error` message (bad input, no email, a corrupt or damaged repository, or an unexpected failure). |

If `try_in_browser` is present, give the user those links: the site refused
this script (often a bot check), or its terms do not allow scripts (sources with
`link_out: true`), but it usually opens in their own browser. If they
save the PDF, add it with Step 4. Never try to get past the site's check.

Always check `quarantined`: a non-empty list means a source served a
**different article**, a cut-off file, or only a document about the article: its
supplementary material, a correction or retraction notice, a peer review file
(verdict `companion_file`). Name the requested DOI, the `reason` and any
`printed_dois`; the file is kept in the repository's `quarantine/` folder and was
not stored as this article. Never move it into the repository by hand.

Every result names the repository folder (`repository.root`) and how it was
chosen (`ARTICLE_REPOSITORY` or the default `~/ArticleLibrary`). Mention it
the first time, and whenever a lookup looks wrong.

Optional flags: `--try-publisher-urls` also tries the publisher's own pages and
guessed PDF addresses (off by default; usually works only on a campus network
with a subscription; the publisher's terms were not read, but its robots.txt is
checked for every page and PDF address); `--output <folder>` saves there instead of the repository;
`--no-zotero` skips the Zotero library.

## Step 4 - A PDF the user already has

```
uv run "SKILL_DIR/scripts/ingest_pdf.py" "<file.pdf>" --doi "<DOI>"
```

It copies the file into the repository after checking that it is a PDF and that
its first page does not print a different DOI or open as a supplement, a
correction notice or a review file. Use `--accept-mismatch` only when the user,
told what the file is, says to store it anyway. It never overwrites a different
file already stored under that DOI.

`cache_check.py --recheck` lists files stored earlier that open as such a
document. It changes nothing: show the list to the user, with any files it could
not read. A listed correction or retraction is right when the DOI is the notice's
own. Only when the user agrees that a listed file is the wrong one, move it to
`quarantine/` with `cache_check.py --set-aside "<DOI>"`, then fetch the article again.

## Notes

- Sources, their order, the terms checked for each, and limits:
  `SKILL_DIR/references/sources.md` and `SKILL_DIR/references/rate-limits.md`.
- Optional free keys (environment or `config.env`): `CORE_API_KEY`, `S2_API_KEY`,
  `OPENALEX_API_KEY` (also lets `search_title.py` search OpenAlex; without it, it
  searches Crossref only and says so in `notes`).
- Repository layout and exit codes: `SKILL_DIR/references/repository.md`.
- Each run appends one line (sources, states, timings; never the email) to
  `events.jsonl` in the user config folder (`%APPDATA%\article-finder` on
  Windows, `~/.config/article-finder` elsewhere). `--no-log` turns this off.
