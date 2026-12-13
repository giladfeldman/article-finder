"""Routes added or changed in 1.1, against the local fixture server only.

Each route has its own tests: the answer shapes it reads, what it refuses, and the
state it reports. Hosts whose terms forbid scripts (link-out) are never contacted:
the tests point the policy lists at the fixture server and check that no request
reached it."""
from __future__ import annotations

import json

import pdfgen
import pytest
from conftest import EMAIL, by_source, run_find

DOI = "10.1234/synthetic.0110"
TITLE = "Synthetic evidence about routes added in version one point one"
GOOD = pdfgen.article_pdf(DOI, TITLE)


def s3_listing(*keys: str) -> bytes:
    items = "".join(f"<Contents><Key>{k}</Key><Size>100</Size></Contents>" for k in keys)
    return (f'<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/'
            f'doc/2006-03-01/"><Name>pmc-oa-opendata</Name><KeyCount>{len(keys)}</KeyCount>'
            f"<IsTruncated>false</IsTruncated>{items}</ListBucketResult>").encode()


def xml(net, prefix, body: bytes):
    net.route(prefix, (200, "application/xml", body))


def html(net, prefix, text: str):
    net.route(prefix, (200, "text/html; charset=utf-8", text.encode()))


@pytest.fixture
def local_policy(net, monkeypatch):
    """Point the host lists at the fixture server, by path."""
    import af_policy
    monkeypatch.setattr(af_policy, "LINK_OUT", [("127.0.0.1", "/ssrn_site/", "SSRN", "test: terms")])
    monkeypatch.setattr(af_policy, "PMC_SITES", [("127.0.0.1", "/pmc_site/")])
    monkeypatch.setattr(af_policy, "LANDING_ALLOW", [])
    monkeypatch.setattr(af_policy, "landing_allowed",
                        lambda url: "/repo_site/" in url and af_policy.link_out(url) is None)
    return net


# ── A1. PMC through the PMC Cloud bucket only ──────────────────────────────
def test_pmc_cloud_picks_the_highest_version_pdf(net, home, capsys):
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "ids": {"pmcid": "PMC1234567"}})
    net.pdf("/pmc_cloud/PMC1234567.2/PMC1234567.2.pdf", GOOD)
    xml(net, "/pmc_cloud/", s3_listing("PMC1234567.1/PMC1234567.1.pdf", "PMC1234567.1/PMC1234567.1.xml",
                                       "PMC1234567.2/PMC1234567.2.pdf", "PMC1234567.2/PMC1234567.2.json"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "pmc", doc
    assert doc["attempts"][-1]["url"].endswith("/PMC1234567.2/PMC1234567.2.pdf")
    listing = [h for h in net.hits("/pmc_cloud/") if h["path"] == "/pmc_cloud/"][0]
    assert "list-type=2" in listing["query"] and "prefix=PMC1234567." in listing["query"]
    assert all("/pmc_cloud/" in h["path"] for h in net.requests if "PMC1234567" in h["path"])
    assert net.hits("/ncbi_pmc/") == []


def test_pmc_id_without_a_cloud_pdf_is_not_found_with_a_browser_link(net, home, capsys):
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "ids": {"pmcid": "PMC1234567"}})
    xml(net, "/pmc_cloud/", s3_listing("PMC1234567.1/PMC1234567.1.xml"))
    code, (doc,), _ = run_find([DOI], capsys)
    pmc = by_source(doc)["pmc"]
    assert pmc["state"] == "not_found" and "PMC Cloud" in pmc["reason"], pmc
    assert any(u.endswith("/articles/PMC1234567/") for u in doc["try_in_browser"])
    assert net.hits("/ncbi_pmc/") == []
    assert code == 1


