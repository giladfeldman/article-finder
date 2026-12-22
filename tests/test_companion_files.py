"""A document about the article is not the article (2026-12-22).

Unpaywall's link for 10.1097/ACM.0000000000001033 serves the article's supplementary
tables. They print the article's title, so 1.1.1 stored them as the article ("found",
identity ok). Supplements, correction notices and peer review files all print the
article's title, and often its DOI."""
from __future__ import annotations

import json

import af_identity as ai
import pdfgen
import pytest
from test_cache_and_ingest import ingest
from test_contract_gaps import cache, make_zotero, seed
from test_find_pdf import DOI, GOOD, run_find, unpaywall_with

TITLE = "Careful verification of downloaded article files"

COMPANIONS = {
    "supplemental digital content (the live case)":
        f"Supplemental digital content for Author A, Author B. {TITLE}. J Synth Tests.",
    "supplementary materials for": "Supplementary Materials for",
    "supplementary information": "Supplementary Information",
    "supporting information": "Supporting Information",
    "supplementary appendix": "Supplementary Appendix",
    "online appendix": "Online Appendix",
    "online supplement": "Online supplement",
    "data supplement": "Data Supplement",
    "electronic supplementary material": "Electronic Supplementary Material",
    "supplementary table": "Supplementary Table 1. Items and loadings",
    "correction to": f"Correction to: {TITLE}",
    "correction alone": "Correction",
    "author correction": f"Author Correction: {TITLE}",
    "publisher correction": "Publisher Correction",
    "corrigendum": f"Corrigendum to \"{TITLE}\"",
    "erratum": "ERRATUM",
    "retraction": f"Retraction: {TITLE}",
    "retraction note": f"Retraction Note: {TITLE}",
    "expression of concern": f"Expression of Concern: {TITLE}",
    "peer review file": "Peer Review File",
    "reviewer comments": "Reviewers' Comments:",
    "response to reviewers": "Response to Reviewers",
    "reporting summary": "Reporting Summary",
    # second-model review and library sweep, 2026-12-22
    "accompanying the paper": "Supplementary Material accompanying the paper",
    "to accompany": "Supplementary Materials to accompany the manuscript:",
    "between dashes": "- Supplementary Material -",
    "statistical supplementary": "Statistical Supplementary Material: The Impact of",
    "method appendix of": "Method Appendix of a brief exercise",
    "appendix with a colon": "Appendix: Instructions, Manipulations, and Measures",
    "multimedia appendix": "Multimedia Appendix 1: Literature Search Strategies",
    "online data supplement": "Online Data Supplement",
    "supplement to": "Supplement to: Author A, Author B.",
    "S1 appendix": "S1 Appendix.",
    "table S1": "Table S1. Baseline characteristics",
    "eAppendix": "eAppendix 1.",
    "appendix A": "Appendix A",
    "online resource": "Online Resource 1",
    "statement of retraction": f"Statement of Retraction: {TITLE}",
    "notice of correction": "Notice of Correction",
    "retraction and replacement": "Notice of Retraction and Replacement",
    "department of error": "Department of Error",
    "corrections and clarifications": "Corrections and Clarifications",
    "banner glued to the heading": "SYNTHETIC SCIENCECorrigendum",
    "response to referees": "Response to Referees",
    "response to reviewer 1": "Response to Reviewer 1 Comments",
    "reviewer remarks": "Reviewer #1 (Remarks to the Author):",
    "review process file": "Review Process File",
}

ARTICLES = {
    "plain article": [TITLE, "A. Author"],
    "pointer to the supplement first":
        ["Supplemental digital content is available for this article.", TITLE],
    "pointer wrapped over two lines":
        ["Supplementary material for this article", "is available online at the journal site", TITLE],
    "pointer can be found": ["Supplementary data to this article can be found online.", TITLE],
    "pointer and data": ["Supplementary materials and data are available on request.", TITLE],
    "pointer with a link": ["Supporting information: https://example.org/supp", TITLE],
    "label lower on the page":
        [TITLE, "A. Author", "Journal of Synthetic Tests", "Abstract", "Supplementary material"],
    "review words in running text (library sweep)":
        ["reviewer comments. I am satisfied with these", "Reviewer comments in black, replies in blue", TITLE],
    "word inside a sentence":
        ["Corrections officers and sleep: a diary study", TITLE],
    "title about supplements": ["Supplement use among older adults", TITLE],
    "title about support": ["Supporting informal carers at home", TITLE],
    "supplement accompanies": ["Supplementary material accompanies this paper", TITLE],
    "supporting information as a topic": ["Supporting information seeking in older adults", TITLE],
    "retracted article keeps its label": [f"RETRACTED: {TITLE}", "A. Author"],
    "rest of a wrapped line": ["When to use the Bonferroni", "correction", TITLE],
    "title about retraction": ["Retractions in the social sciences since 1990", TITLE],
}


