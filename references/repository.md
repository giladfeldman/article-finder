# The local article repository

Location: `ARTICLE_REPOSITORY` (environment variable or `config.env`), else
`~/ArticleLibrary`. Every result prints the folder and how it was chosen.
`find_pdf.py` creates the default folder on first use and says so; if
`ARTICLE_REPOSITORY` names a folder that does not exist, it stops instead
(exit 2), so a typo cannot start a second, empty repository.
`cache_check.py --init` creates it explicitly.

```
<root>/
  index.json            { "<doi>": { "filename", "subdir", "source", "title",
                                     "identity", "sha256", "size_bytes", "added", ... } }
  fulltext/<doi with / replaced by __>.pdf
  quarantine/<stem>__<hash>.pdf + .json   refused files (wrong article, supplement or
                                          notice, cut off) and files set aside; never indexed
```

A preprint found by the preprint hop is stored under the preprint's own DOI, with
`"version_of": "<the DOI that was asked for>"` in its entry; the requested DOI gets
no entry, so a later lookup of it searches again for the journal version.

A file that is not shown to be the requested version is stored under the requested
DOI with `"version"` (`latest`: a versioned OSF/Figshare DOI answered with the item's
latest version; `published` or `preprint`: OpenAlex merges the DOI with that version
and the file prints its DOI, given as `"version_doi"` (`published` only for an
OpenAlex article or review record whose own location is a journal; any other record
type, or a repository deposit typed "article", gives `unknown`); `unknown`: the file does not
print the requested DOI, as with a title match or an unconfirmed or unreadable file).
A later cache hit reports the same `version`. An entry without the field is the
requested version when its identity was confirmed by the DOI, and `unknown`
otherwise (entries stored before 1.1 have no field).

The index has four states, reported as `repository.state`:

| state | meaning | `cache_check.py` on a miss |
|---|---|---|
| `ok` | readable, has entries | exit 1 (miss); exit 2 if this DOI's entry is damaged |
| `empty` | folder exists, no entries | exit 3: a miss proves nothing; check the folder is the intended one |
| `absent` | no folder | exit 3 |
| `corrupt` | `index.json` cannot be read | exit 2; `find_pdf.py` refuses to write and never overwrites it |

Writes are atomic (temporary file, then rename).

## Exit codes

| code | `find_pdf.py` | `cache_check.py` | `ingest_pdf.py` |
|---|---|---|---|
| 0 | found (or a dry run that listed at least one link) | hit (`hit` or `hit_unverified`) | stored or already held |
| 1 | every source asked answered "no copy" (also a dry run that listed nothing) | miss | refused, nothing changed |
| 2 | error (input, configuration, corrupt or damaged repository, unexpected failure) | the same | the same |
| 3 | nothing found and some source was blocked, failed or skipped | repository absent or empty, Zotero unreadable, or `--recheck` could not read a file | - |

Batches exit with the most severe item code: 2, then 3, then 1; 0 only if
every item succeeded.

## Identity verdicts

`ok` (the DOI is printed on page 1; or only on page 2, while page 1 prints no DOI and
the known title also matches; or 85% of the title's words appear and page 1 prints no
other DOI),
`companion_file` (page 1 opens as a document about the article, whatever DOI or title
it prints: "Supplementary Materials for", "Correction to:", "Peer Review File";
or the address serves only supplementary files; quarantined, and refused by
`ingest_pdf.py` unless `--accept-mismatch` is given. Not applied when the requested
title, if known, itself starts that way (or, for a notice, ends that way), to a review with a Peer Community In DOI, or to a
notice of over 3 pages with the article behind it in the same PDF. Such a heading on
page 2 behind a cover sheet, a notice of over 3 pages with no article behind it, and a
notice of 2-3 pages with an article heading further on give `unverified`),
`wrong_article` (page 1 prints other DOIs and neither matches; quarantined),
`truncated` (no PDF end marker; quarantined), `unreadable` (the text extractor
failed; stored, labelled, status `found_unverified`, `version: "unknown"`, never
reported as confirmed, also on a later cache hit), `unverified` (no extractor, nothing to compare, or the
title matches but page 1 prints a different DOI, as a comment, erratum, reply or
preprint with the same title would; or the DOI is printed only on page 2 and either
page 1 prints another DOI or the title does not match; or a versioned DOI (OSF
`_v2`, Figshare `.v1`) whose pages 1-2 print only the unversioned DOI, so the work
is right but its version is not shown; stored, labelled, status `found_unverified`).

A copy in the user's Zotero library gets the same check (in `cache_check.py` too):
every PDF attachment is tried, a wrong or cut-off one is never returned, and one
that cannot be read, or whose file is missing on disk, is skipped with its reason
while the search continues; if no other copy turns up, Zotero counts as failed
(exit 3), not as "no PDF in Zotero". Linked files stored relative to Zotero's
linked-attachment base folder are found through that folder (`prefs.js`).

A damaged repository is exit 2, like a corrupt index: an index entry that is not
an object, has no valid `filename`/`subdir`, or points outside the repository root
(`..`, an absolute path, a drive), and an entry whose file is missing, empty
(0 bytes) or of another size than the `size_bytes` it recorded. The check is
on the path as written, so a subfolder that is a link to another drive stays valid.
