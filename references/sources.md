# Sources and the order they are tried

`find_pdf.py` checks the local repository, then the user's Zotero library, then
asks the services below one at a time. After each service it tries that
service's PDF links; it stops at the first PDF that passes the format and
identity checks. Services after that point are listed as `skipped: not needed`.
If nothing is found and a preprint of the article is known, the preprint hop
runs last (see below).

Every link, whichever service supplied it, first passes the host policy in
`scripts/af_policy.py`. That policy is a list of known sites, not a reading of
every site's terms: the services below link to many journal and repository sites
whose terms were not read.

- A link on a site on the link-out list (terms forbid scripts, or could not be
  read; table below) is never fetched, and a redirect to such a site is not
  followed. It is handed to the user in `try_in_browser`. Hosts are compared in the
  form the network reaches them (IDNA: full-width letters and other dot characters
  count as the plain host; a percent-encoded host is refused), and paths after
  percent-decoding and with duplicate slashes collapsed.
- A link the service gives as a file (Unpaywall `url_for_pdf`, OpenAlex `pdf_url`,
  Crossref `application/pdf`, CORE `downloadUrl`, HAL, Zenodo, Figshare, arXiv,
  ...) is downloaded from whatever site it is on, following redirects to any site
  not on the link-out list.
- A link that may be a web page (a `doi.org` or `hdl.handle.net` link from any
  service; DOAJ `fulltext`, CORE `fullTextLink`, DataCite `contentUrl`, Crossref
  `unspecified` and OpenAIRE instance links whose address does not name a file:
  `.pdf`, `/pdf`, `pdf=`, `/download`, `/bitstream/`) is never downloaded as a PDF.
  It goes to `repository_page` (resolver links through the resolver's REST API,
  then the allow-list and robots.txt), or, on a site not on the allow-list, to
  `try_in_browser`.
- A response that is not a PDF (an HTML page served for a PDF link) is refused
  and never parsed for further links.

The order below is a reasoned order, not one measured on a sample of DOIs.