def pdf(first_line_or_lines, doi=None):
    lines = [first_line_or_lines] if isinstance(first_line_or_lines, str) else list(first_line_or_lines)
    return pdfgen.make_pdf(lines + ([] if TITLE in " ".join(lines) else [TITLE])
                           + (["https://doi.org/" + doi] if doi else []) + ["Body text here."] * 3)


@pytest.mark.parametrize("prints_doi", [False, True], ids=["title only", "prints the DOI"])
@pytest.mark.parametrize("name", list(COMPANIONS))
def test_a_companion_document_is_not_the_article(name, prints_doi):
    v = ai.check_identity(pdf(COMPANIONS[name], DOI if prints_doi else None), DOI, TITLE)
    assert v.verdict == ai.COMPANION, v


@pytest.mark.parametrize("title", [TITLE, None], ids=["title known", "title unknown"])
@pytest.mark.parametrize("name", list(ARTICLES))
def test_an_article_is_still_the_article(name, title):
    v = ai.check_identity(pdf(ARTICLES[name], DOI), DOI, title)
    assert v.verdict == ai.OK, v


@pytest.mark.parametrize("title", [
    f"Correction to: {TITLE}", f"Erratum to: {TITLE}", f"Retraction Note: {TITLE}",
    f"Supplementary information for {TITLE}"])
def test_asking_for_the_notice_itself_still_works(title):
    v = ai.check_identity(pdf([title], DOI), DOI, title)
    assert v.verdict == ai.OK, v


def test_the_requested_notice_may_be_worded_differently_from_its_file():
    """Library sweep 2026-12-22: the article asked for is titled "Retraction notice to ...",
    and its file is headed "Erratum"."""
    title = f"Retraction notice to: {TITLE}"
    v = ai.check_identity(pdf(["Erratum", title], DOI), DOI, title)
    assert v.verdict == ai.OK, v


def test_a_title_that_wraps_onto_a_label_is_not_a_heading():
    title = "The Quality Of Peer Review Reports"
    v = ai.check_identity(pdf(["The Quality Of", "Peer Review Reports", "A. Author"]), DOI, title)
    assert v.verdict != ai.COMPANION, v


@pytest.mark.parametrize("heading,next_line", [
    ("Supplementary Materials for", "How much can be learned from one study?"),
    ("Supplemental Material", "Is Touch in Close Relationships Universally Beneficial?"),
    ("Supplementary Information", "Data and code are available at OSF.")])
def test_the_line_after_a_real_heading_does_not_excuse_it(heading, next_line):
    v = ai.check_identity(pdf([heading, next_line], DOI), DOI, TITLE)
    assert v.verdict == ai.COMPANION, v


@pytest.mark.parametrize("cover", [[TITLE], [TITLE, "https://doi.org/" + DOI]], ids=["title", "doi"])
def test_a_supplement_behind_a_cover_sheet_is_not_confirmed(monkeypatch, cover):
    texts = ["\n".join(cover), f"Supplementary Materials for\n{TITLE}"]
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    v = ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "page 2" in v.detail, v


@pytest.mark.parametrize("url", [
    "https://links.lww.com/ACADMED/A322", "https://cdn-links.lww.com/permalink/x.pdf",
    "https://static-content.springer.com/esm/x/41467_2020_1_MOESM1_ESM.pdf",
    "https://www.cell.com/cms/10.1016/x/attachment/y/mmc1.pdf",
    "https://pubs.acs.org/doi/suppl/10.1021/x/suppl_file/x_si_001.pdf",
    "https://science.org/content/suppl/2016/03/02/science.aaf0918.DC1/a.pdf"])
def test_an_address_that_serves_only_supplements(url):
    v = ai.check_identity(GOOD, DOI, TITLE, urls=("https://doi.org/x", url))
    assert v.verdict == ai.COMPANION and v.method == "address", v


def test_ordinary_addresses_are_not_supplements():
    for url in ("https://journals.lww.com/x/fulltext.pdf", "https://www.cell.com/action/showPdf?pii=S1",
                "https://link.springer.com/content/pdf/10.1007/s1.pdf", ""):
        assert not ai.supplement_url(url), url


def test_a_notice_held_under_its_own_doi_without_a_title_is_unconfirmed_not_refused():
    v = ai.check_identity(pdf(f"Correction to: {TITLE}", DOI), DOI)
    assert v.verdict == ai.UNVERIFIED, v


def test_a_long_notice_with_no_article_behind_it_is_unconfirmed(monkeypatch):
    texts = [f"Corrigendum\n{TITLE}\nhttps://doi.org/{DOI}"] + ["Corrected table."] * 5
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf").verdict == ai.UNVERIFIED


