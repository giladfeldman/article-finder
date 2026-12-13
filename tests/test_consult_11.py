"""Findings of the cross-model review of 1.1.0 (Sonnet, 2026-12-10), each reproduced
offline before it was fixed: links that may be web pages, host spellings, the opt-in
publisher route, version labels, unreadable files, and answers that read as "no copy"
when they were malformed."""
from __future__ import annotations

import json

import af_http
import af_policy
import pdfgen
import pytest
from conftest import by_source, run_find
from test_contract_gaps import make_zotero

DOI = "10.1234/synthetic.0111"
TITLE = "Synthetic evidence about links that are web pages rather than files"
GOOD = pdfgen.article_pdf(DOI, TITLE)
NO_DOI = pdfgen.article_pdf(None, TITLE)


@pytest.fixture
def local_policy(net, monkeypatch):
    """The host lists pointed at the fixture server, by path (as in test_routes_11)."""
    monkeypatch.setattr(af_policy, "LINK_OUT", [("127.0.0.1", "/ssrn_site/", "SSRN", "test: terms")])
    monkeypatch.setattr(af_policy, "PMC_SITES", [("127.0.0.1", "/pmc_site/")])
    monkeypatch.setattr(af_policy, "LANDING_ALLOW", [])
    monkeypatch.setattr(af_policy, "landing_allowed",
                        lambda url: "/repo_site/" in url and af_policy.link_out(url) is None)
    return net


def html(net, prefix, text: str):
    net.route(prefix, (200, "text/html; charset=utf-8", text.encode()))


def handle_api(net, service, handle, target):
    net.json(f"/{service}/api/handles/{handle}", {"responseCode": 1, "handle": handle, "values": [
        {"index": 1, "type": "URL", "data": {"format": "string", "value": target}}]})


def _offer(net, monkeypatch, source: str, link: str) -> str:
    """Make `source` offer `link` as its only file link; return the DOI to ask for."""
    if source == "doaj":
        net.json("/doaj/search/articles/", {"results": [{"bibjson": {"link": [
            {"type": "fulltext", "url": link}]}}]})
    elif source == "core":
        monkeypatch.setenv("CORE_API_KEY", "core-test-key")
        net.json(f"/core/outputs/doi/{DOI}", {"fullTextLink": link})
    elif source == "crossref":
        net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [
            {"URL": link, "content-type": "unspecified"}]}})
    elif source == "openaire":
        net.json("/openaire/researchProducts", {"results": [{
            "pids": [{"scheme": "doi", "value": DOI}],
            "instances": [{"accessRight": {"label": "OPEN"}, "urls": [link]}]}]})
    elif source == "datacite":
        ddoi = "10.5555/datacite.0111"
        net.json(f"/datacite/dois/{ddoi}", {"data": {"attributes": {
            "titles": [{"title": TITLE}], "contentUrl": [link]}}})
        return ddoi
    elif source == "pubmed_linkout":
        net.json("/europe_pmc_api/search", {"resultList": {"result": [
            {"pmid": "16060723", "doi": DOI, "title": TITLE}]}})
        net.json("/eutils/elink.fcgi", {"linksets": [{"idurllist": [{"id": "16060723", "objurls": [
            {"url": {"value": link}, "attributes": ["free resource", "full-text PDF"]}]}]}]})
    return DOI


LANDING_SOURCES = ["doaj", "core", "crossref", "openaire", "datacite"]


# ── A1. a link that may be a web page is not fetched as a PDF ───────────────
@pytest.mark.parametrize("source", LANDING_SOURCES)
def test_a_landing_page_link_from_an_index_is_not_fetched(local_policy, home, capsys, monkeypatch, source):
    net = local_policy
    link = net.url("publisher_site", "/article/view/1")
    html(net, "/publisher_site/article/", f'<meta name="citation_pdf_url" '
                                          f'content="{net.url("publisher_site", "/p1.pdf")}">')
    doi = _offer(net, monkeypatch, source, link)
    code, (doc,), _ = run_find([doi], capsys)
    assert net.hits("/publisher_site/") == [], [h["path"] for h in net.requests]
    assert link in doc.get("try_in_browser", []), by_source(doc)[source]
    assert code == 1


