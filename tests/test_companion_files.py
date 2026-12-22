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
    # second review round, 2026-12-22
    "information appendix": "Supporting Information Appendix",
    "supplementary information appendix": "Supplementary Information Appendix",
    "supplementary fig.": "Supplementary Fig. 1",
    "tables and figures": "Supplementary Tables & Figures",
    "web-based": "Web-based Supplementary Materials for",
    "numbered supplement": "Supplement 1.",
    "eTable": "eTable 1. Baseline characteristics",
    "title, then the notice word": f"{TITLE} - CORRIGENDUM",
    "withdrawal notice": "Withdrawal Notice",
    "correction notice": "Correction Notice",
    "retraction statement": "Retraction Statement",
    "correction for a citation": "Correction for Author et al., Careful verification",
    "reviewer report": "Reviewer Report",
    "decision letter": "Decision letter",
    "author response": "Author Response",
    "lowercase wordmark": "nature portfolio | reporting summary",
    "SI appendix": "SI Appendix",
    "data sheet": "Supplementary Data Sheet 1",
    "supplementary discussion": "Supplementary Discussion",
    "author's response to reviews": "Author's response to reviews",
    "web appendix A": "Web Appendix A",
    "appendices": "Appendices",
    "extended data": "Extended Data Fig. 1",
    "retraction of a citation": "Retraction of Author and Author (2010)",
    "editorial decision letter": "Editorial decision letter",
    "heading over two lines": ["Supplementary", "Materials"],
    "capitals over two lines": ["SUPPLEMENTAL", "MATERIAL"],
    "review file over two lines": ["Peer Review", "File"],
    "online supplement over two lines": ["Online", "Supplement"],
    "below a masthead": ["Journal of Tests 80 (2019) 1", "Contents lists available at ScienceDirect",
                         "Journal of Tests", "journal homepage: www.example.com/locate/x",
                         "https://doi.org/10.1234/other", "Corrigendum"],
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
    "pointer wrapped onto a DOI link":
        ["Supplementary data", "can be found online at https://doi.org/10.1234/supp", TITLE],
    "hyphen after data": ["Supporting Data-Driven Decisions in Schools", TITLE],
    "hyphen after information": ["Supporting Information-Seeking in Older Adults", TITLE],
    "title about correction of": ["Correction of Refractive Error in Children", TITLE],
    "title about correction for": ["Correction for Multiple Testing", TITLE],
    "topic over two lines": ["Supporting", "Information Seeking in Older Adults", TITLE],
    "pointer over two lines": ["Supplementary", "materials", "are available online", TITLE],
    "journal supplement banner": ["Supplement", TITLE],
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
    f"Supplementary information for {TITLE}",
    f'"{TITLE}": Correction to Author et al. (2019).', f"{TITLE}: Erratum",
    f"{TITLE}. Retraction notice"])
def test_asking_for_the_notice_itself_still_works(title):
    v = ai.check_identity(pdf([title], DOI), DOI, title)
    assert v.verdict == ai.OK, v


@pytest.mark.parametrize("title", [
    f'"{TITLE}": Correction to Author et al. (2019).', f"{TITLE}: Erratum", f"{TITLE}. Retraction notice",
    f"{TITLE}: Retraction of Author (2019)", f"{TITLE}: Retraction statement",
    f"Correction for Author, {TITLE}", f"Correction for Author and Author, {TITLE}",
    "Expression of Concern regarding Author and Author (2012)"])
def test_a_title_that_ends_as_a_notice_asks_for_the_notice(title):
    v = ai.check_identity(pdf(["CORRECTION", TITLE], DOI), DOI, title)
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
    ("Supplementary Information", "Data and code are available at OSF."),
    ("SUPPLEMENTARY MATERIALS", "ARE POWER POSES REPLICABLE?"),
    ("Supplementary Information", "Available Attention Predicts Recall")])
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
                "https://link.springer.com/content/pdf/10.1007/s1.pdf",
                "https://dc1.example.edu/paper.pdf", ""):
        assert not ai.supplement_url(url), url


