"""The download cascade against the local fixture server: outcome states, exit
codes, identity verdicts, quarantine, email handling and the event log."""
from __future__ import annotations

import json

import pdfgen
import pytest
from conftest import EMAIL, by_source, run_find

DOI = "10.1234/synthetic.0001"
TITLE = "Synthetic evidence about careful article retrieval"
GOOD = pdfgen.article_pdf(DOI, TITLE)


def unpaywall_with(net, *urls, title=TITLE):
    locs = [{"url_for_pdf": u, "host_type": "repository", "version": "publishedVersion"} for u in urls]
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": title, "is_oa": True,
                                   "best_oa_location": None, "oa_locations": locs})


# ── found ──────────────────────────────────────────────────────────────────
def test_found_from_later_unpaywall_location(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/missing.pdf"), net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/good.pdf", GOOD)
    code, (doc,), err = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found"
    assert doc["source"] == "unpaywall"
    assert doc["identity"]["verdict"] == "ok"
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    assert index[DOI]["identity"] == "ok"
    assert doc["repository"]["state"] == "ok"          # state after storing, not before
    assert [a["outcome"] for a in doc["attempts"]] == ["not_found", "ok"]
    states = by_source(doc)
    assert states["crossref"]["state"] == "skipped"            # not needed after the find
    assert "not needed" in states["crossref"]["reason"]