@pytest.mark.parametrize("source", LANDING_SOURCES + ["pubmed_linkout"])
def test_a_resolver_link_from_an_index_is_resolved_through_the_handle_api(
        local_policy, home, capsys, monkeypatch, source):
    # doi.org and hdl.handle.net are used through their REST API only; the web resolver
    # is never fetched, and the target must pass the landing-page rules.
    net = local_policy
    link = net.url("handle", "/10986/1234")
    net.route("/handle/10986/", (302, "text/html", b"", {"Location": net.url("repo_site", "/item/1")}))
    handle_api(net, "handle", "10986/1234", net.url("repo_site", "/item/1"))
    html(net, "/repo_site/item/1", f'<meta name="citation_pdf_url" content="{net.url("repo_site", "/1.pdf")}">')
    doi = _offer(net, monkeypatch, source, link)
    net.pdf("/repo_site/1.pdf", pdfgen.article_pdf(doi, TITLE))
    code, (doc,), _ = run_find([doi], capsys)
    assert net.hits("/handle/10986/") == [], [h["path"] for h in net.requests]
    assert net.hits("/handle/api/handles/10986/1234")
    assert code == 0 and doc["source"] == "repository_page", doc["sources"]


def test_a_pdf_like_link_from_an_index_is_still_tried(local_policy, home, capsys, monkeypatch):
    # control: a link that names a file is fetched as before
    net = local_policy
    _offer(net, monkeypatch, "doaj", net.url("journal_site", "/article/download/1/2"))
    net.pdf("/journal_site/article/download/1/2", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "doaj"


def test_html_served_for_a_pdf_link_is_not_parsed_or_followed(local_policy, home, capsys, monkeypatch):
    net = local_policy
    _offer(net, monkeypatch, "doaj", net.url("journal_site", "/a.pdf"))
    html(net, "/journal_site/a.pdf", f'<html><meta name="citation_pdf_url" '
                                     f'content="{net.url("publisher_site", "/x.pdf")}"></html>')
    code, (doc,), _ = run_find([DOI], capsys)
    assert net.hits("/publisher_site/") == []
    assert "did not serve a PDF" in doc["attempts"][0]["reason"]


# ── A2 / A4. host and path spellings ───────────────────────────────────────
@pytest.mark.parametrize("url", [
    "https://ｓｓｒｎ.com/abstract=1",
    "https://papers.ssrn。com/sol3/papers.cfm",
    "https://papers.ssrn．com/sol3/papers.cfm",
    "https://papers.ssrn｡com/sol3/papers.cfm",
    "https://papers.ss​rn.com/x",
    "https://ＰＭＣ.ncbi.nlm.nih.gov/articles/PMC1/",
    "https://www.ncbi.nlm.nih.gov//pmc/articles/PMC123/",
    "https://www.ncbi.nlm.nih.gov/%70mc/articles/PMC123/",
    "https://www.ncbi.nlm.nih.gov/pmc",
    "https://www.ncbi.nlm.nih.gov/./pmc/articles/PMC123/",
])
def test_unicode_and_path_spellings_do_not_slip_past_the_link_out_list(url):
    assert af_policy.link_out(url) is not None
    assert af_http.REDIRECT_GUARD(url) is not None


@pytest.mark.parametrize("url", [
    "https://www.ncbi.nlm.nih.gov/pmcx/articles/1", "https://www.ncbi.nlm.nih.gov/pubmed/1",
    "https://xn--bcher-kva.de/x",
])
def test_path_normalisation_does_not_catch_other_paths(url):
    assert af_policy.link_out(url) is None


def test_pmcid_is_read_from_a_percent_encoded_pmc_link():
    assert af_policy.pmcid_from_url("https://www.ncbi.nlm.nih.gov/%70mc/articles/PMC1234567/") == "PMC1234567"


@pytest.mark.parametrize("url", ["https://%73srn.com/x", "https://exa%6dple.org/x"])
def test_a_percent_encoded_host_is_refused(url, monkeypatch):
    # urllib unquotes the host before connecting, so the policy would see a host other
    # than the one reached.
    monkeypatch.setattr(af_http, "ALLOW_PRIVATE_HOSTS", True)
    with pytest.raises(af_http.UnsafeURL):
        af_http.assert_safe_url(url)


def test_landing_allow_list_matches_unicode_spellings():
    assert af_policy.landing_allowed("https://www.osti．gov/biblio/1")


# ── A3. --try-publisher-urls reads robots.txt and the resolver API only ─────
def test_publisher_route_uses_the_doi_api_and_robots_txt(net, home, capsys, monkeypatch):
    import af_sources
    monkeypatch.setattr(af_sources, "_PUBLISHER_PATTERNS", [net.url("publisher_site", "/guess/{doi}.pdf")])
    net.route("/robots.txt", (200, "text/plain", b"User-agent: *\nDisallow: /publisher_site/\n"))
    handle_api(net, "doi", DOI, net.url("publisher_site", "/article/1"))
    html(net, "/publisher_site/article/1", f'<meta name="citation_pdf_url" '
                                           f'content="{net.url("publisher_site", "/p.pdf")}">')
    net.pdf("/publisher_site/", GOOD)
    code, (doc,), _ = run_find([DOI, "--try-publisher-urls"], capsys)
    assert net.hits("/publisher_site/") == [], [h["path"] for h in net.requests]
    assert [h["path"] for h in net.hits("/doi/")] == [f"/doi/api/handles/{DOI}"]
    assert code != 0


def test_publisher_route_reads_an_allowed_landing_page(net, home, capsys, monkeypatch):
    import af_sources
    monkeypatch.setattr(af_sources, "_PUBLISHER_PATTERNS", [])
    handle_api(net, "doi", DOI, net.url("publisher_site", "/article/2"))
    html(net, "/publisher_site/article/2", f'<meta name="citation_pdf_url" '
                                           f'content="{net.url("publisher_site", "/p2.pdf")}">')
    net.pdf("/publisher_site/p2.pdf", GOOD)
    code, (doc,), _ = run_find([DOI, "--try-publisher-urls"], capsys)
    assert code == 0 and doc["source"] == "publisher", by_source(doc)["publisher"]


def test_publisher_landing_on_a_link_out_host_goes_to_the_browser(local_policy, home, capsys, monkeypatch):
    import af_sources
    monkeypatch.setattr(af_sources, "_PUBLISHER_PATTERNS", [])
    net = local_policy
    handle_api(net, "doi", DOI, net.url("ssrn_site", "/abstract=3"))
    code, (doc,), _ = run_find([DOI, "--try-publisher-urls"], capsys)
    assert net.hits("/ssrn_site/") == []
    assert net.url("ssrn_site", "/abstract=3") in doc["try_in_browser"]


# ── B1-B3. version labels say only what the file shows ─────────────────────
PRE = "10.31234/osf.io/pre21"


def test_preprint_hop_keeps_a_published_label_from_the_file(net, home, capsys):
    # OpenAlex merges the preprint with the journal DOI and the file prints the journal
    # DOI: it is the journal version, not the preprint.
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": PRE}]}}})
    net.json(f"/openalex/works/doi:{PRE}", {"id": "W2", "doi": f"https://doi.org/{DOI}",
                                            "type": "article", "title": TITLE,
                                            "primary_location": {"source": {"type": "journal"}}})
    net.pdf("/osf/download/pre21/", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "preprint:osf", doc["sources"]
    assert doc["version"] == "published" and doc["version_doi"] == DOI, (doc.get("version"), doc["notes"])
    assert not any("PREPRINT, not the journal version" in n for n in doc["notes"])


def test_preprint_hop_file_without_the_preprint_doi_is_unknown(net, home, capsys):
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": PRE}]}}})
    net.pdf("/osf/download/pre21/", NO_DOI)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["version"] == "unknown", doc.get("version")
    assert any(PRE in n for n in doc["notes"])


def test_preprint_hop_file_printing_the_preprint_doi_stays_preprint(net, home, capsys):
    # control
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": PRE}]}}})
    net.pdf("/osf/download/pre21/", pdfgen.article_pdf(PRE, TITLE))
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["version"] == "preprint" and doc["version_doi"] == PRE
    code, (again,), _ = run_find([DOI], capsys)   # the preprint is now in the repository
    assert again["version"] == "preprint" and again["version_doi"] == PRE, again


def test_a_title_only_match_is_labelled_unknown_version(net, home, capsys):
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/t.pdf")}]})
    net.pdf("/arxiv/t.pdf", NO_DOI)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found", doc["identity"]
    assert doc["version"] == "unknown", doc.get("version")
    code, (again,), _ = run_find([DOI], capsys)
    assert again["source"] == "repository" and again["version"] == "unknown"


def test_a_versioned_doi_from_its_exact_route_printing_only_the_base_doi_is_unknown(net, home, capsys):
    vdoi = "10.31234/osf.io/abc34_v2"
    net.pdf("/osf/preprints/psyarxiv/abc34_v2/download", pdfgen.article_pdf("10.31234/osf.io/abc34", TITLE))
    code, (doc,), _ = run_find([vdoi], capsys)
    assert code == 0 and doc["identity"]["verdict"] == "unverified"
    assert doc["version"] == "unknown", doc.get("version")


def test_a_zotero_copy_that_does_not_print_the_doi_is_unknown_version(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [NO_DOI])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["source"] == "zotero" and doc["version"] == "unknown", doc.get("version")


def test_a_zotero_copy_printing_the_doi_is_requested(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [GOOD])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["source"] == "zotero" and doc["version"] == "requested"


def test_a_legacy_index_entry_without_version_is_labelled_from_its_identity(home, net, capsys):
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "a.pdf").write_bytes(GOOD)
    entry = {"filename": "a.pdf", "subdir": "fulltext", "size_bytes": len(GOOD)}
    index = {DOI: {**entry, "identity": "ok", "identity_detail": f"page 1 prints {DOI}"},
             "10.1234/two": {**entry, "identity": "unverified", "identity_detail": "no DOI"},
             "10.1234/three": {**entry, "identity": "ok",
                               "identity_detail": "title words found on pages 1-2 (100%)"}}
    (home["repo"] / "index.json").write_text(json.dumps(index), encoding="utf-8")
    versions = [run_find([d], capsys)[1][0]["version"] for d in (DOI, "10.1234/two", "10.1234/three")]
    assert versions == ["requested", "unknown", "unknown"]


# ── B4. an unreadable file is stored as unverified, never served as confirmed ──
def test_an_unreadable_download_is_stored_unverified_and_never_confirmed(net, home, capsys, monkeypatch):
    import af_identity

    def boom(data, pages, extractor):
        raise ValueError("encrypted")
    monkeypatch.setattr(af_identity, "extract_pages", boom)
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/u.pdf")}]})
    net.pdf("/arxiv/u.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["status"] == "found_unverified" and doc["identity"]["verdict"] == "unreadable"
    assert doc["version"] == "unknown"
    code, (again,), _ = run_find([DOI], capsys)
    assert again["source"] == "repository" and again["status"] == "found_unverified"
    assert again["version"] == "unknown"


# ── D1-D3. failures and dropped links are reported, not read as "no copy" ───
def test_a_resolver_failure_is_kept_when_another_landing_page_lists_no_pdf(local_policy, home, capsys):
    net = local_policy
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": [
        {"landing_page_url": net.url("doi", f"/{DOI}")},
        {"landing_page_url": net.url("repo_site", "/item/9")}]})
    net.route(f"/doi/api/handles/{DOI}", (503, "application/json", b"{}"))
    html(net, "/repo_site/item/9", "<html>no pdf here</html>")
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)["repository_page"]
    assert rep["state"] == "error" and "resolver" in rep["reason"], rep
    assert code == 3