| # | Source | What is asked | Needs | Notes |
|---|---|---|---|---|
| - | `repository` | local `index.json` | - | no network |
| - | `zotero` | the user's `zotero.sqlite`, read-only | Zotero installed | found via `ZOTERO_DATA_DIR`, a Zotero profile's custom data folder, or `~/Zotero`; absence is reported |
| 1 | `unpaywall` | `api.unpaywall.org/v2/<doi>?email=` | email | every `oa_locations[].url_for_pdf`, best first; landing pages are kept for `repository_page` |
| 2 | `crossref` | `api.crossref.org/works/<doi>` | email (User-Agent) | publisher-deposited PDF links (often need a subscription: 401/403 is `blocked`); also the `has-preprint` relation for the preprint hop |
| 3 | `openalex` | `api.openalex.org/works/doi:<doi>?mailto=` | email; optional `OPENALEX_API_KEY` | `best_oa_location` and `locations[].pdf_url`; PMC id, PMID, landing pages |
| 4 | `semantic_scholar` | `api.semanticscholar.org/graph/v1/paper/DOI:<doi>` | optional `S2_API_KEY` | `openAccessPdf`, except DOI links and known abstract pages; also arXiv and PMC ids. One pause and retry after HTTP 429, then `blocked` with a hint to get the free key |
| 5 | `arxiv` | `arxiv.org/pdf/<id>` | arXiv id | 3 seconds between requests |
| 6 | `europe_pmc` | Europe PMC REST search `DOI:"<doi>"` | - | open full-text links, including preprint records (`PPR`); the PMC id goes to `pmc`. The website's PDF render is never fetched |
| 7 | `pmc` | PMC Cloud bucket listing `pmc-oa-opendata.s3.amazonaws.com/?list-type=2&prefix=PMC<id>.` | a PMC id | the highest version's PDF; with no PDF in the bucket, the PMC article page is handed to the browser |
| 8 | `core` | `api.core.ac.uk/v3/outputs/doi/<doi>` | `CORE_API_KEY` (free) | opt-in: skipped without a key |
| 9 | `osf` | `osf.io/download/<id>/` | an OSF-hosted DOI (any provider prefix, `_vN` versions) | for a versioned id, then the unversioned id (latest version); PsyArXiv fallback for 10.31234; 10 seconds between requests (robots.txt) |
| 10 | `doaj` | `doaj.org/api/search/articles/doi:"<doi>"` | - | full-text links of articles in open-access journals |
| 11 | `zenodo` | `zenodo.org/api/records/<id>` | a Zenodo DOI | PDF files of the record |
| 12 | `datacite` | `api.datacite.org/dois/<doi>` | a DOI Crossref does not know | `contentUrl` files; the item page for `psycharchives` |
| 13 | `figshare` | `api.figshare.com/v2/articles/<id>` | a Figshare DOI (10.6084) | PDF files of the item |
| 14 | `psycharchives` | the DataCite item page's `citation_pdf_url` | a PsychArchives DOI (10.23668) | robots.txt checked; 2 seconds between requests |
| 15 | `hal` | `api.archives-ouvertes.fr/search/?q=doiId_s:"<doi>"` | - | the main file of the HAL record |
| 16 | `eric` | `api.ies.ed.gov/eric/?search=url:"<doi>"` | - | `files.eric.ed.gov/fulltext/<id>.pdf` when ERIC holds the full text with permission |
| 17 | `osti` | `www.osti.gov/api/v1/records?doi=<doi>` | - | the record's `fulltext` link |
| 18 | `pubmed_linkout` | NCBI E-utilities `elink.fcgi?cmd=llinks&id=<pmid>&tool=article-finder` | a PMID | free full-text PDF links; free landing pages on the allow-list and `doi.org` / `hdl.handle.net` links go to `repository_page`, other free landing pages to the browser; malformed entries inside `linksets` are reported (`error` when nothing else was usable) |
| 19 | `openaire` | `api.openaire.eu/graph/v2/researchProducts?pid=<doi>` | - | open instances' URLs (mostly item pages and resolver links, which go to `repository_page`); at most 60 requests per hour per run |
| 20 | `repository_page` | landing pages from Unpaywall, OpenAlex, Semantic Scholar, PubMed, and the web-page links of the sources above | a page on an allow-listed repository | `doi.org` and `hdl.handle.net` links are first resolved through the resolver's REST API (`/api/handles/<handle>`, at most 3 links, two hops each; the target is not fetched to learn where it is); at most 3 allow-listed pages are read; links over either limit, and resolved pages on sites not on the allow-list, are named in the reason; a resolver that does not answer makes the route `error` unless a PDF was found; `citation_pdf_url`, robots.txt checked for the page and for the PDF path; every redirect hop of the page must again be an allow-listed repository whose robots.txt allows it (a refused hop is not followed and the page goes to `try_in_browser`), and every redirect hop of the PDF download is robots-checked; a resolver API answer that redirects away from `/api/handles/` is not followed; pages on browser-only sites go to `try_in_browser`; other landing pages are not read. A robots.txt that cannot be fetched (network or server error) makes the route `error`, not a browser-only answer |
| 21 | `jalc` | `api.japanlinkcenter.org/dois/<doi>` | a DOI neither Crossref nor DataCite knows | Japanese DOIs; JaLC gives a `doi.org` link, resolved through the DOI REST API; the landing page is read only on Jxiv; J-STAGE goes to the browser |
| 22 | `biorxiv` | `api.biorxiv.org/details/<server>/<doi>/na/json` | a bioRxiv / medRxiv DOI | title and latest version only; the PDF page goes to the browser |
| 23 | `link_out` | nothing | an SSRN, Persée, OpenEdition, TechRxiv or IMF DOI | the DOI link goes to `try_in_browser` |
| 24 | `publisher` | where the DOI leads (DOI REST API), that page's `citation_pdf_url`, then guessed PDF addresses for a few large publishers | `--try-publisher-urls` | opt-in, off by default; usually works only on a campus network with a subscription. The publishers' terms were not read: the page and every PDF address are fetched only where the publisher's robots.txt allows them (every redirect hop too); a page on a link-out site goes to the browser |
| - | `preprint_hop` | Crossref `has-preprint`, bioRxiv `pubs/<server>/<doi>` | nothing found above | up to 3 preprint DOIs: repository first, then routes 1-23 for the preprint (not Zotero, not `publisher`, no further hop). Sources are labelled `preprint:<name>`. A file that prints the preprint's DOI carries `version: "preprint"` and `version_doi`, and a note in capitals; a file that prints another DOI keeps the label that DOI gives (`published` when OpenAlex merges the preprint with the journal DOI it prints), and one that prints no DOI is `unknown`, with a note in capitals naming the preprint. A malformed bioRxiv answer makes the hop `error`, not "no preprint". The file is stored under the preprint DOI with `version_of` |