def test_a_notice_that_prints_the_doi_is_refused_when_no_title_is_known():
    """It usually prints the DOI of the article it corrects, so the DOI proves nothing."""
    v = ai.check_identity(pdf(f"Correction to: {TITLE}", DOI), DOI)
    assert v.verdict == ai.COMPANION, v


@pytest.mark.parametrize("title,heading", [
    ("A bias correction for small samples", "Correction"),
    ("Aging: a study of error, bias and correction", "Correction"),
    ("Social norms: retraction of misinformation in the media", "Correction"),
    ("Correction for attenuation revisited", "Erratum"),
    ("Supporting information-seeking in older adults", "Supporting Information")])
def test_a_title_that_contains_the_label_does_not_excuse_the_companion(title, heading):
    v = ai.check_identity(pdfgen.make_pdf([heading, title, "https://doi.org/" + DOI]), DOI, title)
    assert v.verdict == ai.COMPANION, v


def test_a_title_about_supporting_information_keeps_the_address_check():
    v = ai.check_identity(GOOD, DOI, "Supporting information-seeking in older adults",
                          urls=("https://links.lww.com/ACADMED/A322",))
    assert v.verdict == ai.COMPANION, v


@pytest.mark.parametrize("line", ["Summary score 0.41", "introduction of the policy."])
def test_a_table_row_is_not_the_start_of_an_article(monkeypatch, line):
    texts = [f"Corrigendum\n{TITLE}\nhttps://doi.org/{DOI}"] + [line] * 4
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf").verdict == ai.UNVERIFIED


@pytest.mark.parametrize("texts", [
    ["Another article\nhttps://doi.org/10.9999/other", "Supplementary Materials"],
    ["Another article\nhttps://doi.org/10.9999/other", "Appendix A"],
    ["Correction to: Another article\nhttps://doi.org/10.9999/other", "Abstract", "Body"],
    ["Corrigendum\nhttps://doi.org/10.9999/other"] + ["Corrected table."] * 5],
    ids=["supplement on page 2", "appendix on page 2", "short notice", "long notice"])
@pytest.mark.parametrize("title", [TITLE, None], ids=["title known", "title unknown"])
def test_a_doubt_never_softens_a_wrong_article(monkeypatch, home, capsys, tmp_path, texts, title):
    """Release review 2026-12-22: 1.1.1 refused these, and a doubtful heading made them unverified."""
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, title, extractor="pypdf").verdict == ai.WRONG
    f = tmp_path / "x.pdf"
    f.write_bytes(GOOD)
    code, (doc,) = ingest([str(f), "--doi", DOI], capsys)
    assert code == 1 and doc["status"] == "refused", doc


def test_every_notice_word_counts_in_the_heading_and_in_the_title():
    for word in ("Correction", "Corrigendum", "Erratum", "Addendum", "Retraction", "Withdrawal",
                 "Retraction statement", "Notice of correction", "Expression of concern",
                 "Department of error", "Corrections and clarifications"):
        assert ai.companion_kind(f"{word}\n{TITLE}", TITLE), word
        assert not ai.companion_kind(f"CORRECTION\n{TITLE}", f"{TITLE}: {word}"), word
        assert not ai.companion_kind(f"CORRECTION\n{TITLE}", f"{word}: {TITLE}"), word


def test_a_retracted_article_is_not_its_notice():
    v = ai.check_identity(pdf("Retraction", DOI), DOI, f"RETRACTED: {TITLE}")
    assert v.verdict == ai.COMPANION, v


def test_a_wordy_cover_sheet_does_not_hide_the_supplement(monkeypatch):
    texts = [f"{TITLE}\nhttps://doi.org/{DOI}\n" + "rights " * 300, f"Supplementary Materials for\n{TITLE}"]
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf").verdict == ai.UNVERIFIED


def test_a_long_notice_with_no_article_behind_it_is_unconfirmed(monkeypatch):
    texts = [f"Corrigendum\n{TITLE}\nhttps://doi.org/{DOI}"] + ["Corrected table."] * 5
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf").verdict == ai.UNVERIFIED


