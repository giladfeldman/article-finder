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
  quarantine/<stem>__<hash>.pdf + .json   refused files (wrong article, cut off); never indexed
```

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
| 3 | nothing found and some source was blocked, failed or skipped | repository absent or empty, or Zotero unreadable | - |

Batches exit with the most severe item code: 2, then 3, then 1; 0 only if
every item succeeded.

## Identity verdicts

`ok` (the DOI is printed on page 1; or only on page 2, while page 1 prints no DOI and
the known title also matches; or 85% of the title's words appear and page 1 prints no
other DOI),
`wrong_article` (page 1 prints other DOIs and neither matches; quarantined),
`truncated` (no PDF end marker; quarantined), `unreadable` (the text extractor
failed; stored, labelled), `unverified` (no extractor, nothing to compare, or the
title matches but page 1 prints a different DOI, as a comment, erratum, reply or
preprint with the same title would; or the DOI is printed only on page 2 and either
page 1 prints another DOI or the title does not match; stored, labelled, status
`found_unverified`).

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