There is no route through search-engine scraping, browser automation,
shadow libraries, academic social networks, or institutional login.

## Terms checked for each route

Read from this machine on 2026-12-10, by plain HTTP requests. A route whose
terms forbid scripts, or whose terms could not be read, is link-out only: its
links are handed to the user's browser and never fetched.

| Route | Decision | Where the terms are | What they say (short) |
|---|---|---|---|
| Unpaywall | fetch the REST API | https://unpaywall.org/products/api ; https://unpaywall.org/legal/terms-of-service (both pages are drawn by JavaScript; text read from the site's script bundle) | API page: requests carry `?email=`; "Please limit use to 100,000 calls per day". Terms of Service: no "automated use of the Service, except as expressly permitted under these Terms"; they do not name the API, which the API page offers for programs |
| PMC | fetch, PMC Cloud only | https://pmc.ncbi.nlm.nih.gov/tools/openftlist/ ; https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/ | Cloud Service, OAI-PMH, E-utilities and BioC are "the only services that may be used for automated retrieval"; the bucket is open without login |
| PMC website | link-out | https://pmc.ncbi.nlm.nih.gov/about/copyright/ | systematic downloading from the main PMC site is prohibited |
| Europe PMC | REST API only; website link-out | https://europepmc.org/Copyright (403 to this script on 2026-12-10, so not re-read here) | "Implemented OAI, RESTful, SOAP, and bulk download services ... are the only services that may be used for automated downloading" |
| Semantic Scholar | fetch | https://www.semanticscholar.org/product/api/license | do not exceed or circumvent rate limits |
| OpenAlex | fetch | https://docs.openalex.org/how-to-use-the-api/rate-limits-and-authentication | casual use needs no key; a free key gives a daily allowance |
| Crossref | fetch | https://www.crossref.org/documentation/retrieve-metadata/rest-api/ ; https://api.crossref.org/robots.txt (404: none) | public REST API; polite pool with contact details (`mailto`) |
| arXiv | fetch, 3 s pace | https://info.arxiv.org/help/api/tou.html | no more than one request every three seconds |
| DOAJ | fetch | https://doaj.org/api/docs | public API |
| Zenodo | fetch | https://about.zenodo.org/terms/ | public records and API |
| CORE | fetch with the user's key | https://core.ac.uk/terms | API use needs a licence; free for personal use |
| OSF | fetch, 10 s pace | https://osf.io/robots.txt | `/api/` disallowed (not used); downloads allowed; Crawl-delay 10 |
| HAL | fetch | https://hal.science/robots.txt | bulk users are asked to use the API |
| OpenAIRE | fetch, 60/hour | https://graph.openaire.eu/docs/apis/terms/ | free to use; 60 requests per hour without a token; CC BY attribution |
| DataCite | fetch | https://support.datacite.org/docs/rate-limit | public API; 500 requests per 5 minutes per IP |
| Figshare | API fetch; website link-out | https://docs.figshare.com/ | at most one request per second; figshare.com robots.txt is behind a bot check |
| PsychArchives | fetch, 2 s pace | https://www.psycharchives.org/en/about ; robots.txt | use under each item's licence, "No further restrictions apply"; Crawl-delay 2 |
| PubMed LinkOut | fetch | https://www.ncbi.nlm.nih.gov/home/about/policies/ | at most 3 requests a second; send `tool` (the email is optional and not sent) |
| ERIC | fetch | https://eric.ed.gov/robots.txt ; https://eric.ed.gov/?copyright | robots.txt allows all; full texts held with permission |
| ERIC files (files.eric.ed.gov) | fetch the full-text PDF | https://files.eric.ed.gov/robots.txt (404: none) ; ERIC copyright page above | no robots.txt; the files are the full texts ERIC holds with permission |
| OSTI | fetch | https://www.osti.gov/api/v1/docs ; https://www.osti.gov/disclaim | documented public API; no excessive requests |
| DOI / Handle resolvers (doi.org, hdl.handle.net) | fetch the REST API only (any resolver link a service returns is resolved this way, never fetched) | https://www.doi.org/the-identifier/resources/factsheets/doi-resolution-documentation (section 5) ; https://doi.org/robots.txt (404: none) ; https://hdl.handle.net/robots.txt | documented "Proxy Server REST API" for programmatic resolution: GET /api/handles/<handle> returns JSON; hdl.handle.net offers the same path; its robots.txt sets `Crawl-delay: 1` (the client's default pause is already 1 s) |
| JaLC | fetch, one request per DOI | https://japanlinkcenter.org/top/doc/JaLC_general_riyoukiyaku.pdf | REST API offered; mass downloading by mechanical means forbidden |
| Jxiv | fetch the landing page | https://jxiv.jst.go.jp/jxiv_docs/ja/Jxiv_browsing_terms_ja.html ; robots.txt | mass downloading by mechanical means forbidden; one user-asked file is not mass |
| World Bank Open Knowledge | fetch the landing page, 10 s pace | https://www.worldbank.org/en/about/legal/terms-and-conditions ; robots.txt | lawful, personal, non-commercial use; Crawl-delay 10 |
| Copernicus journals | fetch the landing page | journal site footer (e.g. https://egusphere.copernicus.org/) ; robots.txt | content under CC BY 4.0; robots.txt allows all |
| bioRxiv / medRxiv | API metadata; PDF link-out | https://www.biorxiv.org/tdm (403) | policy for machine access could not be read |
| SSRN | link-out | https://www.ssrn.com/ terms and robots.txt (403) | could not be read |
| SSOAR | link-out | GESIS guidelines page (403) | could not be read |
| SciELO Preprints | link-out | about page | no terms text found |
| Persée | link-out | https://www.persee.fr/robots.txt | `Disallow: /` for every agent |
| J-STAGE | link-out | https://www.jstage.jst.go.jp/robots.txt | PDF paths disallowed |
| OpenEdition | link-out | site | PDF for subscribers only |
| TechRxiv | link-out | site | bot check on every page |
| IMF eLibrary | link-out | https://www.elibrary.imf.org/robots.txt | `Disallow: /` for every agent; human verification on first request |
| PhilPapers / PhilArchive | link-out | terms page and robots notice | scripted mass querying counts as abuse |

## Per-source states

`ok`, `not_found`, `blocked`, `skipped` (with a reason; `opt_in: true` when the
user has simply not switched the route on; `link_out: true` when its links are
on sites that do not allow scripts and were handed to the browser),
`skipped_upstream_failed`, `error`. A source whose links were tried and all
failed takes the state of the failure (`blocked` for 401/403/429 or a page that
is not a PDF, `error` for network errors, cut-off files and malformed answers,
`not_found` for 404 and wrong-article files). A PDF whose text cannot be read
(identity `unreadable`) is not a failed link: it is stored, labelled, and the
result is `found_unverified` with `version: "unknown"` (the 1.0 rule: stored,
labelled; never reported as confirmed, also on a later cache hit). A `link_out` source does not make a search
incomplete: the site's answer is known (no scripts), and the link is listed.

`applicable: false` marks routes that do not apply to this DOI (for example
`osf` for a non-OSF DOI); no service was contacted for them.

## The contact email

Unpaywall requires it, Crossref and OpenAlex use it to put requests in their
"polite pool". It is sent to those three services only, and never written to
the event log. NCBI E-utilities receives the tool name only.