@pytest.mark.parametrize("pages,verdict", [(1, ai.COMPANION), (2, ai.UNVERIFIED), (3, ai.UNVERIFIED),
                                           (4, ai.OK), (9, ai.OK)])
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


def test_a_published_review_with_the_comments_on_page_2_is_kept(monkeypatch):
    """Library comparison 2026-12-22: 10.24072/pci.rr.100646 became unverified."""
    doi = "10.24072/pci.rr.100000"
    texts = [f"{TITLE}\nhttps://doi.org/{doi}", "Reviewers' Comments:"]
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: texts[:n])
    assert ai.check_identity(GOOD, doi, TITLE, extractor="pypdf").verdict == ai.OK
    v = ai.check_identity(GOOD, DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "page 2 opens" in v.detail, "only for a review's own DOI"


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
    assert doc["checked"] == 2 and doc["not_checked"] == 1
    assert doc["status"] == "incomplete" and code == 3, "a file that was not read is not clean"
    assert doc["not_checked_items"][0]["doi"] == "10.1234/gone"
    assert (home["repo"] / "index.json").read_text(encoding="utf-8") == before
    assert (folder / "bad.pdf").exists()


def store(home, files):
    folder = home["repo"] / "fulltext"
    folder.mkdir()
    index = {}
    for doi, (data, title) in files.items():
        name = doi.replace("/", "__") + ".pdf"
        (folder / name).write_bytes(data)
        index[doi] = {"filename": name, "subdir": "fulltext", "identity": "ok", "title": title}
    (home["repo"] / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return folder


def test_recheck_of_readable_files_is_complete(home, capsys):
    store(home, {DOI: (GOOD, None), "10.1234/bad": (SUPP, TITLE)})
    code, doc = cache(["--recheck"], capsys)
    assert code == 0 and doc["status"] == "ok" and doc["checked"] == 2 and len(doc["suspect"]) == 1


def test_recheck_without_a_text_extractor_never_says_clean(home, capsys, monkeypatch):
    store(home, {"10.1234/bad": (SUPP, TITLE)})
    monkeypatch.setattr(ai, "extractor_name", lambda: None)
    code, doc = cache(["--recheck"], capsys)
    assert code == 3 and doc["status"] == "incomplete" and doc["checked"] == 0, doc
    assert "extractor" in doc["not_checked_items"][0]["reason"]


@pytest.mark.parametrize("data", [SUPP[:-40], b"%PDF-1.4 broken %%EOF", pdfgen.make_pdf([])],
                         ids=["cut off", "unreadable", "no text"])
def test_recheck_names_a_file_it_could_not_read(home, capsys, data):
    store(home, {"10.1234/bad": (data, TITLE), DOI: (GOOD, None)})
    code, doc = cache(["--recheck"], capsys)
    assert code == 3 and doc["checked"] == 1, doc
    assert [e["doi"] for e in doc["not_checked_items"]] == ["10.1234/bad"]


def test_recheck_survives_a_title_that_is_not_text(home, capsys):
    store(home, {"10.1234/bad": (SUPP, 5), DOI: (GOOD, None)})
    _, doc = cache(["--recheck"], capsys)
    assert [e["doi"] for e in doc["suspect"]] == ["10.1234/bad"], doc


def test_set_aside_keeps_the_file_and_makes_room_for_the_right_one(home, capsys, tmp_path):
    folder = store(home, {DOI: (SUPP, TITLE), "10.1234/other": (GOOD, None)})
    right = tmp_path / "right.pdf"
    right.write_bytes(GOOD)
    code, (doc,) = ingest([str(right), "--doi", DOI], capsys)
    assert code != 0, "the wrong file still holds the place"
    code, doc = cache(["--set-aside", DOI], capsys)
    assert code == 0 and doc["status"] == "set_aside", doc
    from pathlib import Path
    assert Path(doc["path"]).read_bytes() == SUPP
    assert list(json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))) == ["10.1234/other"]
    assert len(list(folder.iterdir())) == 1
    code, (doc,) = ingest([str(right), "--doi", DOI], capsys)
    assert code == 0 and doc["status"] == "stored"


