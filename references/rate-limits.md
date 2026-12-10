# Rate limits and politeness

`find_pdf.py` waits at least 1 second between two requests to the same host,
asks each service at most once per article, and stops as soon as it has a
verified PDF. On HTTP 429 it waits once, if the service's `Retry-After` is 10
seconds or less, then reports the source as `blocked` (rate limited).

Each service publishes its own limits, and they change. Check them before
running large batches:

| Service | Terms and limits | Key or email |
|---|---|---|
| Unpaywall | https://unpaywall.org/products/api | email required |
| Crossref | https://www.crossref.org/documentation/retrieve-metadata/rest-api/ | email in the User-Agent (polite pool) |
| OpenAlex | https://docs.openalex.org/how-to-use-the-api/rate-limits-and-authentication | email (`mailto`) |
| Semantic Scholar | https://www.semanticscholar.org/product/api | optional `S2_API_KEY`; without it 429 is common |
| Europe PMC | https://europepmc.org/RestfulWebService | - |
| arXiv | https://info.arxiv.org/help/api/tou.html | - |
| CORE | https://core.ac.uk/services/api | `CORE_API_KEY` required |
| DOAJ | https://doaj.org/api/docs | - |
| Zenodo | https://developers.zenodo.org/ | - |

For large batches, split them over time and do not run several batches in
parallel against the same services.

Keys go in the environment or in `config.env` in the user config folder (see
the README).