def test_europe_pmc_no_longer_offers_its_render_link(net, home, capsys):
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"doi": DOI, "pmcid": "PMC7654321", "isOpenAccess": "Y", "title": TITLE}]}})
    net.pdf("/pmc_cloud/PMC7654321.1/PMC7654321.1.pdf", GOOD)
    xml(net, "/pmc_cloud/", s3_listing("PMC7654321.1/PMC7654321.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "pmc"
    assert not any("pdf=render" in a["url"] for a in doc["attempts"])


def test_a_pmc_web_link_from_an_aggregator_is_not_fetched_but_its_id_is_used(local_policy, home, capsys):
    net = local_policy
    site_link = net.url("pmc_site", "/articles/PMC2222222/pdf/")
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": site_link}]})
    net.pdf("/pmc_cloud/PMC2222222.3/PMC2222222.3.pdf", GOOD)
    xml(net, "/pmc_cloud/", s3_listing("PMC2222222.3/PMC2222222.3.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/pmc_site/") == []
    assert code == 0 and doc["source"] == "pmc"
    assert by_source(doc)["unpaywall"]["state"] == "skipped" and by_source(doc)["unpaywall"]["link_out"]


# ── A2. Semantic Scholar ───────────────────────────────────────────────────
def test_semantic_scholar_doi_org_link_is_not_taken_as_a_pdf(net, home, capsys):
    net.json(f"/semantic_scholar/paper/DOI:{DOI}", {"paperId": "p1", "title": TITLE, "externalIds": {},
                                                    "openAccessPdf": {"url": f"https://doi.org/{DOI}"}})
    code, (doc,), _ = run_find([DOI], capsys)
    s2 = by_source(doc)["semantic_scholar"]
    assert s2["state"] == "not_found" and "landing" in s2["reason"], s2
    assert doc["attempts"] == []
    assert code == 1


@pytest.mark.parametrize("retry_after", ["0", "999"])
def test_semantic_scholar_429_backs_off_once_then_reports_blocked(net, home, capsys, monkeypatch, retry_after):
    import af_sources
    monkeypatch.setattr(af_sources, "S2_BACKOFF", 0.0)
    net.route("/semantic_scholar/", (429, "application/json", b"{}", {"Retry-After": retry_after}))
    code, (doc,), _ = run_find([DOI], capsys)
    s2 = by_source(doc)["semantic_scholar"]
    assert s2["state"] == "blocked" and "S2_API_KEY" in s2["reason"], s2
    assert len(net.hits("/semantic_scholar/")) == 2
    assert code == 3


# ── A3. OpenAlex key, and title search on Crossref ─────────────────────────
def test_openalex_key_is_sent_when_set_and_never_logged(net, home, capsys, monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-test-key-123")
    run_find([DOI], capsys)
    assert "api_key=oa-test-key-123" in net.hits("/openalex/works/")[0]["query"]
    log = (home["config"] / "events.jsonl").read_text(encoding="utf-8")
    assert "oa-test-key-123" not in log


def test_title_search_uses_openalex_only_with_a_key(net, home, capsys, monkeypatch):
    import search_title
    net.json("/crossref/works", {"message": {"items": [
        {"DOI": DOI, "title": [TITLE], "issued": {"date-parts": [[2020]]}}]}})
    code = search_title.main([TITLE])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and net.hits("/openalex/") == []
    assert any("OPENALEX_API_KEY" in n for n in out["notes"])
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-test-key-123")
    search_title.main([TITLE])
    capsys.readouterr()
    assert "api_key=oa-test-key-123" in net.hits("/openalex/")[0]["query"]


# ── A4. OSF: every provider prefix and versioned ids ───────────────────────
@pytest.mark.parametrize("odoi,served", [
    ("10.31222/osf.io/5qbxe_v1", "/osf/download/5qbxe_v1/"),   # MetaArXiv, versioned id
    ("10.31227/osf.io/vtr7k_v1", "/osf/download/vtr7k_v1/"),   # INA-Rxiv (retired provider)
    ("10.31231/osf.io/k5db6", "/osf/download/k5db6/"),         # MindRxiv
    ("10.31234/osf.io/abc12_v2", "/osf/download/abc12_v2/"),   # PsyArXiv, versioned id
])
def test_osf_accepts_every_provider_prefix(net, home, capsys, odoi, served):
    # Live 2026-12-10: osf.io/<id>_v1/download answers 200 with the HTML app page, while
    # osf.io/download/<id>_v1/ redirects to the file; the old form is served as HTML here.
    slug = odoi.rsplit("/", 1)[1]
    html(net, f"/osf/{slug}/download", "<!doctype html><html><body>OSF</body></html>")
    net.pdf(served, pdfgen.article_pdf(odoi, TITLE))
    code, (doc,), _ = run_find([odoi], capsys)
    assert code == 0 and doc["source"] == "osf", by_source(doc)["osf"]


# ── B5. preprint hop ───────────────────────────────────────────────────────
PRE = "10.31234/osf.io/pre12"


def test_preprint_hop_finds_the_preprint_and_says_so(net, home, capsys):
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": PRE.upper(), "asserted-by": "subject"}]}}})
    net.pdf("/osf/download/pre12/", pdfgen.article_pdf(PRE, TITLE))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found", doc["notes"]
    assert doc["version"] == "preprint" and doc["version_doi"] == PRE
    assert doc["doi"] == DOI and doc["source"] == "preprint:osf"
    assert any("PREPRINT" in n for n in doc["notes"])
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    assert PRE in index and index[PRE]["version_of"] == DOI and DOI not in index


def test_a_normal_find_is_labelled_as_the_requested_version(net, home, capsys):
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/g.pdf")}]})
    net.pdf("/arxiv/g.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == "requested" and "version_doi" not in doc


def test_preprint_hop_through_the_biorxiv_mapping(net, home, capsys):
    bdoi = "10.1101/2024.01.01.123456"
    net.json(f"/biorxiv_api/pubs/biorxiv/{DOI}", {"messages": [{"status": "ok"}], "collection": [
        {"biorxiv_doi": bdoi, "published_doi": DOI}]})
    net.json(f"/biorxiv_api/details/biorxiv/{bdoi}", {"messages": [{"status": "ok"}], "collection": [
        {"doi": bdoi, "version": "1", "title": TITLE}, {"doi": bdoi, "version": "3", "title": TITLE}]})
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["preprint_hop"]["state"] == "ok", by_source(doc)["preprint_hop"]
    assert net.url("biorxiv_site", f"/content/{bdoi}v3") in doc["try_in_browser"]
    assert net.hits("/biorxiv_site/") == []
    assert code == 1 and doc["status"] == "not_found"


# ── B6. bioRxiv / medRxiv: metadata yes, PDF link-out ──────────────────────
def test_biorxiv_doi_is_link_out_never_fetched(net, home, capsys):
    bdoi = "10.1101/2024.02.28.582571"
    net.json(f"/biorxiv_api/details/biorxiv/{bdoi}", {"messages": [{"status": "no posts found"}],
                                                      "collection": []})
    net.json(f"/biorxiv_api/details/medrxiv/{bdoi}", {"messages": [{"status": "ok"}], "collection": [
        {"doi": bdoi, "version": "2", "title": TITLE, "server": "medRxiv"}]})
    code, (doc,), _ = run_find([bdoi], capsys)
    rep = by_source(doc)["biorxiv"]
    assert rep["state"] == "skipped" and rep["link_out"], rep
    assert doc["try_in_browser"] == [net.url("medrxiv_site", f"/content/{bdoi}v2")]
    assert net.hits("/medrxiv_site/") == [] and net.hits("/biorxiv_site/") == []
    assert code == 1


# ── B7. HAL ────────────────────────────────────────────────────────────────
def test_hal_main_file_by_doi(net, home, capsys):
    net.json("/hal/search/", {"response": {"numFound": 2, "docs": [
        {"doiId_s": "10.9999/other", "fileMain_s": net.url("hal", "/wrong/document")},
        {"doiId_s": DOI.upper(), "fileMain_s": net.url("hal", "/hal-01/document"), "title_s": [TITLE]}]}})
    net.pdf("/hal/hal-01/document", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "hal"
    assert net.hits("/hal/wrong/") == []
    assert 'doiId_s:"' in net.hits("/hal/search/")[0]["query"]


# ── B8. OpenAIRE ───────────────────────────────────────────────────────────
def test_openaire_open_instance_file(net, home, capsys):
    net.json("/openaire/researchProducts", {"header": {"numFound": 1}, "results": [{
        "pids": [{"scheme": "doi", "value": DOI}], "instances": [
            {"accessRight": {"label": "CLOSED"}, "urls": [net.url("openaire", "/closed.pdf")]},
            {"accessRight": {"label": "OPEN"}, "urls": [f"https://doi.org/{DOI}",
                                                        net.url("openaire", "/open.pdf")]}]}]})
    net.pdf("/openaire/open.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "openaire"
    assert net.hits("/openaire/closed") == []


def test_openaire_hourly_allowance_is_kept_per_run(net, home, capsys, tmp_path, monkeypatch):
    import af_sources
    monkeypatch.setattr(af_sources, "OPENAIRE_PER_HOUR", 1)
    batch = tmp_path / "b.txt"
    batch.write_text("10.1234/one.1\n10.1234/two.2\n", encoding="utf-8")
    code, docs, _ = run_find(["--batch", str(batch)], capsys)
    second = by_source(docs[1])["openaire"]
    assert second["state"] == "skipped" and "per hour" in second["reason"], second
    assert len(net.hits("/openaire/")) == 1


# ── B9. DataCite ───────────────────────────────────────────────────────────
def test_datacite_content_url_for_a_doi_crossref_does_not_know(net, home, capsys):
    ddoi = "10.5555/datacite.0001"
    net.json(f"/datacite/dois/{ddoi}", {"data": {"attributes": {
        "titles": [{"title": TITLE}], "url": "https://repository.example/landing",
        "contentUrl": [net.url("datacite", "/files/paper.pdf")]}}})
    net.pdf("/datacite/files/paper.pdf", pdfgen.article_pdf(ddoi, TITLE))
    code, (doc,), _ = run_find([ddoi], capsys)
    assert code == 0 and doc["source"] == "datacite"


def test_datacite_not_asked_for_a_crossref_doi(net, home, capsys):
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": []}})
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/datacite/") == [] and by_source(doc)["datacite"]["applicable"] is False


# ── B10. Figshare and PsychArchives ────────────────────────────────────────
def test_figshare_doi_uses_the_api_file_list(net, home, capsys):
    fdoi = "10.6084/m9.figshare.123456.v2"
    net.json("/figshare/articles/123456", {"title": TITLE, "files": [
        {"name": "data.csv", "download_url": net.url("figshare", "/dl/1")},
        {"name": "paper.pdf", "download_url": net.url("figshare", "/dl/2")}]})
    net.pdf("/figshare/dl/2", pdfgen.article_pdf(fdoi, TITLE))
    code, (doc,), _ = run_find([fdoi], capsys)
    assert code == 0 and doc["source"] == "figshare"
    assert net.hits("/figshare/dl/1") == []


def test_psycharchives_landing_page_pdf(local_policy, home, capsys):
    net = local_policy
    pdoi = "10.23668/psycharchives.4567"
    net.json(f"/datacite/dois/{pdoi}", {"data": {"attributes": {
        "titles": [{"title": TITLE}], "url": net.url("repo_site", "/item/abc")}}})
    html(net, "/repo_site/item/abc", '<html><head><meta name="citation_pdf_url" '
                                     'content="/repo_site/bitstream/abc/paper.pdf"></head></html>')
    net.pdf("/repo_site/bitstream/abc/paper.pdf", pdfgen.article_pdf(pdoi, TITLE))
    code, (doc,), _ = run_find([pdoi], capsys)
    assert code == 0 and doc["source"] == "psycharchives", by_source(doc)["psycharchives"]
    assert net.hits("/robots.txt")


def test_landing_page_disallowed_by_robots_is_handed_to_the_browser(local_policy, home, capsys):
    net = local_policy
    pdoi = "10.23668/psycharchives.4568"
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nDisallow: /repo_site/\n"))
    net.json(f"/datacite/dois/{pdoi}", {"data": {"attributes": {
        "titles": [{"title": TITLE}], "url": net.url("repo_site", "/item/def")}}})
    code, (doc,), _ = run_find([pdoi], capsys)
    assert net.hits("/repo_site/") == []
    assert net.url("repo_site", "/item/def") in doc["try_in_browser"]
    assert code == 1


# ── B11. Europe PMC preprint records ───────────────────────────────────────
def test_europe_pmc_preprint_record_link_is_tried(net, home, capsys):
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"doi": DOI, "source": "PPR", "id": "PPR123", "title": TITLE, "fullTextUrlList": {"fullTextUrl": [
            {"documentStyle": "pdf", "availabilityCode": "OA", "url": net.url("europe_pmc_api", "/f.pdf")}]}}]}})
    net.pdf("/europe_pmc_api/f.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "europe_pmc"


# ── B12. PubMed LinkOut ────────────────────────────────────────────────────
def test_pubmed_linkout_free_pdf_for_a_pmid(net, home, capsys):
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"pmid": "16060722", "doi": DOI, "title": TITLE}]}})
    net.json("/eutils/elink.fcgi", {"linksets": [{"idurllist": [{"id": "16060722", "objurls": [
        {"url": {"value": net.url("eutils", "/paid.pdf")}, "attributes": ["subscription/membership/fee required"]},
        {"url": {"value": net.url("eutils", "/free.pdf")}, "attributes": ["free resource", "full-text PDF"]}]}]}]})
    net.pdf("/eutils/free.pdf", GOOD)
    code, (doc,), _ = run_find(["PMID:16060722"], capsys)
    assert code == 0 and doc["source"] == "pubmed_linkout", by_source(doc)["pubmed_linkout"]
    q = net.hits("/eutils/elink.fcgi")[0]["query"]
    assert "cmd=llinks" in q and "id=16060722" in q and "tool=article-finder" in q and EMAIL not in q
    assert net.hits("/eutils/paid") == []


# ── B13. ERIC ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("auth,found", [(1, True), (0, False)])
def test_eric_full_text_by_doi(net, home, capsys, auth, found):
    net.json("/eric/", {"response": {"numFound": 1, "docs": [
        {"id": "ED123456", "title": TITLE, "url": f"https://doi.org/{DOI}", "e_fulltextauth": auth}]}})
    net.pdf("/eric_files/fulltext/ED123456.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert (doc["source"] == "eric") is found, by_source(doc)["eric"]
    assert 'url:"' in net.hits("/eric/")[0]["query"]


# ── B14. OSTI ──────────────────────────────────────────────────────────────
def test_osti_full_text_link_for_the_matching_record(net, home, capsys):
    net.json("/osti/records", [
        {"doi": "10.9999/other", "links": [{"rel": "fulltext", "href": net.url("osti", "/purl/1")}]},
        {"doi": f"https://doi.org/{DOI}", "title": TITLE,
         "links": [{"rel": "citation", "href": net.url("osti", "/biblio/2")},
                   {"rel": "fulltext", "href": net.url("osti", "/purl/2")}]}])
    net.pdf("/osti/purl/2", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "osti"
    assert net.hits("/osti/purl/1") == [] and net.hits("/osti/biblio/") == []


# ── B15. landing pages of allow-listed repositories (from OpenAlex) ────────
def openalex_landing(net, url):
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": [
        {"landing_page_url": url, "pdf_url": None, "is_oa": False}]})