def test_set_aside_leaves_a_file_that_another_entry_uses(home, capsys):
    folder = store(home, {DOI: (SUPP, TITLE)})
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    index["10.1234/same-file"] = dict(index[DOI])
    (home["repo"] / "index.json").write_text(json.dumps(index), encoding="utf-8")
    assert cache(["--set-aside", DOI], capsys)[0] == 0
    assert len(list(folder.iterdir())) == 1
    assert cache(["10.1234/same-file"], capsys)[0] == 0


def test_set_aside_keeps_an_entry_added_meanwhile(home, capsys, monkeypatch):
    import af_repo
    store(home, {DOI: (SUPP, TITLE)})
    real = af_repo.Repository.quarantine

    def slow(self, *a, **k):
        path = home["repo"] / "index.json"
        index = json.loads(path.read_text(encoding="utf-8"))
        index["10.1234/meanwhile"] = dict(index[DOI])
        path.write_text(json.dumps(index), encoding="utf-8")
        return real(self, *a, **k)
    monkeypatch.setattr(af_repo.Repository, "quarantine", slow)
    assert cache(["--set-aside", DOI], capsys)[0] == 0
    assert list(json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))) == ["10.1234/meanwhile"]


def test_set_aside_leaves_the_right_article_stored_meanwhile(home, capsys, monkeypatch):
    import af_repo
    folder = store(home, {DOI: (SUPP, TITLE)})
    real = af_repo.Repository.quarantine

    def slow(self, doi, *a, **k):
        held = real(self, doi, *a, **k)
        af_repo.Repository.open(home["repo"]).add(doi, GOOD, {"source": "other run"})
        return held
    monkeypatch.setattr(af_repo.Repository, "quarantine", slow)
    code, doc = cache(["--set-aside", DOI], capsys)
    assert code == 2 and doc["status"] == "error", doc
    assert any(f.read_bytes() == GOOD for f in folder.iterdir())
    assert DOI in json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))


def test_set_aside_never_removes_a_file_already_in_quarantine(home, capsys):
    store(home, {DOI: (SUPP, TITLE), "10.1234/keep": (GOOD, None)})
    _, doc = cache(["--set-aside", DOI], capsys)
    from pathlib import Path
    held = Path(doc["path"])
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    index[DOI] = {"filename": held.name, "subdir": "quarantine", "identity": "ok", "title": TITLE}
    (home["repo"] / "index.json").write_text(json.dumps(index), encoding="utf-8")
    code, doc = cache(["--set-aside", DOI], capsys)
    assert code == 2 and held.read_bytes() == SUPP, doc


@pytest.mark.parametrize("args", [["--set-aside", DOI, "--recheck"], ["--set-aside", DOI, "10.1234/x"],
                                  ["--recheck", "10.1234/x"], ["--recheck", "--stats"]])
def test_commands_that_do_not_belong_together_are_refused(home, args):
    import cache_check
    store(home, {DOI: (SUPP, TITLE)})
    before = (home["repo"] / "index.json").read_bytes()
    try:
        code = cache_check.main(args)
    except SystemExit as exc:
        code = exc.code
    assert code == 2 and (home["repo"] / "index.json").read_bytes() == before


def test_set_aside_of_something_not_stored_changes_nothing(home, capsys):
    folder = store(home, {DOI: (GOOD, None)})
    before = (home["repo"] / "index.json").read_bytes()
    for doi in ("10.1234/absent", "not a doi"):
        code, doc = cache(["--set-aside", doi], capsys)
        assert code == 2 and doc["status"] == "error", doc
    assert (home["repo"] / "index.json").read_bytes() == before and len(list(folder.iterdir())) == 1