def test_second_run_is_a_cache_hit_without_network(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/good.pdf", GOOD)
    assert run_find([DOI], capsys)[0] == 0
    before = len(net.requests)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "repository"
    assert len(net.requests) == before


def test_result_reports_repository_root_and_how_chosen(net, home, capsys):
    code, (doc,), err = run_find([DOI, "--no-zotero"], capsys)
    assert doc["repository"]["root"] == str(home["repo"])
    assert "ARTICLE_REPOSITORY" in doc["repository"]["chosen_by"]
    assert str(home["repo"]) in err


def test_default_root_created_with_note(net, home, capsys, monkeypatch):
    monkeypatch.delenv("ARTICLE_REPOSITORY")
    code, (doc,), err = run_find([DOI], capsys)
    default = home["home"] / "ArticleLibrary"
    assert default.is_dir()
    assert "created the article repository" in err
    assert doc["repository"]["chosen_by"].startswith("default")


def test_explicit_missing_root_is_an_error_not_a_new_repo(net, home, capsys, monkeypatch, tmp_path):
    typo = tmp_path / "ArticleRepositry"
    monkeypatch.setenv("ARTICLE_REPOSITORY", str(typo))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and not typo.exists()
    assert "does not exist" in doc["error"]


# ── not found / incomplete ─────────────────────────────────────────────────
def test_every_source_says_no_is_exit_1(net, home, capsys):
    # all services 404 (fixture default); CORE has no key, publisher pages off,
    # Zotero absent: those are opt-in skips and do not make the answer incomplete
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 1 and doc["status"] == "not_found"
    states = by_source(doc)
    assert states["core"]["state"] == "skipped" and states["core"]["opt_in"]
    assert states["publisher"]["state"] == "skipped" and states["publisher"]["opt_in"]
    assert states["zotero"]["state"] == "skipped" and "not found" in states["zotero"]["reason"]
    for name in ("unpaywall", "crossref", "openalex", "semantic_scholar", "europe_pmc", "doaj"):
        assert states[name]["state"] == "not_found", name


def test_empty_results_are_not_found(net, home, capsys):
    net.json("/europe_pmc_api/search", {"hitCount": 0, "resultList": {"result": []}})
    net.json("/doaj/search", {"total": 0, "results": []})
    code, (doc,), _ = run_find([DOI], capsys)
    states = by_source(doc)
    assert states["europe_pmc"]["state"] == "not_found"
    assert states["doaj"]["state"] == "not_found"
    assert code == 1


@pytest.mark.parametrize("status,state", [(403, "blocked"), (401, "blocked"),
                                          (429, "blocked"), (500, "error")])
def test_http_refusals_are_classified_and_make_exit_3(net, home, capsys, status, state):
    net.route(f"/crossref/works/{DOI}", (status, "application/json", b"{}"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["crossref"]["state"] == state
    assert code == 3 and doc["status"] == "incomplete"


def test_429_is_retried_once_when_retry_after_is_short(net, home, capsys):
    calls = []

    def flaky(path):
        calls.append(path)
        if len(calls) == 1:
            return (429, "application/json", b"{}", {"Retry-After": "0"})
        return (200, "application/json", json.dumps({"message": {"title": [TITLE], "link": []}}).encode())
    net.route(f"/crossref/works/{DOI}", flaky)
    code, (doc,), _ = run_find([DOI], capsys)
    assert len(calls) == 2
    assert by_source(doc)["crossref"]["state"] == "not_found"


def test_malformed_json_is_error_not_miss(net, home, capsys):
    net.route("/openalex/works", (200, "application/json", b"{not json"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["openalex"]["state"] == "error"
    assert "malformed JSON" in by_source(doc)["openalex"]["reason"]
    assert code == 3


def test_upstream_failure_marks_dependent_routes(net, home, capsys):
    net.route("/semantic_scholar/", (429, "application/json", b"{}"))
    net.route("/openalex/", (500, "application/json", b"{}"))
    code, (doc,), _ = run_find([DOI], capsys)
    states = by_source(doc)
    assert states["arxiv"]["state"] == "skipped_upstream_failed"
    assert states["pmc"]["state"] == "skipped_upstream_failed"
    assert code == 3


def test_crossref_link_403_is_blocked(net, home, capsys):
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [
        {"URL": net.url("publisher_site", "/tdm.pdf"), "content-type": "application/pdf"}]}})
    net.route("/publisher_site/tdm.pdf", (403, "text/html", b"forbidden"))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["crossref"]["state"] == "blocked"
    assert code == 3


def test_blocked_links_are_handed_over_for_the_browser(net, home, capsys):
    unpaywall_with(net, net.url("unpaywall", "/challenge.pdf"))
    net.pdf("/unpaywall/challenge.pdf", b"<!DOCTYPE html><title>Client Challenge</title>",
            ctype="text/html")
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 3 and doc["status"] == "incomplete"
    assert doc["try_in_browser"] == [net.url("unpaywall", "/challenge.pdf")]
    assert any("own browser" in n for n in doc["notes"])


def test_no_browser_links_when_nothing_was_blocked(net, home, capsys):
    code, (doc,), _ = run_find([DOI], capsys)
    assert "try_in_browser" not in doc


def test_html_saved_as_pdf_is_refused(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/fake.pdf"))
    net.pdf("/arxiv/fake.pdf", pdfgen.html_as_pdf())
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["attempts"][0]["outcome"] == "blocked"
    assert "HTML" in doc["attempts"][0]["reason"]
    assert not (home["repo"] / "index.json").exists()
    assert code == 3


def test_wrong_article_is_quarantined_never_indexed(net, home, capsys):
    other = pdfgen.article_pdf("10.9999/someone.else.42", "An unrelated paper on sea birds")
    unpaywall_with(net, net.url("arxiv", "/wrong.pdf"))
    net.pdf("/arxiv/wrong.pdf", other)
    code, (doc,), _ = run_find([DOI], capsys)
    assert not doc["found"]
    assert doc["attempts"][0]["outcome"] == "wrong_article"
    held = doc["quarantined"][0]
    assert "quarantine" in held["path"] and held["printed_dois"] == ["10.9999/someone.else.42"]
    assert not (home["repo"] / "fulltext").exists()
    assert not (home["repo"] / "index.json").exists()
    assert code == 1 and by_source(doc)["unpaywall"]["state"] == "not_found"


def test_wrong_article_then_right_one_continues(net, home, capsys):
    other = pdfgen.article_pdf("10.9999/someone.else.42", "An unrelated paper on sea birds")
    unpaywall_with(net, net.url("arxiv", "/wrong.pdf"), net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/wrong.pdf", other)
    net.pdf("/arxiv/good.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and len(doc["quarantined"]) == 1


def test_truncated_pdf_is_quarantined_and_error(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/cut.pdf"))
    net.pdf("/arxiv/cut.pdf", pdfgen.truncated(GOOD))
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["attempts"][0]["outcome"] == "truncated"
    assert by_source(doc)["unpaywall"]["state"] == "error"
    assert code == 3 and not (home["repo"] / "index.json").exists()


def test_unverified_identity_is_labelled_not_plain_found(net, home, capsys):
    no_doi = pdfgen.make_pdf(["A paper with no identifiers printed at all", "Some body text"])
    unpaywall_with(net, net.url("arxiv", "/x.pdf"), title=None)
    net.pdf("/arxiv/x.pdf", no_doi)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0
    assert doc["status"] == "found_unverified"
    assert doc["identity"]["verdict"] == "unverified"


# ── routes that are off unless asked for ───────────────────────────────────
def test_publisher_urls_off_by_default(net, home, capsys):
    run_find([DOI], capsys)
    assert net.hits("/doi/") == []


def test_publisher_urls_on_with_flag(net, home, capsys, monkeypatch):
    import af_sources
    # (a guess under the doi.org service would now be a resolver link: it is resolved
    # through the DOI REST API, never fetched, so the guess lives on a publisher host)
    monkeypatch.setattr(af_sources, "_PUBLISHER_PATTERNS", [net.url("publisher_site", "/guess/{doi}")])
    net.route("/publisher_site/guess/", (403, "text/html", b"no"))
    code, (doc,), _ = run_find([DOI, "--try-publisher-urls"], capsys)
    assert net.hits("/doi/api/handles/") and net.hits("/publisher_site/guess/")
    assert by_source(doc)["publisher"]["state"] == "blocked"


def test_core_used_only_with_key(net, home, capsys, monkeypatch):
    run_find([DOI], capsys)
    assert net.hits("/core/") == []
    monkeypatch.setenv("CORE_API_KEY", "core-test-key")
    run_find([DOI], capsys)
    hit = net.hits("/core/")[0]
    assert hit["headers"]["Authorization"] == "Bearer core-test-key"


def test_osf_and_zenodo_and_arxiv_doi_routes(net, home, capsys):
    zdoi = "10.5281/zenodo.123456"
    net.json("/zenodo/records/123456", {"metadata": {"title": TITLE}, "files": [
        {"key": "paper.pdf", "links": {"self": net.url("zenodo", "/files/paper.pdf")}}]})
    net.pdf("/zenodo/files/paper.pdf", pdfgen.article_pdf(zdoi, TITLE))
    code, (doc,), _ = run_find([zdoi], capsys)
    assert code == 0 and doc["source"] == "zenodo"

    odoi = "10.31234/osf.io/abcde"
    net.pdf("/osf/download/abcde/", pdfgen.article_pdf(odoi, TITLE))
    code, (doc,), _ = run_find([odoi], capsys)
    assert code == 0 and doc["source"] == "osf"

    adoi = "10.48550/arxiv.2401.00001"
    net.pdf("/arxiv/pdf/2401.00001", pdfgen.article_pdf(adoi, TITLE))
    code, (doc,), _ = run_find([adoi], capsys)
    assert code == 0 and doc["source"] == "arxiv"


def pmc_cloud(net, pmcid: str, data: bytes) -> None:
    """The PMC Cloud bucket: the PDF first (routes match by prefix, in order), then the listing."""
    net.pdf(f"/pmc_cloud/{pmcid}.1/{pmcid}.1.pdf", data)
    net.route("/pmc_cloud/", (200, "application/xml", (
        f"<ListBucketResult><Contents><Key>{pmcid}.1/{pmcid}.1.pdf</Key></Contents>"
        "</ListBucketResult>").encode()))


def test_europe_pmc_pmcid_is_fetched_from_the_pmc_cloud(net, home, capsys):
    # 1.0 fetched Europe PMC's website render here; its terms allow only its APIs.
    net.json("/europe_pmc_api/search", {"resultList": {"result": [
        {"doi": DOI, "pmcid": "PMC1234567", "isOpenAccess": "Y", "title": TITLE}]}})
    pmc_cloud(net, "PMC1234567", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "pmc"
    assert all("/pmc_cloud/" in a["url"] for a in doc["attempts"])


@pytest.mark.parametrize("raw", [
    "PMC2874058", "pmc2874058", "2874058", 2874058,
    "https://www.ncbi.nlm.nih.gov/pmc/articles/2874058",      # OpenAlex ids.pmcid
    "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC2874058/",
    "https://pmc.ncbi.nlm.nih.gov/articles/PMC2874058/",
])
def test_pmcid_every_service_shape(raw):
    import af_sources
    assert af_sources._norm_pmcid(raw) == "PMC2874058"


@pytest.mark.parametrize("raw", ["", None, "https://example.org/articles/2874058", "PMID 123x"])
def test_pmcid_rejects_non_ids(raw):
    import af_sources
    assert af_sources._norm_pmcid(raw) is None


def test_openalex_link_form_pmcid_reaches_pmc_route(net, home, capsys):
    net.json("/openalex/works/", {"id": "https://openalex.org/W1", "title": TITLE, "ids": {
        "pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/1234567"}})
    pmc_cloud(net, "PMC1234567", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "pmc"


def test_doaj_link(net, home, capsys):
    net.json("/doaj/search/articles/", {"results": [{"bibjson": {"link": [
        {"type": "fulltext", "url": net.url("doaj", "/file.pdf")}]}}]})
    net.pdf("/doaj/file.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "doaj"


def test_pmid_input_resolved_through_europe_pmc(net, home, capsys):
    def search(path):
        return (200, "application/json", json.dumps({"resultList": {"result": [
            {"pmid": "16060722", "doi": DOI, "title": TITLE}]}}).encode())
    net.route("/europe_pmc_api/search", search)
    code, (doc,), _ = run_find(["PMID:16060722", "--dry-run"], capsys)
    assert doc["doi"] == DOI
    assert any("EXT_ID:16060722" in r["query"] for r in net.hits("/europe_pmc_api/search"))


def test_title_input_is_an_error_with_guidance(net, home, capsys):
    code, (doc,), _ = run_find(["Why most findings are false"], capsys)
    assert code == 2 and "search_title.py" in doc["error"]
    assert net.requests == []


# ── dry run ────────────────────────────────────────────────────────────────
def test_dry_run_lists_links_and_downloads_nothing(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/good.pdf"))
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    assert code == 0 and doc["status"] == "dry_run"
    assert doc["candidates"][0]["url"].endswith("/good.pdf")
    assert net.hits("/arxiv/") == []


def test_dry_run_with_no_source_answering_is_exit_3(net, home, capsys):
    net.route("/", (503, "text/plain", b"down"))
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    assert code == 3


# ── batch ──────────────────────────────────────────────────────────────────
def test_batch_exit_code_is_most_severe_and_bom_tolerant(net, home, capsys, tmp_path):
    unpaywall_with(net, net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/good.pdf", GOOD)
    batch = tmp_path / "list ü.txt"
    batch.write_bytes("\ufeff".encode("utf-8") + f"{DOI}\n# comment\n10.1234/nothing.here\n".encode())
    code, docs, _ = run_find(["--batch", str(batch)], capsys)
    assert [d["status"] for d in docs] == ["found", "not_found"]
    assert docs[0]["doi"] == DOI                      # BOM did not corrupt the first DOI
    assert code == 1

    batch.write_text(f"{DOI}\nnot-a-doi\n10.1234/nothing.here\n", encoding="utf-8")
    code, docs, _ = run_find(["--batch", str(batch)], capsys)
    assert code == 2


def test_batch_item_crash_is_reported_not_exit_0(net, home, capsys, tmp_path, monkeypatch):
    import af_finder
    real = af_finder.Finder._find

    def boom(self, identifier, opts, res):
        if identifier.endswith("crash"):
            raise RuntimeError("synthetic crash")
        return real(self, identifier, opts, res)
    monkeypatch.setattr(af_finder.Finder, "_find", boom)
    batch = tmp_path / "b.txt"
    batch.write_text("10.1234/a.crash\n", encoding="utf-8")
    code, docs, _ = run_find(["--batch", str(batch)], capsys)
    assert code == 2 and docs[0]["status"] == "error"


# ── email and config ───────────────────────────────────────────────────────
def test_email_sent_only_to_the_three_polite_pool_services(net, home, capsys):
    run_find([DOI], capsys)
    assert net.requests
    for req in net.requests:
        service = req["path"].split("/")[1]
        carries = EMAIL in req["query"] or EMAIL in json.dumps(req["headers"])
        if service in ("unpaywall", "crossref", "openalex"):
            assert carries, service
        else:
            assert not carries, service


def test_no_email_without_terminal_stops_before_any_request(net, home, capsys, monkeypatch):
    monkeypatch.delenv("ACADEMIC_EMAIL")
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and "--set-email" in doc["error"]
    assert net.requests == []


def test_interactive_prompt_asks_once_and_saves(home, monkeypatch):
    import af_config
    monkeypatch.delenv("ACADEMIC_EMAIL")
    asked = []
    settings = af_config.load_settings()
    email = af_config.require_email(settings, interactive=True,
                                    ask=lambda prompt: asked.append(prompt) or "me@uni.example.edu")
    assert email == "me@uni.example.edu" and len(asked) == 1
    assert af_config.load_settings()["ACADEMIC_EMAIL"] == "me@uni.example.edu"
    assert (home["config"] / "config.env").is_file()


def test_set_email_flag_saves_to_user_config(home, capsys, monkeypatch):
    monkeypatch.delenv("ACADEMIC_EMAIL")
    code, (doc,), _ = run_find(["--set-email", "student@uni.example.edu"], capsys)
    assert code == 0
    assert "student@uni.example.edu" in (home["config"] / "config.env").read_text(encoding="utf-8")


def test_config_dir_is_appdata_not_localappdata(monkeypatch, tmp_path):
    import af_config
    monkeypatch.delenv("ARTICLE_FINDER_CONFIG_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    d = af_config.config_dir()
    if af_config.os.name == "nt":
        assert d == tmp_path / "Roaming" / "article-finder"
    else:
        assert d == tmp_path / "xdg" / "article-finder"
    assert tmp_path / "Local" not in d.parents


def test_event_log_has_states_and_never_the_email(net, home, capsys):
    net.route(f"/crossref/works/{DOI}", (403, "application/json", b"{}"))
    run_find([DOI], capsys)
    lines = (home["config"] / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert {"source": "crossref", "state": "blocked"}.items() <= next(
        s for s in event["sources"] if s["source"] == "crossref").items()
    assert EMAIL not in lines[0] and "mailto" not in lines[0]


def test_corrupt_index_stops_and_is_not_overwritten(net, home, capsys):
    index = home["repo"] / "index.json"
    index.write_text("{ broken", encoding="utf-8")
    unpaywall_with(net, net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/good.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and "cannot be read" in doc["error"]
    assert index.read_text(encoding="utf-8") == "{ broken"
    assert net.requests == []


def test_log_event_scrubs_secrets_from_any_field(home):
    import af_config
    path = af_config.log_event({"reason": f"failed for {EMAIL} with key k-123"},
                               secrets=[EMAIL, "k-123"])
    text = path.read_text(encoding="utf-8")
    assert EMAIL not in text and "k-123" not in text and "<redacted>" in text
