# Live smoke results, article-finder 1.1

Dated 2026-12-10. One request at a time against the real services, from the owner's laptop network.
Rows marked *re-run* come from a second full run of `find_pdf.py` after the fixes of the same day
(OSF download path, 308 redirects on Python 3.10, DOI/Handle resolver links, robots.txt errors,
unversioned-DOI identity rule); the others are from the first full run (`tmp/smoke-run.log`).
*Route alone* is `run_smoke.py --route-only`: the row's own route asked in order, its first link
downloaded and checked (state / identity verdict). No article text and no links are recorded here.

| DOI | route | expected | status | found_by | size (bytes) | identity | route alone | run |
|---|---|---|---|---|---|---|---|---|
| 10.1371/journal.pmed.0020124 | pmc | found | found | unpaywall | 255629 | ok | - | first |
| PMID:16060722 | pubmed_linkout | found | found | unpaywall | 255629 | ok | - | first |
| 10.31222/osf.io/5qbxe_v1 | osf | found | found_unverified | osf | 116875 | unverified | ok / unverified | re-run |
| 10.31227/osf.io/vtr7k_v1 | osf | found | found_unverified | osf | 5519012 | unverified | ok / unverified | re-run |
| 10.1353/frf.2012.0006 | hal | found | found | hal | 225853 | ok | - | first |
| 10.1016/j.jtbi.2009.10.014 | openaire | found | found | unpaywall | 489499 | ok | - | first |
| 10.1037/emo0000932 | eric | found | found | eric | 648434 | ok | - | first |
| 10.2172/1221590 | osti | found | found | osti | 935800 | ok | - | first |
| 10.1596/26507 | repository_page | found | incomplete | - | - | - | error, 1 browser link | re-run |
| 10.3278/6001820gw | link_out | link_out | incomplete | - | - | - | - | first |
| 10.51094/jxiv.2315 | jalc | found | found | jalc | 1180642 | ok | ok / ok | re-run |
| 10.15036/arerugi.47.954_2 | jalc | link_out | incomplete | - | - | - | skipped, 1 browser link | re-run |
| 10.2139/ssrn.4645688 | link_out | link_out | not_found | - | - | - | - | first |
| 10.3406/crai.2015.94804 | link_out | link_out | incomplete | - | - | - | - | first |
| 10.1101/2024.02.28.582571 | biorxiv | link_out | found_unverified | pmc | 2778187 | unverified | skipped, 1 browser link | re-run |
| 10.6084/m9.figshare.35259871.v1 | figshare | found | found | openalex | 50398 | ok | ok / ok | re-run |
| 10.23668/psycharchives.22796 | psycharchives | found | found | openalex | 350481 | ok | - | first |
| 10.48550/arxiv.1706.03762 | arxiv | found | found | openalex | 2215244 | ok | - | first |

## Notes

- `incomplete` with nothing found means at least one service did not answer. In both runs Semantic
  Scholar answered HTTP 429 to every request (no `S2_API_KEY`), which also leaves `arxiv` and `pmc`
  without their ids; the rows' own routes are judged by the route-alone column.
- 10.31222/osf.io/5qbxe_v1, 10.31227/osf.io/vtr7k_v1: the OSF route now downloads the file
  (`osf.io/download/<id>/`). `unverified` is the identity rule working: the first prints the title and a
  Zenodo DOI but not its own; the second has no extractable text (scanned).
- 10.31227/osf.io/4gn9s was replaced as the sample: its OSF file is a DOCX, not a PDF.
- 10.6084/m9.figshare.12908282.v1 was replaced as the sample: the item holds only a ZIP of data; the
  copy OpenAIRE offered was the related journal article. The new sample is found by OpenAlex first
  (its PDF link is the Figshare API file); the figshare route alone finds the same file.