@pytest.mark.parametrize("pages,verdict", [(1, ai.COMPANION), (3, ai.COMPANION), (4, ai.OK), (9, ai.OK)])
def test_an_article_with_its_correction_bound_in_front_is_the_article(monkeypatch, pages, verdict):
    """Library sweep 2026-12-22: a journal's PDF opens with the one-page corrigendum,
    followed by the whole article."""
    texts = [f"Corrigendum\n{TITLE}\nhttps://doi.org/{DOI}"] + ["400\nINTRODUCTION\nBody."] * (pages - 1)
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    v = ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf")
    assert v.verdict == verdict, v


def test_a_published_review_asked_for_by_its_own_doi_is_kept():
    v = ai.check_identity(pdf("Reviewer comments", "10.24072/pci.rr.100000"),
                          "10.24072/pci.rr.100000", TITLE)
    assert v.verdict == ai.OK, v


def test_a_long_supplement_is_still_a_supplement(monkeypatch):
    texts = [f"1\n \nSupplementary materials\nContents\n{TITLE}"] + ["Study 1"] * 12
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf").verdict == ai.COMPANION


# ── every caller of the check ──────────────────────────────────────────────
SUPP = pdf(COMPANIONS["supplemental digital content (the live case)"])


def test_find_quarantines_the_supplement_and_goes_on_to_the_article(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/supp.pdf"), net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/supp.pdf", SUPP)
    net.pdf("/arxiv/good.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found"
    assert [a["outcome"] for a in doc["attempts"]] == ["companion_file", "ok"]
    assert len(doc["quarantined"]) == 1


def test_find_reports_a_supplement_alone_as_not_found_and_says_what_it_was(net, home, capsys):
    unpaywall_with(net, net.url("arxiv", "/supp.pdf"))
    net.pdf("/arxiv/supp.pdf", SUPP)
    code, (doc,), _ = run_find([DOI], capsys)
    assert not doc["found"] and code == 1
    assert not (home["repo"] / "index.json").exists()
    assert any("supplementary material" in n for n in doc["notes"]), doc["notes"]


def test_ingest_refuses_a_supplement_unless_told_to_keep_it(home, capsys, tmp_path):
    f = tmp_path / "supp.pdf"
    f.write_bytes(pdf("Supplementary Materials for", DOI))
    code, (doc,) = ingest([str(f), "--doi", DOI], capsys)
    assert code == 1 and doc["status"] == "refused" and "--accept-mismatch" in doc["reason"]
    code, (doc,) = ingest([str(f), "--doi", DOI, "--accept-mismatch"], capsys)
    assert code == 0 and doc["status"] == "stored"
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    assert "companion_file_accepted" in json.dumps(index)


def test_a_supplement_in_zotero_is_never_the_article(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [SUPP])))
    _, (doc,), _ = run_find([DOI], capsys)
    assert doc["source"] != "zotero" and not doc["found"]
    zotero = next(s for s in doc["sources"] if s["source"] == "zotero")
    assert "not the article itself" in zotero["reason"], zotero
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "x.pdf").write_bytes(GOOD)
    seed(home["repo"], {"filename": "x.pdf"}, doi="10.1234/unrelated")
    code, doc = cache([DOI], capsys)
    assert code == 1 and doc["status"] == "miss", doc


def test_the_article_beside_its_supplement_in_zotero_is_returned(net, home, capsys, monkeypatch,
                                                                 tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [SUPP, GOOD])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "zotero" and doc["status"] == "found"


def test_recheck_lists_a_supplement_stored_by_an_earlier_version(home, capsys):
    folder = home["repo"] / "fulltext"
    folder.mkdir()
    (folder / "bad.pdf").write_bytes(SUPP)
    (folder / "good.pdf").write_bytes(GOOD)
    index = {"10.1234/bad": {"filename": "bad.pdf", "subdir": "fulltext", "identity": "ok", "title": TITLE},
             DOI: {"filename": "good.pdf", "subdir": "fulltext", "identity": "ok"},
             "10.1234/gone": {"filename": "gone.pdf", "subdir": "fulltext", "identity": "ok"}}
    before = json.dumps(index)
    (home["repo"] / "index.json").write_text(before, encoding="utf-8")
    code, doc = cache(["--recheck"], capsys)
    assert [e["doi"] for e in doc["suspect"]] == ["10.1234/bad"], doc
    assert "supplementary material" in doc["suspect"][0]["detail"]
    assert doc["checked"] == 2 and doc["not_checked"] == 1 and code == 0
    assert (home["repo"] / "index.json").read_text(encoding="utf-8") == before
    assert (folder / "bad.pdf").exists()