def test_allow_listed_repository_landing_page_is_followed(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("repo_site", "/handle/1"))
    html(net, "/repo_site/handle/1", f'<meta content="{net.url("repo_site", "/file/1.pdf")}" '
                                     'name="citation_pdf_url">')
    net.pdf("/repo_site/file/1.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page", by_source(doc)["repository_page"]


def test_landing_page_on_an_unlisted_host_is_not_fetched(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("publisher_site", "/article/1"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/publisher_site/") == []
    assert "try_in_browser" not in doc


def test_landing_page_on_a_link_out_host_goes_to_the_browser(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("ssrn_site", "/abstract=1"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/ssrn_site/") == []
    assert doc["try_in_browser"] == [net.url("ssrn_site", "/abstract=1")]
    assert code == 1


# ── B16. JaLC ──────────────────────────────────────────────────────────────
def test_jalc_asked_only_for_dois_crossref_and_datacite_do_not_know(local_policy, home, capsys):
    net = local_policy
    jdoi = "10.51094/jxiv.2315"
    net.json("/jalc/dois/", {"status": "OK", "data": {"doi": jdoi, "url": net.url("repo_site", "/jxiv/1"),
                                                      "title_list": [{"lang": "en", "title": TITLE}]}})
    html(net, "/repo_site/jxiv/1", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/j.pdf")}">')
    net.pdf("/repo_site/j.pdf", pdfgen.article_pdf(jdoi, TITLE))
    code, (doc,), _ = run_find([jdoi], capsys)
    assert code == 0 and doc["source"] == "jalc", by_source(doc)["jalc"]
    assert "%252F" in net.requests[[r["path"].startswith("/jalc/") for r in net.requests].index(True)]["path"] \
        or "%2F" in net.hits("/jalc/")[0]["path"]

    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": []}})
    run_find([DOI], capsys)
    assert len(net.hits("/jalc/")) == 1


def test_jalc_j_stage_landing_is_link_out(local_policy, home, capsys):
    net = local_policy
    jdoi = "10.15036/arerugi.47.954_2"
    net.json("/jalc/dois/", {"status": "OK", "data": {"doi": jdoi, "url": net.url("ssrn_site", "/jstage/1"),
                                                      "title_list": [{"lang": "ja", "title": TITLE}]}})
    code, (doc,), _ = run_find([jdoi], capsys)
    assert net.hits("/ssrn_site/") == []
    assert net.url("ssrn_site", "/jstage/1") in doc["try_in_browser"]
    assert code == 1


# ── B17. link-out list ─────────────────────────────────────────────────────
@pytest.mark.parametrize("ldoi", ["10.2139/ssrn.4132426", "10.3406/crai.2015.94804", "10.4000/books.pul.11277",
                                  "10.36227/techrxiv.123", "10.5089/9781484300000.001"])
def test_link_out_dois_are_handed_to_the_browser_not_fetched(net, home, capsys, ldoi):
    code, (doc,), _ = run_find([ldoi], capsys)
    rep = by_source(doc)["link_out"]
    assert rep["state"] == "skipped" and rep["link_out"], rep
    assert doc["try_in_browser"] == [net.url("doi", f"/{ldoi}")]
    assert net.hits("/doi/") == []
    assert code == 1 and doc["status"] == "not_found"


def test_an_aggregator_link_to_a_link_out_host_is_never_fetched(local_policy, home, capsys):
    net = local_policy
    blocked = net.url("ssrn_site", "/Delivery.cfm?abstractid=1")
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": blocked}]})
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/ssrn_site/") == []
    assert doc["try_in_browser"] == [blocked]
    assert code == 1


def test_dry_run_lists_link_out_links_for_the_browser_not_as_candidates(local_policy, home, capsys):
    net = local_policy
    blocked = net.url("ssrn_site", "/x.pdf")
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": blocked}]})
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    assert "candidates" not in doc and doc["try_in_browser"] == [blocked]
    assert code == 1


# ── pacing from terms and robots.txt ───────────────────────────────────────
def test_terms_based_pause_per_host():
    import af_http
    waits = []
    client = af_http.HttpClient(EMAIL, sleep=waits.append, min_interval=0)
    client._pace("arxiv.org")
    client._pace("arxiv.org")
    assert waits and waits[0] > 2.5


def test_robots_crawl_delay_slows_that_host(net, home):
    import af_http
    import af_policy
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nCrawl-delay: 7\nDisallow: /private/\n"))
    client = af_http.HttpClient(EMAIL, min_interval=0)
    robots = af_policy.Robots(client)
    assert robots.check(net.url("x", "/item/1"))[0] is True
    assert robots.check(net.url("private", "/../private/2").replace("/private/../", "/"))[0] is False
    assert client.interval_for("127.0.0.1") == 7.0


@pytest.mark.parametrize("status,allowed", [(404, True), (403, False), (500, False)])
def test_robots_missing_allows_unreadable_refuses(net, home, status, allowed):
    import af_http
    import af_policy
    net.route("/robots.txt", (status, "text/plain", b"no"))
    robots = af_policy.Robots(af_http.HttpClient(EMAIL, min_interval=0))
    assert robots.check(net.url("x", "/item/1"))[0] is allowed


# ── a service answer without its expected field is an error ────────────────
@pytest.mark.parametrize("service,path,doi", [
    ("hal", "/hal/search/", DOI),
    ("eric", "/eric/", DOI),
    ("openaire", "/openaire/researchProducts", DOI),
    ("datacite", "/datacite/dois/", "10.5555/datacite.0002"),
])
def test_new_services_answer_without_expected_field_is_error(net, home, capsys, service, path, doi):
    net.json(path, {})
    code, (doc,), _ = run_find([doi], capsys)
    state = by_source(doc)[service]
    assert state["state"] == "error" and "unexpected answer shape" in state["reason"], state
    assert code == 3


def test_a_redirect_into_a_link_out_site_is_not_followed(local_policy, home, capsys):
    net = local_policy
    target = net.url("ssrn_site", "/Delivery.cfm?abstractid=2")
    net.route("/arxiv/r.pdf", (302, "text/html", b"", {"Location": target}))
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/r.pdf")}]})
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/ssrn_site/") == []
    assert "do not allow scripts" in doc["attempts"][0]["reason"] or "terms" in doc["attempts"][0]["reason"]
    assert net.url("arxiv", "/r.pdf") in doc["try_in_browser"]


def test_unpaywall_repository_landing_page_is_used(local_policy, home, capsys):
    net = local_policy
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": None,
                                                     "url_for_landing_page": net.url("repo_site", "/h/9")}]})
    html(net, "/repo_site/h/9", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/f9.pdf")}">')
    net.pdf("/repo_site/f9.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page"


# ── Live smoke 2026-12-10: redirects and resolver links ─────────────────────
def test_a_308_redirect_is_followed(net, home, capsys):
    # osf.io/download/<id> answers 308 (to the same path with a slash); Python 3.10's
    # urllib follows only 301-303 and 307, so the file was never reached there.
    net.route("/arxiv/old.pdf", (308, "text/html", b"", {"Location": net.url("arxiv", "/new.pdf")}))
    net.pdf("/arxiv/new.pdf", GOOD)
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/old.pdf")}]})
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "unpaywall", doc["attempts"]


def handle_api(net, service, handle, target):
    net.json(f"/{service}/api/handles/{handle}", {"responseCode": 1, "handle": handle, "values": [
        {"index": 1, "type": "URL", "data": {"format": "string", "value": target}}]})


def test_doi_org_and_handle_landing_links_are_resolved_through_the_handle_api(local_policy, home, capsys):
    # OpenAlex and Unpaywall give https://doi.org/<doi> as the landing page; World Bank
    # DOIs resolve to a hdl.handle.net link, which resolves to the repository page.
    net = local_policy
    openalex_landing(net, net.url("doi", f"/{DOI}"))
    handle_api(net, "doi", DOI, net.url("handle", "/10986/1"))
    handle_api(net, "handle", "10986/1", net.url("repo_site", "/handle/10986/1"))
    html(net, "/repo_site/handle/10986/1", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/b.pdf")}">')
    net.pdf("/repo_site/b.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page", by_source(doc)["repository_page"]
    # the resolver's REST API is asked; the DOI link itself (a redirect) is never fetched
    assert [h["path"] for h in net.hits("/doi/")] == [f"/doi/api/handles/{DOI}"]


def test_unresolvable_doi_link_leaves_repository_page_not_found(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("doi", f"/{DOI}"))
    handle_api(net, "doi", DOI, net.url("publisher_site", "/article/1"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["repository_page"]["state"] == "not_found"
    assert net.hits("/publisher_site/") == []


def test_jalc_doi_org_landing_is_resolved_to_jxiv(local_policy, home, capsys):
    # Live 2026-12-10: JaLC's "url" is https://doi.org/<doi>, not the Jxiv page.
    net = local_policy
    jdoi = "10.51094/jxiv.2315"
    net.json("/jalc/dois/", {"status": "OK", "data": {"doi": jdoi, "url": net.url("doi", f"/{jdoi}"),
                                                      "title_list": [{"lang": "en", "title": TITLE}]}})
    handle_api(net, "doi", jdoi, net.url("repo_site", "/jxiv/2315/"))
    html(net, "/repo_site/jxiv/2315/", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/j.pdf")}">')
    net.pdf("/repo_site/j.pdf", pdfgen.article_pdf(jdoi, TITLE))
    code, (doc,), _ = run_find([jdoi], capsys)
    assert code == 0 and doc["source"] == "jalc", by_source(doc)["jalc"]


def test_jalc_doi_org_landing_resolving_to_j_stage_goes_to_the_browser(local_policy, home, capsys):
    net = local_policy
    jdoi = "10.15036/arerugi.47.954_2"
    net.json("/jalc/dois/", {"status": "OK", "data": {"doi": jdoi, "url": net.url("doi", f"/{jdoi}"),
                                                      "title_list": [{"lang": "ja", "title": TITLE}]}})
    handle_api(net, "doi", jdoi, net.url("ssrn_site", "/jstage/1"))
    code, (doc,), _ = run_find([jdoi], capsys)
    assert net.hits("/ssrn_site/") == []
    assert by_source(doc)["jalc"]["state"] == "skipped" and by_source(doc)["jalc"].get("link_out")
    assert net.url("ssrn_site", "/jstage/1") in doc["try_in_browser"]


@pytest.mark.parametrize("status,state", [(403, "skipped"), (500, "error")])
def test_robots_txt_unreachable_is_an_error_not_a_terms_link_out(local_policy, home, capsys, status, state):
    # Live 2026-12-10: openknowledge.worldbank.org refused the TLS handshake for its
    # robots.txt. A robots.txt that refuses this script (403) is a terms answer (link-out);
    # one that cannot be fetched (network or server error) is an error: the search is
    # incomplete and may be retried, not settled as "the site does not allow scripts".
    net = local_policy
    pdoi = "10.23668/psycharchives.4569"
    net.route("/robots.txt", (status, "text/plain", b"no"))
    net.json(f"/datacite/dois/{pdoi}", {"data": {"attributes": {
        "titles": [{"title": TITLE}], "url": net.url("repo_site", "/item/ghi")}}})
    code, (doc,), _ = run_find([pdoi], capsys)
    rep = by_source(doc)["psycharchives"]
    assert net.hits("/repo_site/") == []
    assert rep["state"] == state, rep
    assert bool(rep.get("link_out")) is (state == "skipped")
    assert net.url("repo_site", "/item/ghi") in doc["try_in_browser"]


def test_repository_page_keeps_the_robots_error_state(local_policy, home, capsys):
    net = local_policy
    net.route("/robots.txt", (500, "text/plain", b"no"))
    openalex_landing(net, net.url("repo_site", "/handle/2"))
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)["repository_page"]
    assert rep["state"] == "error" and not rep.get("link_out"), rep
    assert net.hits("/repo_site/") == []
    assert code == 3


@pytest.mark.parametrize("vdoi,printed,served", [
    ("10.31234/osf.io/abc12_v2", "10.31234/osf.io/abc12", "/osf/download/abc12_v2/"),
    ("10.6084/m9.figshare.777.v1", "10.6084/m9.figshare.777", None),
])
def test_a_versioned_doi_whose_file_prints_the_unversioned_doi_is_not_a_wrong_article(
        net, home, capsys, vdoi, printed, served):
    # Live 2026-12-10: a Figshare-hosted PDF printed 10.6084/m9.figshare.12908282 for the
    # requested .v1 DOI. The unversioned DOI names the same work (its latest version), so
    # the file is not another article; which version it is stays unproven: unverified.
    pdf = pdfgen.article_pdf(printed, "Some other words entirely for this synthetic file")
    if served:
        net.pdf(served, pdf)
    else:
        net.json("/figshare/articles/777", {"title": "", "files": [
            {"name": "a.pdf", "download_url": net.url("figshare_dl", "/a.pdf")}]})
        net.pdf("/figshare_dl/a.pdf", pdf)
    code, (doc,), _ = run_find([vdoi], capsys)
    assert doc["identity"]["verdict"] == "unverified", doc.get("identity") or doc["attempts"]
    assert "unversioned" in doc["identity"]["detail"]
    assert code == 0


def test_semantic_scholar_doi_org_link_is_resolved_by_repository_page(local_policy, home, capsys):
    # route survey 2026-12-10: for 10.1596/26507 the only lead was S2's doi.org link
    net = local_policy
    net.json(f"/semantic_scholar/paper/DOI:{DOI}", {"paperId": "p1", "title": TITLE, "externalIds": {},
                                                    "openAccessPdf": {"url": net.url("doi", f"/{DOI}")}})
    handle_api(net, "doi", DOI, net.url("repo_site", "/handle/3"))
    html(net, "/repo_site/handle/3", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/c.pdf")}">')
    net.pdf("/repo_site/c.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page", by_source(doc)["repository_page"]


# ── afp-review 2026-12-10 findings 3 and 4: every landing hop and PDF path checked ──
def _landing_route(net, route: str, landing: str) -> str:
    """Set up one route that reads `landing` through _landing_pdf; return the DOI."""
    if route == "repository_page":
        openalex_landing(net, landing)
        return DOI
    if route == "pubmed_linkout":
        net.json("/europe_pmc_api/search", {"resultList": {"result": [
            {"pmid": "16060722", "doi": DOI, "title": TITLE}]}})
        net.json("/eutils/elink.fcgi", {"linksets": [{"idurllist": [{"id": "16060722", "objurls": [
            {"url": {"value": landing}, "attributes": ["free resource"]}]}]}]})
        return DOI
    if route == "psycharchives":
        pdoi = "10.23668/psycharchives.4570"
        net.json(f"/datacite/dois/{pdoi}", {"data": {"attributes": {"titles": [{"title": TITLE}], "url": landing}}})
        return pdoi
    jdoi = "10.51094/jxiv.2316"
    net.json("/jalc/dois/", {"status": "OK", "data": {"doi": jdoi, "url": landing,
                                                      "title_list": [{"lang": "en", "title": TITLE}]}})
    return jdoi


LANDING_ROUTES = ["repository_page", "pubmed_linkout", "psycharchives", "jalc"]


@pytest.mark.parametrize("route", LANDING_ROUTES)
def test_landing_redirect_to_an_unlisted_host_is_not_followed(local_policy, home, capsys, route):
    net = local_policy
    landing = net.url("repo_site", "/handle/7")
    net.route("/repo_site/handle/7", (302, "text/html", b"", {"Location": net.url("publisher_site", "/p7")}))
    html(net, "/publisher_site/p7", f'<meta name="citation_pdf_url" content="{net.url("publisher_site", "/p7.pdf")}">')
    net.pdf("/publisher_site/p7.pdf", GOOD)
    doi = _landing_route(net, route, landing)
    code, (doc,), _ = run_find([doi], capsys)
    assert net.hits("/publisher_site/") == [], [h["path"] for h in net.requests]
    assert landing in doc.get("try_in_browser", []), doc["sources"]
    assert code == 1


@pytest.mark.parametrize("route", LANDING_ROUTES)
def test_landing_redirect_to_a_robots_disallowed_path_is_not_followed(local_policy, home, capsys, route):
    net = local_policy
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nDisallow: /repo_site/private/\n"))
    landing = net.url("repo_site", "/handle/8")
    net.route("/repo_site/handle/8", (302, "text/html", b"", {"Location": net.url("repo_site", "/private/8")}))
    html(net, "/repo_site/private/8", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/p8.pdf")}">')
    net.pdf("/repo_site/p8.pdf", GOOD)
    doi = _landing_route(net, route, landing)
    code, (doc,), _ = run_find([doi], capsys)
    assert net.hits("/repo_site/private/") == []
    assert landing in doc.get("try_in_browser", [])
    assert code == 1


def test_handle_api_redirect_away_from_the_resolver_api_is_not_followed(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("doi", f"/{DOI}"))
    net.route(f"/doi/api/handles/{DOI}", (302, "text/html", b"", {"Location": net.url("publisher_site", "/api")}))
    net.json("/publisher_site/api", {"responseCode": 1, "values": [
        {"type": "URL", "data": {"value": net.url("repo_site", "/handle/x")}}]})
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/publisher_site/") == []


@pytest.mark.parametrize("route", LANDING_ROUTES)
def test_citation_pdf_url_disallowed_by_robots_is_not_fetched(local_policy, home, capsys, route):
    net = local_policy
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nDisallow: /repo_site/files/\n"))
    landing = net.url("repo_site", "/handle/9")
    pdf = net.url("repo_site", "/files/9.pdf")
    html(net, "/repo_site/handle/9", f'<meta name="citation_pdf_url" content="{pdf}">')
    net.pdf("/repo_site/files/9.pdf", GOOD)
    doi = _landing_route(net, route, landing)
    code, (doc,), _ = run_find([doi], capsys)
    assert net.hits("/repo_site/files/") == []
    assert pdf in doc.get("try_in_browser", [])
    assert code == 1


def test_landing_pdf_redirect_into_a_robots_disallowed_path_is_not_followed(local_policy, home, capsys):
    net = local_policy
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nDisallow: /repo_site/files/\n"))
    openalex_landing(net, net.url("repo_site", "/handle/10"))
    html(net, "/repo_site/handle/10", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/f10.pdf")}">')
    net.route("/repo_site/f10.pdf", (302, "text/html", b"", {"Location": net.url("repo_site", "/files/10.pdf")}))
    net.pdf("/repo_site/files/10.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/repo_site/files/") == []
    assert code != 0


# ── afp-review 2026-12-10 finding 9: the version label says what was found ──
def test_osf_unversioned_fallback_is_labelled_latest_not_requested(net, home, capsys):
    vdoi = "10.31234/osf.io/abc12_v2"
    # only the unversioned id serves a file; it prints neither DOI (title evidence only)
    net.pdf("/osf/download/abc12/", pdfgen.article_pdf(None, TITLE))
    net.json(f"/crossref/works/{vdoi}", {"message": {"title": [TITLE], "link": []}})
    code, (doc,), _ = run_find([vdoi], capsys)
    assert code == 0 and doc["attempts"][-1]["url"].endswith("/osf/download/abc12/"), doc["attempts"]
    assert doc["version"] == "latest", doc.get("version")
    # the label is kept in the index, so a cache hit says the same
    code, (again,), _ = run_find([vdoi], capsys)
    assert again["source"] == "repository" and again["version"] == "latest"


def test_figshare_versioned_doi_from_the_latest_item_is_labelled_latest(net, home, capsys):
    fdoi = "10.6084/m9.figshare.778.v1"
    net.json("/figshare/articles/778", {"title": TITLE, "files": [
        {"name": "a.pdf", "download_url": net.url("figshare_dl", "/b.pdf")}]})
    net.pdf("/figshare_dl/b.pdf", pdfgen.article_pdf(None, TITLE))
    code, (doc,), _ = run_find([fdoi], capsys)
    assert code == 0 and doc["version"] == "latest", doc.get("version")


def test_versioned_doi_printed_exactly_stays_requested(net, home, capsys):
    # control: the fallback file prints the exact versioned DOI, so it is the requested version
    fdoi = "10.6084/m9.figshare.779.v2"
    net.json("/figshare/articles/779", {"title": TITLE, "files": [
        {"name": "a.pdf", "download_url": net.url("figshare_dl", "/c.pdf")}]})
    net.pdf("/figshare_dl/c.pdf", pdfgen.article_pdf(fdoi, TITLE))
    code, (doc,), _ = run_find([fdoi], capsys)
    assert code == 0 and doc["version"] == "requested"


def test_openalex_merged_record_journal_copy_is_labelled_published(net, home, capsys):
    # tests/live smoke 2026-12-10: the bioRxiv DOI 10.1101/2024.02.28.582571 is merged in
    # OpenAlex with the journal article 10.1016/j.cub.2024.07.036; its PMC copy is the
    # journal version and was labelled "requested".
    pre, journal = "10.1101/2024.02.28.582571", "10.1016/j.cub.2024.07.036"
    net.json("/openalex/works/", {"id": "W9", "doi": f"https://doi.org/{journal}", "type": "article",
                                  "primary_location": {"source": {"type": "journal"},
                                                       "version": "publishedVersion"},
                                  "title": TITLE, "ids": {"pmcid": "PMC7654321"}})
    net.pdf("/pmc_cloud/PMC7654321.1/PMC7654321.1.pdf", pdfgen.article_pdf(journal, TITLE))
    xml(net, "/pmc_cloud/", s3_listing("PMC7654321.1/PMC7654321.1.pdf"))
    code, (doc,), _ = run_find([pre], capsys)
    assert code == 0 and doc["source"] == "pmc", doc["sources"]
    assert doc["version"] == "published" and doc["version_doi"] == journal, doc
    code, (again,), _ = run_find([pre], capsys)
    assert again["version"] == "published" and again["version_doi"] == journal


def test_openalex_record_for_the_requested_doi_stays_requested(net, home, capsys):
    net.json("/openalex/works/", {"id": "W9", "doi": f"https://doi.org/{DOI}", "type": "article",
                                  "title": TITLE, "ids": {"pmcid": "PMC7654322"}})
    net.pdf("/pmc_cloud/PMC7654322.1/PMC7654322.1.pdf", GOOD)
    xml(net, "/pmc_cloud/", s3_listing("PMC7654322.1/PMC7654322.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == "requested"


def test_openalex_merged_record_preprint_copy_is_labelled_preprint(net, home, capsys):
    # the reverse merge: the journal DOI asked for, OpenAlex's record is the preprint
    pre = "10.1101/2024.03.01.000001"
    net.json("/openalex/works/", {"id": "W8", "doi": f"https://doi.org/{pre}", "type": "preprint",
                                  "title": TITLE, "ids": {"pmcid": "PMC7654323"}})
    net.pdf("/pmc_cloud/PMC7654323.1/PMC7654323.1.pdf", pdfgen.article_pdf(pre, TITLE))
    xml(net, "/pmc_cloud/", s3_listing("PMC7654323.1/PMC7654323.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == "preprint" and doc["version_doi"] == pre, doc.get("version")


# ── robots.txt is read the same way on every supported Python (review 2026-12-11) ──
# urllib.robotparser on 3.10-3.12 ignores `*` and `$`, and on every version it takes the
# FIRST matching rule, not the longest (RFC 9309). af_policy has its own matcher.
WORLD_BANK_ROBOTS = (b"User-agent: *\nDisallow: /items/*/full\nDisallow: /search/*\n"
                     b"Disallow: /entities/*?view\nDisallow: /*?source=\nDisallow: /*.zip$\n")


@pytest.mark.parametrize("path,allowed", [
    ("/items/abc/full", False), ("/items/abc", True), ("/search/x", False),
    ("/entities/1?view=full", False), ("/entities/1", True),
    ("/x?source=a", False), ("/x", True),
    ("/f.zip", False), ("/f.zip?x=1", True),
    ("/robots.txt", True),
])
def test_robots_wildcards_hold_on_every_python(net, home, path, allowed):
    import af_http
    import af_policy
    net.route("/robots.txt", (200, "text/plain", WORLD_BANK_ROBOTS))
    robots = af_policy.Robots(af_http.HttpClient(EMAIL, min_interval=0))
    assert robots.check(net.base + path)[0] is allowed, path


@pytest.mark.parametrize("rules,path,allowed", [
    # longest match wins, whatever the order of the lines
    ("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/b/c", True),
    ("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/c", False),
    # equal length: Allow wins
    ("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a", True),
    # a group naming this script beats the * group
    ("User-agent: *\nDisallow: /\n\nUser-agent: article-finder\nDisallow: /x\n", "/y", True),
    ("User-agent: *\nDisallow: /\n\nUser-agent: article-finder\nDisallow: /x\n", "/x/1", False),
    # an empty Disallow allows everything
    ("User-agent: *\nDisallow:\n", "/anything", True),
    # several user-agent lines share one group
    ("User-agent: foo\nUser-agent: *\nDisallow: /p\n", "/p", False),
    # comments and case of field names
    ("user-agent: *  # all\ndisallow: /p # no\n", "/p/q", False),
])
def test_robots_rule_precedence(rules, path, allowed):
    import af_policy
    parsed = af_policy.RobotRules(rules.splitlines())
    assert parsed.can_fetch("article-finder", "https://h.example" + path) is allowed


# ── review attempt 2, 2026-12-11 ────────────────────────────────────────────
def test_one_failing_landing_page_keeps_the_pdf_found_on_another(local_policy, home, capsys):
    net = local_policy
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": [
        {"landing_page_url": net.url("repo_site", "/good/1"), "pdf_url": None, "is_oa": False},
        {"landing_page_url": net.url("repo_site", "/bad/1"), "pdf_url": None, "is_oa": False}]})
    html(net, "/repo_site/good/1", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/g.pdf")}">')
    net.route("/repo_site/bad/1", (500, "text/plain", b"boom"))
    net.pdf("/repo_site/g.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page", by_source(doc)["repository_page"]


def test_one_failing_landing_page_alone_is_an_error_not_not_found(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("repo_site", "/bad/1"))
    net.route("/repo_site/bad/1", (500, "text/plain", b"boom"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["repository_page"]["state"] == "error", by_source(doc)["repository_page"]


def test_biorxiv_published_lookup_escapes_the_doi(net, home):
    import af_http
    import af_sources
    odd = "10.1234/a b?c#d"
    af_sources.biorxiv_published(af_http.HttpClient(EMAIL, min_interval=0), odd)
    # the server decodes the path: unescaped, `?` would start a query and `#` be dropped
    hits = net.hits("/biorxiv_api/")
    assert [h["path"] for h in hits] == [f"/biorxiv_api/pubs/{s}/{odd}/na/json"
                                         for s in ("biorxiv", "medrxiv")], hits
    assert all(not h["query"] for h in hits), hits


@pytest.mark.parametrize("kind,label", [("article", "published"), ("review", "published"),
                                        ("preprint", "preprint"), ("dataset", "unknown"),
                                        ("erratum", "unknown"), ("", "unknown")])
def test_openalex_merged_record_type_sets_the_label(net, home, capsys, kind, label):
    other = "10.9999/other.1"
    # a journal location throughout, so only the type decides here (the location rule:
    # test_merged_article_record_is_published_only_from_a_journal)
    net.json("/openalex/works/", {"id": "W7", "doi": f"https://doi.org/{other}", "type": kind,
                                  "primary_location": {"source": {"type": "journal"}},
                                  "title": TITLE, "ids": {"pmcid": "PMC7654329"}})
    net.pdf("/pmc_cloud/PMC7654329.1/PMC7654329.1.pdf", pdfgen.article_pdf(other, TITLE))
    xml(net, "/pmc_cloud/", s3_listing("PMC7654329.1/PMC7654329.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == label, (kind, doc.get("version"))


def test_one_landing_page_that_refuses_the_script_is_blocked_not_not_found(local_policy, home, capsys):
    net = local_policy
    openalex_landing(net, net.url("repo_site", "/bad/1"))
    net.route("/repo_site/bad/1", (403, "text/plain", b"no"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["repository_page"]["state"] != "not_found", by_source(doc)["repository_page"]


# ── consult round 2, 2026-12-11 (Sonnet) ──
# Each test reproduces one finding of tmp/consult-1.1-review2/round/01-sonnet.md (id in the
# name's comment) or another member of the same class found while fixing it.
def _robots_for(net, body: bytes):
    import af_http
    import af_policy
    net.route("/robots.txt", (200, "text/plain", body))
    client = af_http.HttpClient(EMAIL, min_interval=0)
    return af_policy.Robots(client), client


def test_robots_bom_does_not_hide_the_first_group(net, home):
    # A1: a UTF-8 byte-order mark before "User-agent" dropped the whole first group.
    robots, _ = _robots_for(net, b"\xef\xbb\xbfUser-agent: *\nDisallow: /\n")
    assert robots.check(net.url("x", "/item/1"))[0] is False
    import af_policy
    assert af_policy.RobotRules(["﻿User-agent: *", "Disallow: /"]).can_fetch(
        "article-finder", "https://h.example/x") is False


@pytest.mark.parametrize("rules,path,allowed", [
    # A2: ";params" belong to the path (urlparse split them off)
    ("Disallow: /*;jsessionid\n", "/a.pdf;jsessionid=1", False),
    ("Disallow: /a;b\n", "/a;b", False),
    ("Disallow: /a;b\n", "/a", True),
    # A3: RFC 9309 compares the percent-encoded form; %2F is not a path separator
    ("Disallow: /a%2Fb\n", "/a/b", True),
    ("Disallow: /a\nAllow: /a/b\n", "/a%2Fb", False),
    ("Disallow: /a%2fb\n", "/a%2Fb", False),
    ("Disallow: /%7Ejoe/\n", "/~joe/x", False),
    ("Disallow: /~joe/\n", "/%7ejoe/x", False),
    ("Disallow: /%E9\n", "/%E8", True),
    ("Disallow: /café/\n", "/caf%C3%A9/x", False),
    ("Disallow: /caf%C3%A9/\n", "/café/x", False),
    ("Disallow: /*?q=%2F\n", "/s?q=%2f", False),
    # A4: the path as a server that normalises it reads it
    ("Disallow: /private/\n", "//private/x.pdf", False),
    ("Disallow: /private/\n", "/./private/x.pdf", False),
    ("Disallow: /private/\n", "/x/../private/x.pdf", False),
    ("Disallow: /private/\n", "/%2E/private/x.pdf", False),
    ("Disallow: /private/\n", "/public/x.pdf", True),
])
def test_robots_compare_the_encoded_normalised_path(rules, path, allowed):
    import af_policy
    parsed = af_policy.RobotRules(("User-agent: *\n" + rules).splitlines())
    assert parsed.can_fetch("article-finder", "https://h.example" + path) is allowed, (rules, path)


def test_robots_many_wildcards_do_not_hang():
    # A5: `*` became `.*` in a backtracking regex: twelve of them took minutes.
    import subprocess
    import sys

    from conftest import SCRIPTS
    code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import af_policy; "
            "r = af_policy.RobotRules(['User-agent: *', 'Disallow: /*a*a*a*a*a*a*a*a*a*a*a*a*b$', "
            "'Disallow: /**********************x']); "
            "t = time.monotonic(); ok = r.can_fetch('article-finder', 'https://h/' + 'a' * 36); "
            "print(ok, time.monotonic() - t)")
    flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
    out = subprocess.run([sys.executable, "-c", code, str(SCRIPTS)], capture_output=True, text=True,
                         timeout=30, creationflags=flags)
    allowed, seconds = out.stdout.split()
    assert allowed == "True" and float(seconds) < 1.0, out.stdout + out.stderr


def test_robots_body_is_read_up_to_500_kib_and_a_cut_line_is_dropped(net, home):
    # A5: RFC 9309 lets a crawler stop at 500 KiB. A line cut there is dropped, never
    # read short ("Allow: /publ" from "Allow: /public/...", which would allow more).
    head = b"User-agent: *\nDisallow: /\n"
    cut = 500 * 1024 - len(head) - len(b"\nAllow: /publ")
    body = head + b"#" * cut + b"\nAllow: /public/item-1\nAllow: /late\n"
    robots, _ = _robots_for(net, body)
    assert robots.check(net.base + "/publ")[0] is False
    assert robots.check(net.base + "/late")[0] is False


@pytest.mark.parametrize("value,interval", [("7", 7.0), ("1e9", 60.0), ("inf", 0.0), ("nan", 0.0),
                                            ("-5", 0.0)])
def test_robots_crawl_delay_is_bounded(net, home, value, interval):
    # A6: "Crawl-delay: inf" made the pause raise OverflowError; 1e9 slept for 30 years.
    robots, client = _robots_for(net, f"User-agent: *\nCrawl-delay: {value}\n".encode())
    assert robots.check(net.url("x", "/item/1"))[0] is True
    assert client.interval_for("127.0.0.1") == interval


def test_robots_cache_is_one_per_host_whatever_its_case():
    # A7 (note): Example.org and example.org are one host and one robots.txt.
    import af_policy

    class Stub:
        host_interval: dict = {}
        calls: list = []

        def request(self, url, **_):
            self.calls.append(url)
            return b"User-agent: *\nDisallow: /p/\n", "text/plain", url, 200
    stub = Stub()
    robots = af_policy.Robots(stub)
    assert robots.check("https://Example.org/a")[0] is True
    assert robots.check("https://example.ORG/p/b")[0] is False
    assert stub.calls == ["https://example.org/robots.txt"], stub.calls


def test_policy_path_resolves_dot_dot_segments():
    # Class A, another member: the host lists read "/x/../pmc/..." as outside /pmc/,
    # but a server resolves it into /pmc/.
    import af_policy
    assert af_policy.pmc_site("https://www.ncbi.nlm.nih.gov/x/../pmc/articles/PMC1234567/")
    assert af_policy._path("https://h/a/b/../../c/./d") == "/c/d"


def _pmc_listing(net, failing: str, good_keys=("PMC1111111.1/PMC1111111.1.pdf",)):
    def listing(path):
        q = net.requests[-1]["query"]
        if failing in q:
            return (503, "text/plain", b"busy")
        return (200, "application/xml", s3_listing(*good_keys))
    return listing


def test_pmc_one_failing_listing_keeps_the_pdf_from_another_id(net, home, capsys):
    # B1: a 503 on the second PMC id dropped the PDF found for the first.
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "ids": {"pmcid": "PMC1111111"}})
    net.json("/semantic_scholar/paper/", {"paperId": "p1", "title": TITLE,
                                          "externalIds": {"PubMedCentral": "2222222"}})
    net.pdf("/pmc_cloud/PMC1111111.1/", GOOD)
    net.route("/pmc_cloud/", _pmc_listing(net, "PMC2222222"))
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    pmc = by_source(doc)["pmc"]
    assert pmc["state"] == "ok" and "PMC2222222" in pmc["reason"], pmc   # the failure is said
    assert [c["url"] for c in doc["candidates"] if c["source"] == "pmc"] == [
        net.url("pmc_cloud", "/PMC1111111.1/PMC1111111.1.pdf")]


@pytest.mark.parametrize("bad", ["503", "malformed"])
def test_pmc_a_failing_listing_with_no_pdf_elsewhere_is_an_error(net, home, capsys, bad):
    # B1: with nothing found, a listing that failed is an error, never not_found.
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "ids": {"pmcid": "PMC1111111"}})
    net.json("/semantic_scholar/paper/", {"paperId": "p1", "title": TITLE,
                                          "externalIds": {"PubMedCentral": "2222222"}})

    def listing(path):
        if "PMC2222222" in net.requests[-1]["query"]:
            return (503, "text/plain", b"busy") if bad == "503" else (200, "application/xml", b"<x/>")
        return (200, "application/xml", s3_listing("PMC1111111.1/PMC1111111.1.xml"))
    net.route("/pmc_cloud/", listing)
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["pmc"]["state"] == "error", by_source(doc)["pmc"]


def test_landing_page_with_an_unparseable_pdf_link_keeps_the_others(local_policy, home, capsys):
    # B2: urljoin raised ValueError on "http://[::1" and the route lost every candidate.
    net = local_policy
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": [
        {"landing_page_url": net.url("repo_site", "/bad/1"), "pdf_url": None, "is_oa": False},
        {"landing_page_url": net.url("repo_site", "/good/1"), "pdf_url": None, "is_oa": False}]})
    html(net, "/repo_site/bad/1", '<meta name="citation_pdf_url" content="http://[::1">')
    html(net, "/repo_site/good/1", '<meta name="citation_pdf_url" content="http://[::1/x">'
                                   f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/g.pdf")}">')
    net.pdf("/repo_site/g.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository_page", by_source(doc)["repository_page"]


def test_publisher_landing_with_an_unparseable_pdf_link_keeps_the_guessed_links(net, home, capsys):
    # B2: the same ValueError in publisher() dropped the guessed publisher addresses.
    handle_api(net, "doi", DOI, net.url("publisher_site", "/article/1"))
    html(net, "/publisher_site/article/1", '<meta name="citation_pdf_url" content="http://[::1">')
    code, (doc,), _ = run_find([DOI, "--dry-run", "--try-publisher-urls"], capsys)
    pub = [c for c in doc.get("candidates", []) if c["source"] == "publisher"]
    assert len(pub) == 5, by_source(doc)["publisher"]


def test_an_unparseable_link_from_a_service_does_not_end_the_run(net, home, capsys):
    # Class B, another member: the host policy parsed every link outside the collector's
    # error handling, so one malformed link from any service crashed the whole run.
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": "http://[::1/x.pdf"},
                                                    {"url_for_pdf": "http://h:99999/x.pdf"},
                                                    {"url_for_pdf": net.url("arxiv", "/g.pdf")}]})
    net.pdf("/arxiv/g.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "unpaywall", doc


def test_biorxiv_published_keeps_a_hit_when_the_other_server_fails(net, home):
    # B3: a medRxiv 503 dropped the preprint the bioRxiv server had mapped.
    import af_http
    import af_sources
    bdoi = "10.1101/2024.01.01.123456"
    net.json(f"/biorxiv_api/pubs/biorxiv/{DOI}", {"collection": [{"biorxiv_doi": bdoi, "published_doi": DOI}]})
    net.route("/biorxiv_api/pubs/medrxiv/", (503, "text/plain", b"busy"))
    problems: list = []
    found = af_sources.biorxiv_published(af_http.HttpClient(EMAIL, min_interval=0), DOI, problems)
    assert found == [bdoi] and problems and problems[0].state == "error"


def test_biorxiv_published_with_nothing_found_and_a_failure_raises(net, home):
    import af_http
    import af_sources
    net.route("/biorxiv_api/pubs/medrxiv/", (503, "text/plain", b"busy"))
    net.json("/biorxiv_api/pubs/biorxiv/", {"collection": []})
    with pytest.raises(af_sources.FetchError):
        af_sources.biorxiv_published(af_http.HttpClient(EMAIL, min_interval=0), DOI)


def test_biorxiv_details_finds_a_medrxiv_doi_when_the_biorxiv_server_fails(net, home, capsys):
    # Class B, another member: _biorxiv_details stopped at a bioRxiv 503 and never asked
    # medRxiv, where the DOI lives.
    mdoi = "10.1101/2024.05.05.24306000"
    net.route("/biorxiv_api/details/biorxiv/", (503, "text/plain", b"busy"))
    net.json(f"/biorxiv_api/details/medrxiv/{mdoi}", {"collection": [
        {"doi": mdoi, "version": "2", "title": TITLE, "server": "medRxiv"}]})
    code, (doc,), _ = run_find([mdoi], capsys)
    assert by_source(doc)["biorxiv"]["state"] == "skipped", by_source(doc)["biorxiv"]
    assert net.url("medrxiv_site", f"/content/{mdoi}v2") in doc["try_in_browser"]


def test_pubmed_linkout_without_pmid_when_one_source_failed_is_skipped_upstream(net, home, capsys):
    # B4: Europe PMC failed, OpenAlex answered without a PMID: "no PMID" is not proven.
    net.route("/europe_pmc_api/", (503, "text/plain", b"busy"))
    net.json("/openalex/works/", {"id": "W1", "title": TITLE})
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["pubmed_linkout"]["state"] == "skipped_upstream_failed", by_source(doc)["pubmed_linkout"]


@pytest.mark.parametrize("odd", ["10.1234/a#b", "10.1234/x;2-o", "10.1234/a?b"])
def test_publisher_resolves_the_whole_doi(net, home, capsys, odd):
    # C1: "#", "?" or ";" in the DOI cut the handle asked of the DOI REST API.
    run_find([odd, "--dry-run", "--try-publisher-urls"], capsys)
    assert [h["path"] for h in net.hits("/doi/")] == [f"/doi/api/handles/{odd}"], net.hits("/doi/")


def test_resolver_link_with_a_semicolon_keeps_the_whole_handle(local_policy, home, capsys):
    # Class C/A, another member: a doi.org landing link of a SICI DOI ("...;2-o") lost
    # ";2-o" when the handle was read with urlparse.
    net = local_policy
    sici = "10.1002/(sici)1097-4571(199806)49:8<693::aid-asi4>3.0.co;2-o"
    openalex_landing(net, net.url("doi", "/" + sici))
    run_find([DOI, "--dry-run"], capsys)
    assert [h["path"] for h in net.hits("/doi/")] == [f"/doi/api/handles/{sici}"], net.hits("/doi/")


def test_link_out_browser_link_escapes_the_doi(net, home, capsys):
    # C2: the DOI link handed to the user was cut at "#".
    code, (doc,), _ = run_find(["10.2139/ssrn.1#2"], capsys)
    assert net.url("doi", "/10.2139/ssrn.1%232") in doc["try_in_browser"], doc.get("try_in_browser")


@pytest.mark.parametrize("arxiv_id,ok", [("../../x?y", False), ("2101.00001#a", False),
                                         ("2101.00001/../../e", False), ("2101.00001v2", True),
                                         ("hep-th/9901001", True), ("math.GT/0309136v1", True)])
def test_arxiv_id_from_semantic_scholar_is_validated(net, home, capsys, arxiv_id, ok):
    # C3: the arXiv id went into the path unchecked.
    net.json("/semantic_scholar/paper/", {"paperId": "p1", "title": TITLE, "externalIds": {"ArXiv": arxiv_id}})
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    links = [c["url"] for c in doc.get("candidates", []) if c["source"] == "arxiv"]
    assert links == ([net.url("arxiv", f"/pdf/{arxiv_id}")] if ok else []), (by_source(doc)["arxiv"], links)


@pytest.mark.parametrize("odd", ['10.1234/a"b', "10.1234/a\\"])
def test_a_doi_that_would_break_a_quoted_query_is_not_sent(net, home, capsys, odd):
    # C4: a quote (or a final backslash) ends the quoted phrase in the service's query syntax.
    code, (doc,), _ = run_find([odd, "--dry-run"], capsys)
    for route, prefix in (("europe_pmc", "/europe_pmc_api/"), ("doaj", "/doaj/"), ("hal", "/hal/"),
                          ("eric", "/eric/")):
        assert net.hits(prefix) == [], (route, net.hits(prefix))
        rep = by_source(doc)[route]
        assert rep["state"] == "not_found" and rep.get("applicable") is False, rep


def test_eric_record_must_carry_exactly_the_doi(net, home, capsys):
    # C4: ERIC matched by substring, so 10.1234/synthetic.0110 took 10.1234/synthetic.01101's file.
    net.json("/eric/", {"response": {"numFound": 1, "docs": [
        {"id": "ED123457", "title": TITLE, "url": f"http://dx.doi.org/{DOI}1", "e_fulltextauth": 1},
        {"id": "ED123458", "title": TITLE, "url": f"http://dx.doi.org/{DOI.upper()}", "e_fulltextauth": 1}]}})
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    links = [c["url"] for c in doc.get("candidates", []) if c["source"] == "eric"]
    assert links == [net.url("eric_files", "/fulltext/ED123458.pdf")], links


JOURNAL_PRIMARY = {"source": {"type": "journal"}, "version": "publishedVersion"}


def test_merged_label_needs_the_merged_doi_alone_on_page_one(net, home, capsys):
    # D1: a comment that shares the title and prints the merged DOI Y next to its own DOI
    # was labelled the published version Y.
    other, comment = "10.9999/other.1", "10.5555/comment.1"
    net.json("/openalex/works/", {"id": "W7", "doi": f"https://doi.org/{other}", "type": "article",
                                  "primary_location": JOURNAL_PRIMARY,
                                  "title": TITLE, "ids": {"pmcid": "PMC7654331"}})
    net.pdf("/pmc_cloud/PMC7654331.1/PMC7654331.1.pdf", pdfgen.article_pdf(comment, TITLE, [other]))
    xml(net, "/pmc_cloud/", s3_listing("PMC7654331.1/PMC7654331.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == "unknown" and "version_doi" not in doc, doc.get("version")


@pytest.mark.parametrize("primary,label", [
    ({"source": {"type": "repository"}, "version": "submittedVersion"}, "unknown"),
    ({"source": {"type": "repository"}, "version": "publishedVersion"}, "unknown"),
    ({"source": None, "version": None}, "unknown"),
    (None, "unknown"),
    (JOURNAL_PRIMARY, "published"),
    ({"source": {"type": "journal"}, "version": None}, "published"),
])
def test_merged_article_record_is_published_only_from_a_journal(net, home, capsys, primary, label):
    # D2: OpenAlex types Zenodo and repository records "article" too (live 2026-12-11:
    # 10.5281/zenodo.14579729, type article, primary source type repository).
    other = "10.5281/zenodo.14579729"
    net.json("/openalex/works/", {"id": "W7", "doi": f"https://doi.org/{other}", "type": "article",
                                  "primary_location": primary,
                                  "title": TITLE, "ids": {"pmcid": "PMC7654332"}})
    net.pdf("/pmc_cloud/PMC7654332.1/PMC7654332.1.pdf", pdfgen.article_pdf(other, TITLE))
    xml(net, "/pmc_cloud/", s3_listing("PMC7654332.1/PMC7654332.1.pdf"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == label, (primary, doc.get("version"))


# ── consult round 3, 2026-12-11 (Opus): three more members of the robots / version classes ──
def _robots_from_file(text: str):
    import af_policy
    from af_http import FetchError  # noqa: F401

    class _Http:
        host_interval: dict = {}

        def request(self, url, accept=None):
            return text.encode("utf-8"), None, None, None
    return af_policy.Robots(_Http())


@pytest.mark.parametrize("sep", [" ", "\x0c", "\x0b", "\x85"])
def test_robots_lines_end_only_at_cr_or_lf(sep):
    # A1 (Opus): str.splitlines also splits on U+2028, \x0c ...; a comment's tail became
    # a live "Allow: /" that tied with "Disallow: /" and won.
    robots = _robots_from_file(f"User-agent: *\nDisallow: /\n# old{sep}Allow: /\n")
    assert robots.check("https://h.example/x")[0] is False


def test_robots_group_matches_the_product_token_of_the_agent_line():
    # A3 (Opus): "article-finder/1.1" never equalled "article-finder", so "*" (allow) won.
    robots = _robots_from_file("User-agent: *\nAllow: /\n\nUser-agent: Article-Finder/1.1\nDisallow: /\n")
    assert robots.check("https://h.example/x")[0] is False


def test_robots_crawl_delay_does_not_end_a_run_of_agent_lines():
    # A2 (Opus): RFC 9309 2.2.4, other lines must not interfere with the rules.
    robots = _robots_from_file("User-agent: article-finder\nCrawl-delay: 10\nUser-agent: *\nDisallow: /\n")
    assert robots.check("https://h.example/x")[0] is False


def test_preprint_hop_does_not_say_the_requested_doi_is_not_the_requested_one(net, home, capsys):
    # D1 (Opus): the note said "not the one requested" for a file printing the requested DOI.
    from test_consult_11 import DOI as J, PRE, GOOD, TITLE as T
    net.json(f"/crossref/works/{J}", {"message": {"title": [T], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": PRE}]}}})
    net.json(f"/openalex/works/doi:{PRE}", {"id": "W2", "doi": f"https://doi.org/{J}",
                                            "type": "article", "title": T,
                                            "primary_location": {"source": {"type": "journal"}}})
    net.pdf("/osf/download/pre21/", GOOD)
    code, (doc,), _ = run_find([J], capsys)
    assert code == 0 and not any("not the one requested" in n for n in doc["notes"]), doc["notes"]


# ── review attempt 3 hypotheses, 2026-12-11 ──
# Each test reproduces one hypothesis of tmp/consult-1.1-review3/round/01-opus.md (number in
# the comment) or another member of its class.
def test_link_out_landing_pages_do_not_use_the_landing_page_cap(local_policy, home, capsys):
    # H5: three link-out pages (never fetched) used the 3-page cap, so the allow-listed
    # page after them was never read.
    net = local_policy
    locs = [{"landing_page_url": net.url("ssrn_site", f"/abstract/{i}"), "pdf_url": None, "is_oa": False}
            for i in range(3)]
    locs.append({"landing_page_url": net.url("repo_site", "/handle/1"), "pdf_url": None, "is_oa": False})
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": locs})
    html(net, "/repo_site/handle/1", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/f.pdf")}">')
    net.pdf("/repo_site/f.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)["repository_page"]
    assert code == 0 and doc["source"] == "repository_page", rep
    assert net.hits("/ssrn_site/") == []
    assert "not read (limit" not in rep["reason"], rep


def test_landing_page_cap_note_counts_only_pages_that_would_be_read(local_policy, home, capsys):
    # H5: the "N more landing page(s) not read" note counts allow-listed pages only.
    net = local_policy
    locs = [{"landing_page_url": net.url("ssrn_site", "/abstract/1"), "pdf_url": None, "is_oa": False}]
    locs += [{"landing_page_url": net.url("repo_site", f"/handle/{i}"), "pdf_url": None, "is_oa": False}
             for i in range(4)]
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": locs})
    for i in range(4):
        html(net, f"/repo_site/handle/{i}", "<html></html>")
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)["repository_page"]
    assert "1 more landing page(s) not read (limit 3)" in rep["reason"], rep
    assert len(net.hits("/repo_site/handle/")) == 3
    assert net.url("ssrn_site", "/abstract/1") in doc["try_in_browser"]


@pytest.mark.parametrize("handle", ["10.1234/a#b", "10.1234/a?b", "10.1234/a?b#c"])
def test_resolver_link_with_a_raw_hash_or_question_mark_keeps_the_whole_handle(local_policy, home, capsys,
                                                                               handle):
    # H6: a raw "#" or "?" in a doi.org / hdl.handle.net link was cut from the handle.
    import af_sources
    for host in ("https://doi.org/", "https://hdl.handle.net/"):
        assert af_sources._resolver_handle(host + handle)[1] == handle, host
    net = local_policy
    openalex_landing(net, net.url("doi", "/" + handle))
    run_find([DOI, "--dry-run"], capsys)
    assert [h["path"] for h in net.hits("/doi/")] == [f"/doi/api/handles/{handle}"], net.hits("/doi/")


def test_biorxiv_version_that_is_not_a_number_does_not_lose_the_other_rows(net, home, capsys):
    # H7: int("2a") raised ValueError and the whole bioRxiv route was lost.
    bdoi = "10.1101/2024.02.28.582572"
    net.json(f"/biorxiv_api/details/biorxiv/{bdoi}", {"messages": [{"status": "ok"}], "collection": [
        {"doi": bdoi, "version": "2a", "title": TITLE}, {"doi": bdoi, "version": "3", "title": TITLE}]})
    code, (doc,), _ = run_find([bdoi], capsys)
    rep = by_source(doc)["biorxiv"]
    assert rep["state"] == "skipped", rep
    assert net.url("biorxiv_site", f"/content/{bdoi}v3") in doc["try_in_browser"]


def test_biorxiv_only_unparseable_versions_still_gives_a_link(net, home, capsys):
    # H7, same member: no row with a number version.
    bdoi = "10.1101/2024.02.28.582573"
    net.json(f"/biorxiv_api/details/biorxiv/{bdoi}", {"messages": [{"status": "ok"}], "collection": [
        {"doi": bdoi, "version": "x", "title": TITLE}]})
    code, (doc,), _ = run_find([bdoi], capsys)
    assert by_source(doc)["biorxiv"]["state"] == "skipped", by_source(doc)["biorxiv"]


def _malformed_then_good(net, source: str, good: str):
    if source == "crossref":
        net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [
            {"URL": net.url("files", "/x.pdf"), "content-type": 5},
            {"URL": good, "content-type": "application/pdf"}]}})
    elif source == "europe_pmc":
        net.json("/europe_pmc_api/search", {"resultList": {"result": [
            {"doi": 10.1234, "title": TITLE},
            {"doi": DOI, "title": TITLE, "fullTextUrlList": {"fullTextUrl": [
                {"documentStyle": 7, "availabilityCode": "OA", "url": net.url("files", "/x.pdf")},
                {"documentStyle": "pdf", "availabilityCode": ["OA"], "url": net.url("files", "/y.pdf")},
                {"documentStyle": "pdf", "availabilityCode": "OA", "url": good}]}}]}})
    elif source == "doaj":
        net.json("/doaj/search/articles/", {"results": ["junk", {"bibjson": "junk"}, {"bibjson": {"link": [
            {"type": 3, "url": net.url("files", "/x.pdf")}, {"type": "fulltext", "url": good}]}}]})
    elif source == "openaire":
        net.json("/openaire/researchProducts", {"results": [{
            "pids": [{"scheme": 1, "value": DOI}, {"scheme": "doi", "value": DOI}], "instances": [
                {"accessRight": "OPEN", "urls": [net.url("files", "/x.pdf")]},
                {"accessRight": {"label": 1}, "urls": [net.url("files", "/y.pdf")]},
                {"accessRight": {"label": "OPEN"}, "urls": [good]}]}]})


@pytest.mark.parametrize("source", ["crossref", "europe_pmc", "doaj", "openaire"])
def test_a_malformed_entry_is_skipped_not_the_whole_route(net, home, capsys, source):
    # H7 class: a field of the wrong type (number, list, string for an object) raised and
    # the route became an error, losing the good entry beside it.
    good = net.url("files", "/good.pdf")
    net.pdf("/files/good.pdf", GOOD)
    _malformed_then_good(net, source, good)
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)[source]
    assert rep["state"] != "error", rep
    assert code == 0 and doc["source"] == source, (doc.get("source"), rep)
    assert net.hits("/files/x.pdf") == [] and net.hits("/files/y.pdf") == []


@pytest.mark.parametrize("status,allowed", [(400, True), (405, True), (406, True), (418, True),
                                            (401, False), (403, False), (451, False), (429, False),
                                            (500, False), (503, False)])
def test_robots_other_4xx_means_no_robots_txt(net, home, status, allowed):
    # H8: RFC 9309 2.3.1.3, a 4xx is "unavailable" = allow all. 401/403 (refuses this
    # script) and 451 (legal block) stay a refusal; 429 and 5xx stay "could not be fetched".
    import af_http
    import af_policy
    net.route("/robots.txt", (status, "text/plain", b"no"))
    robots = af_policy.Robots(af_http.HttpClient(EMAIL, min_interval=0))
    assert robots.check(net.url("x", "/item/1"))[0] is allowed


@pytest.mark.parametrize("rules,path,allowed", [
    ("Disallow: /a//b\n", "/a//b/x", False),
    ("Disallow: /a//b\n", "/a/b/x", False),
    ("Disallow: /a//*.pdf$\n", "/a//x.pdf", False),
    ("Disallow: /a//b\n", "/a/c", True),
])
def test_robots_pattern_slashes_are_collapsed_like_the_path(rules, path, allowed):
    # H9: the target's "//" was collapsed, the pattern's was not, so it never matched.
    import af_policy
    parsed = af_policy.RobotRules(("User-agent: *\n" + rules).splitlines())
    assert parsed.can_fetch("article-finder", "https://h.example" + path) is allowed, (rules, path)


def test_robots_too_large_with_no_line_break_in_the_cap_refuses_the_host(net, home):
    # H10: no line break in the first 500 KiB left no rules: allow all (fail open).
    body = b"#" * (500 * 1024 + 10) + b"\nUser-agent: *\nDisallow: /\n"
    robots, _ = _robots_for(net, body)
    ok, why = robots.check(net.url("x", "/item/1"))
    assert ok is False and "too large" in why, why


def test_robots_line_ending_exactly_at_the_cap_is_kept(net, home):
    # H10: a complete line whose line break is the byte just past the cap was dropped.
    head = b"User-agent: *\n"
    rule = b"Disallow: /private"
    pad = 500 * 1024 - len(head) - len(rule) - 1
    body = head + b"#" * pad + b"\n" + rule + b"\n" + b"#" * 100
    assert len(head + b"#" * pad + b"\n" + rule) == 500 * 1024
    robots, _ = _robots_for(net, body)
    assert robots.check(net.base + "/private/x")[0] is False
    assert robots.check(net.base + "/public/x")[0] is True