def test_ingest_refuses_a_notice_that_prints_the_doi(home, capsys, tmp_path):
    f = tmp_path / "notice.pdf"
    f.write_bytes(pdf(f"Correction to: {TITLE}", DOI))
    code, (doc,) = ingest([str(f), "--doi", DOI], capsys)
    assert code == 1 and doc["status"] == "refused", doc


def test_a_notice_in_zotero_does_not_end_the_search(net, home, capsys, monkeypatch, tmp_path):
    notice = pdf(f"Correction to: {TITLE}", DOI)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [notice])))
    unpaywall_with(net, net.url("arxiv", "/good.pdf"))
    net.pdf("/arxiv/good.pdf", GOOD)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found" and doc["source"] != "zotero", doc


def test_a_title_piece_with_two_numbers_still_joins_the_next_line():
    title = "Trust from 2008 to 2012: Evidence from Peer Review Reports"
    v = ai.check_identity(pdfgen.make_pdf(["Trust from 2008 to 2012: Evidence from", "Peer Review Reports",
                                           "https://doi.org/" + DOI]), DOI, title)
    assert v.verdict == ai.OK, v


def test_a_link_between_heading_and_sentence_does_not_excuse_the_supplement():
    v = ai.check_identity(pdf(["Supplementary Information", "https://doi.org/10.1234/x",
                               "Available in the online version of this article"], DOI), DOI, TITLE)
    assert v.verdict == ai.COMPANION, v


def test_recheck_names_a_file_whose_first_page_is_an_image(home, capsys, monkeypatch):
    store(home, {DOI: (GOOD, TITLE)})
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: ["", "Table 1 values"][:n])
    code, doc = cache(["--recheck"], capsys)
    assert code == 3 and "page 1 has no text" in doc["not_checked_items"][0]["reason"], doc


def test_recheck_of_a_missing_repository_is_not_ok(home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ARTICLE_REPOSITORY", str(tmp_path / "typo"))
    code, doc = cache(["--recheck"], capsys)
    assert code != 0 and doc["status"] != "ok", doc


def test_set_aside_of_a_file_that_is_open_elsewhere_says_so(home, capsys, monkeypatch):
    from pathlib import Path
    folder = store(home, {DOI: (SUPP, TITLE)})

    def locked(self, *a, **k):
        raise PermissionError("in use")
    monkeypatch.setattr(Path, "unlink", locked)
    code, doc = cache(["--set-aside", DOI], capsys)
    assert code == 0 and doc["status"] == "set_aside" and "could not be removed" in doc["note"], doc
    assert len(list(folder.iterdir())) == 1 and Path(doc["path"]).read_bytes() == SUPP


def zotero_with_title(folder, title, pdfs):
    import sqlite3
    make_zotero(folder, DOI, pdfs)
    con = sqlite3.connect(folder / "zotero.sqlite")
    con.execute("INSERT INTO fields VALUES (1, 'title')")
    con.execute("INSERT INTO itemDataValues VALUES (2, ?)", (title,))
    con.execute("INSERT INTO itemData VALUES (1, 1, 2)")
    con.commit()
    con.close()
    return folder


@pytest.mark.parametrize("title,heading,found", [
    (f"Retraction notice to: {TITLE}", "Retraction Notice", True),
    (f"Correction to: {TITLE}", f"Correction to: {TITLE}", True),
    ("Withdrawal: A Review of the Construct", "Withdrawal: A Review of the Construct", True),
    (TITLE, "Retraction Notice", False)])
def test_a_notice_kept_in_zotero_under_its_own_doi_is_returned(net, home, capsys, monkeypatch, tmp_path,
                                                               title, heading, found):
    """Release check 2026-12-22: 15 notices in a real library were refused though the DOI
    was the notice's own. Zotero knows the title."""
    z = zotero_with_title(tmp_path / "z", title, [pdf(heading, DOI)])
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    _, (doc,), _ = run_find([DOI], capsys)
    assert doc["found"] is found and (doc["source"] == "zotero") is found, doc
    _, doc = cache([DOI], capsys)
    assert (doc["status"] == "hit") is found, doc
