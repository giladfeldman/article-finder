# Rate limits and politeness

`find_pdf.py` waits at least 1 second between two requests to the same host,
asks each service at most once per article, and stops as soon as it has a
verified PDF. On HTTP 429 it waits once, if the service's `Retry-After` is 10
seconds or less, then reports the source as `blocked` (rate limited). Semantic
Scholar gets one more pause and retry after a 429, never more.

Some hosts ask for longer pauses, and `find_pdf.py` keeps them:

| Host | Pause | Why |
|---|---|---|
| arxiv.org, export.arxiv.org | 3 s | arXiv API terms: one request every three seconds |
| osf.io | 10 s | robots.txt Crawl-delay |
| openknowledge.worldbank.org | 10 s | robots.txt Crawl-delay |
| www.psycharchives.org | 2 s | robots.txt Crawl-delay |
| any repository landing page | its robots.txt Crawl-delay | read before the first page request |
| api.openaire.eu | at most 60 requests per hour per run | OpenAIRE Graph API terms (no token) |

robots.txt is read by article-finder's own RFC 9309 matcher (the same on every
Python version), once per host per run. A missing robots.txt (any 4xx other than
401, 402, 403, 407, 429 and 451) means the host allows everything. A robots.txt
that is refused (those codes), cannot be fetched (5xx, network error), or is over
500 KiB with no line break in its first 500 KiB counts as unreadable: nothing is
fetched from that host. Only the first 500 KiB is read, and a Crawl-delay above 60
seconds is read as 60.

Each service publishes its own limits, and they change. Check them before
running large batches (the terms read for each route are in `sources.md`):

| Service | Terms and limits | Key or email |
|---|---|---|
| Unpaywall | https://unpaywall.org/products/api | email required |
| Crossref | https://www.crossref.org/documentation/retrieve-metadata/rest-api/ | email in the User-Agent (polite pool) |
| OpenAlex | https://docs.openalex.org/how-to-use-the-api/rate-limits-and-authentication | email (`mailto`); optional free `OPENALEX_API_KEY` |
| Semantic Scholar | https://www.semanticscholar.org/product/api | optional `S2_API_KEY`; without it 429 is common |
| Europe PMC | https://europepmc.org/RestfulWebService | - |
| PMC Cloud | https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/ | - |
| NCBI E-utilities | https://www.ncbi.nlm.nih.gov/home/about/policies/ | at most 3 requests a second; large series off-hours |
| arXiv | https://info.arxiv.org/help/api/tou.html | - |
| CORE | https://core.ac.uk/services/api | `CORE_API_KEY` required |
| DOAJ | https://doaj.org/api/docs | - |
| Zenodo | https://developers.zenodo.org/ | - |
| DataCite | https://support.datacite.org/docs/rate-limit | 500 requests per 5 minutes per IP |
| Figshare | https://docs.figshare.com/ | at most one request a second |
| HAL | https://api.archives-ouvertes.fr/docs | - |
| ERIC | https://eric.ed.gov/?api | - |
| OSTI | https://www.osti.gov/api/v1/docs | - |
| OpenAIRE | https://graph.openaire.eu/docs/apis/terms/ | 60 requests an hour without a token |
| JaLC | https://japanlinkcenter.org/top/doc/JaLC_general_riyoukiyaku.pdf | no mass downloading |
| bioRxiv API | https://api.biorxiv.org/ | - |

For large batches, split them over time and do not run several batches in
parallel against the same services.

Keys go in the environment or in `config.env` in the user config folder (see
the README).
