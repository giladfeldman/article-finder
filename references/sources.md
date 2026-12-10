# Sources and the order they are tried

`find_pdf.py` checks the local repository, then the user's Zotero library, then
asks the services below one at a time. After each service it tries that
service's PDF links; it stops at the first PDF that passes the format and
identity checks. Services after that point are listed as `skipped: not needed`.

| # | Source | What is asked | Needs | Notes |
|---|---|---|---|---|
| - | `repository` | local `index.json` | - | no network |
| - | `zotero` | the user's `zotero.sqlite`, read-only | Zotero installed | found via `ZOTERO_DATA_DIR`, a Zotero profile's custom data folder, or `~/Zotero`; absence is reported |
| 1 | `unpaywall` | `api.unpaywall.org/v2/<doi>?email=` | email | every `oa_locations[].url_for_pdf`, best first |
| 2 | `crossref` | `api.crossref.org/works/<doi>` | email (User-Agent) | publisher-deposited links with content type `application/pdf` or `unspecified`; these often need a subscription, so 401/403 is reported as `blocked` |
| 3 | `openalex` | `api.openalex.org/works/doi:<doi>?mailto=` | email | `best_oa_location` and `locations[].pdf_url` |
| 4 | `semantic_scholar` | `api.semanticscholar.org/graph/v1/paper/DOI:<doi>` | optional `S2_API_KEY` | `openAccessPdf`; also supplies arXiv and PMC ids |
| 5 | `arxiv` | `arxiv.org/pdf/<id>` | arXiv id (from an arXiv DOI or Semantic Scholar) | `skipped_upstream_failed` if Semantic Scholar did not answer |
| 6 | `europe_pmc` | Europe PMC search `DOI:"<doi>"` | - | open-access PMC copies via Europe PMC's render link, then NCBI |
| 7 | `pmc` | PMC id from OpenAlex or Semantic Scholar | - | same two links |
| 8 | `core` | `api.core.ac.uk/v3/outputs/doi/<doi>` | `CORE_API_KEY` (free) | opt-in: skipped without a key |
| 9 | `osf` | `osf.io/<id>/download` | an OSF / PsyArXiv DOI | not applicable to other DOIs |
| 10 | `doaj` | `doaj.org/api/search/articles/doi:"<doi>"` | - | full-text links of articles in open-access journals |
| 11 | `zenodo` | `zenodo.org/api/records/<id>` | a Zenodo DOI | PDF files of the record |
| 12 | `publisher` | the DOI landing page's `citation_pdf_url`, then guessed PDF addresses for a few large publishers | `--try-publisher-urls` | opt-in, off by default; usually works only on a campus network with a subscription |

There is no route through search-engine scraping, browser automation,
shadow libraries, social research networks, or institutional login.

## Per-source states

`ok`, `not_found`, `blocked`, `skipped` (with a reason; `opt_in: true` when the
user has simply not switched the route on), `skipped_upstream_failed`, `error`.
A source whose links were tried and all failed takes the state of the failure
(`blocked` for 401/403/429 or a page that is not a PDF, `error` for network
errors and cut-off files, `not_found` for 404 and wrong-article files).

`applicable: false` marks routes that do not apply to this DOI (for example
`osf` for a non-OSF DOI); no service was contacted for them.

## The contact email

Unpaywall requires it, Crossref and OpenAlex use it to put requests in their
"polite pool". It is sent to those three services only, and never written to
the event log.