def test_landing_links_over_the_limits_are_named(local_policy, home, capsys):
    net = local_policy
    links = [net.url("doi", f"/10.1234/l{i}") for i in range(5)] + [
        net.url("repo_site", f"/item/{i}") for i in range(5)]
    net.json("/openalex/works/", {"id": "W1", "title": TITLE, "locations": [
        {"landing_page_url": u} for u in links]})
    html(net, "/repo_site/item/", "<html>no pdf here</html>")
    code, (doc,), _ = run_find([DOI], capsys)
    reason = by_source(doc)["repository_page"]["reason"]
    assert "2 more resolver link(s) not looked up" in reason, reason
    assert "2 more landing page(s) not read" in reason, reason


@pytest.mark.parametrize("body", [[{"collection": []}], {"messages": [{"status": "x"}]}, "oops"])
def test_a_malformed_biorxiv_mapping_is_an_error_not_no_preprint(net, home, capsys, body):
    net.json(f"/biorxiv_api/pubs/biorxiv/{DOI}", body)
    code, (doc,), _ = run_find([DOI], capsys)
    hop = by_source(doc)["preprint_hop"]
    assert hop["state"] == "error", hop
    assert code == 3


@pytest.mark.parametrize("linksets", [["garbage"], [{"idurllist": "x"}],
                                      [{"idurllist": [{"objurls": [7]}]}]])
def test_malformed_pubmed_linkout_entries_are_an_error(net, home, capsys, linksets):
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"pmid": "16060724", "doi": DOI, "title": TITLE}]}})
    net.json("/eutils/elink.fcgi", {"linksets": linksets})
    code, (doc,), _ = run_find([DOI], capsys)
    rep = by_source(doc)["pubmed_linkout"]
    assert rep["state"] == "error", rep


def test_preprints_over_the_limit_are_named(net, home, capsys):
    pres = [f"10.31234/osf.io/pre{i}x" for i in range(5)]
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [], "relation": {
        "has-preprint": [{"id-type": "doi", "id": p} for p in pres]}}})
    code, (doc,), _ = run_find([DOI], capsys)
    assert "2 more not tried" in by_source(doc)["preprint_hop"]["reason"]


def test_pmc_ids_over_the_limit_are_named(net, home, capsys):
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"doi": DOI, "pmcid": f"PMC100000{i}", "title": TITLE} for i in range(5)]}})
    net.route("/pmc_cloud/", (200, "application/xml", b"<ListBucketResult></ListBucketResult>"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert "2 more PMC id(s) not looked up" in by_source(doc)["pmc"]["reason"]