- 10.1596/26507 (World Bank): the route now resolves `doi.org` -> `hdl.handle.net` -> the Open Knowledge
  page, but on 2026-12-10 openknowledge.worldbank.org refused the TLS handshake from this network
  (curl and Python 3.10/3.14 alike), so its robots.txt could not be read and the route reports `error`
  (retry later) with the page for the browser. Still failing for a network reason, not a code reason.
- 10.15036/arerugi.47.954_2 (J-STAGE): the route resolves the JaLC `doi.org` link to J-STAGE and hands
  it to the browser (`skipped`, link-out); J-STAGE is never fetched. `incomplete` comes from the 429s.
- 10.1101/2024.02.28.582571 (bioRxiv): the bioRxiv route alone gives the browser link as expected. In
  the full run PMC answers first: OpenAlex files this preprint DOI under the published Current Biology
  record, so its PMC id is the journal version's. The identity check sees a different DOI printed on
  page 1 and says `unverified`, which is correct; the `version` label `requested` is not (debt d-b9146a).
- The three link-out rows (SSOAR, SSRN, Persée) were not part of this fix round. In the first run each
  handed its link to the browser (sources marked link-out: SSOAR via `repository_page`; SSRN via
  `link_out`; Persée via `repository_page`, `openaire` and `link_out`) and nothing was fetched from them.

## Final run on the release code (2026-12-10, after the review fixes)

Full `run_smoke.py` run on the staged 1.1.0 tree (all review and cross-model fixes applied). `version` is the
new label: `requested` when the file prints the requested DOI, `unknown` when identity rests on the title only.

| DOI | route | expected | status | found_by | size (bytes) | identity | version | browser links |
|---|---|---|---|---|---|---|---|---|
| 10.1371/journal.pmed.0020124 | pmc | found | found | unpaywall | 255629 | ok | requested | 0 |
| PMID:16060722 | pubmed_linkout | found | found | unpaywall | 255629 | ok | requested | 0 |
| 10.31222/osf.io/5qbxe_v1 | osf | found | found_unverified | osf | 116875 | unverified | unknown | 0 |
| 10.31227/osf.io/vtr7k_v1 | osf | found | found_unverified | osf | 5519012 | unverified | unknown | 0 |
| 10.1353/frf.2012.0006 | hal | found | found | hal | 225853 | ok | requested | 0 |
| 10.1016/j.jtbi.2009.10.014 | openaire | found | found | unpaywall | 489499 | ok | requested | 0 |
| 10.1037/emo0000932 | eric | found | found | eric | 648434 | ok | requested | 0 |
| 10.2172/1221590 | osti | found | found | osti | 935800 | ok | unknown | 0 |
| 10.1596/26507 | repository_page | found | incomplete | - | - | - | - | 1 |
| 10.3278/6001820gw | link_out | link_out | not_found | - | - | - | - | 1 |
| 10.51094/jxiv.2315 | jalc | found | found | jalc | 1180642 | ok | unknown | 0 |
| 10.15036/arerugi.47.954_2 | jalc | link_out | incomplete | - | - | - | - | 1 |
| 10.2139/ssrn.4645688 | link_out | link_out | incomplete | - | - | - | - | 2 |
| 10.3406/crai.2015.94804 | link_out | link_out | not_found | - | - | - | - | 2 |
| 10.1101/2024.02.28.582571 | biorxiv | link_out | found_unverified | pmc | 2778187 | unverified | published | 0 |
| 10.6084/m9.figshare.35259871.v1 | figshare | found | found | openalex | 50398 | ok | unknown | 0 |
| 10.23668/psycharchives.22796 | psycharchives | found | found | openalex | 350481 | ok | requested | 0 |
| 10.48550/arxiv.1706.03762 | arxiv | found | found | openalex | 2215244 | ok | unknown | 0 |

World Bank (10.1596/26507): the site refused the TLS handshake from this network on both runs (debt d-375929).
J-STAGE and SSRN rows are `incomplete` (another service did not answer cleanly in this run; cause not recorded by the runner); their links went to the browser as expected and were not fetched.
