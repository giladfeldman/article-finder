"""Identity verdicts on synthetic PDFs, with each available text extractor."""
from __future__ import annotations

import shutil

import af_identity as ai
import af_repo
import pdfgen
import pytest

DOI = "10.1234/synthetic.0003"
TITLE = "Careful verification of downloaded article files"
EXTRACTORS = ["pypdf"] + (["pdftotext"] if shutil.which("pdftotext") else [])


@pytest.mark.parametrize("ex", EXTRACTORS)
def test_ok_by_doi(ex):
    v = ai.check_identity(pdfgen.article_pdf(DOI, TITLE), DOI, extractor=ex)
    assert v.verdict == ai.OK and v.method == "doi"


@pytest.mark.parametrize("ex", EXTRACTORS)
def test_ok_by_title_when_no_doi_printed(ex):
    v = ai.check_identity(pdfgen.article_pdf(None, TITLE), DOI, TITLE, extractor=ex)
    assert v.verdict == ai.OK and v.method == "title"


@pytest.mark.parametrize("ex", EXTRACTORS)
def test_wrong_article(ex):
    data = pdfgen.article_pdf("10.9999/other.paper.7", "Sea birds of the northern coast")
    v = ai.check_identity(data, DOI, TITLE, extractor=ex)
    assert v.verdict == ai.WRONG and v.printed_dois == ["10.9999/other.paper.7"]


def test_truncated():
    v = ai.check_identity(pdfgen.truncated(pdfgen.article_pdf(DOI, TITLE)), DOI)
    assert v.verdict == ai.TRUNCATED


def test_unreadable():
    junk = b"%PDF-1.4\n" + b"\x00garbage" * 2000 + b"\n%%EOF\n"
    v = ai.check_identity(junk, DOI, extractor="pypdf")
    assert v.verdict == ai.UNREADABLE


def test_unverified_without_extractor():
    v = ai.check_identity(pdfgen.article_pdf(DOI, TITLE), DOI, extractor=None)
    assert v.verdict == ai.UNVERIFIED and "pypdf" in v.detail


def test_unverified_without_doi_or_title():
    v = ai.check_identity(pdfgen.make_pdf(["No identifiers here at all"]), DOI, None)
    assert v.verdict == ai.UNVERIFIED


@pytest.mark.parametrize("data,ok", [
    (b"", False),
    (pdfgen.html_as_pdf(), False),
    (b"%PDF-1.4 tiny", False),
    (pdfgen.article_pdf(DOI, TITLE), True),
])
def test_format_check(data, ok):
    assert ai.check_format(data)[0] is ok


@pytest.mark.parametrize("raw,doi", [
    ("10.1234/ABC", "10.1234/abc"),
    ("https://doi.org/10.1234/abc", "10.1234/abc"),
    ("DOI:10.1234/abc.", "10.1234/abc"),
    ("\ufeff10.1234/abc", "10.1234/abc"),
    ("https://doi.org/10.1234%2Fabc", "10.1234/abc"),
    ("https://doi.org/10.1234/abc?utm_source=mail", "10.1234/abc"),
    ("https://doi.org/10.1234/abc#sec1", "10.1234/abc"),
    ("https://doi.org/10.1234/abc?a=1#x", "10.1234/abc"),
    ("10.1234/abc,", "10.1234/abc"),
    ("10.1234/abc;", "10.1234/abc"),
    ("​10.1234/abc", "10.1234/abc"),
    ("10.1234/ab­c", "10.1234/abc"),
    ("10.1234/a‐b", "10.1234/a-b"),
    ("10.1234/a	b", None),
    ("not a doi", None),
    ("10.1234", None),
    ("10.1/abc", None),
    ("10.1234 /abc", None),
])
def test_normalize_doi(raw, doi):
    assert af_repo.normalize_doi(raw) == doi


def test_filename_stem_is_windows_safe():
    stem = af_repo.doi_to_stem("10.1002/(sici)1097-0258:<x>?")
    assert not any(c in stem for c in '<>:"\\|?*/')


def test_two_different_dois_never_share_a_file_name():
    """'/' -> '__' and forbidden characters -> '_' are lossy; a collision would make one
    article overwrite another and the index serve it under both DOIs."""
    dois = ["10.1234/a/b", "10.1234/a__b", "10.1234/a<b", "10.1234/a_b", "10.1234/a>b",
            "10.1234/a:b", "10.1234/a?b"]
    stems = [af_repo.doi_to_stem(d) for d in dois]
    assert len(set(stems)) == len(dois), stems
    assert af_repo.doi_to_stem("10.1371/journal.pmed.0020124") == "10.1371__journal.pmed.0020124"


# ── title evidence against a different DOI printed on page 1 (d-e47480) ────
@pytest.mark.parametrize("ex", EXTRACTORS)
def test_title_match_with_a_different_doi_on_page_1_is_unverified(ex):
    """A comment, erratum, reply or preprint can share the title and print its own DOI.
    Owner decision 2026-12-09: title words alone then give 'unverified', never 'ok'."""
    data = pdfgen.article_pdf(None, TITLE, extra_dois=["10.9999/comment.on.it"])
    v = ai.check_identity(data, DOI, TITLE, extractor=ex)
    assert v.verdict == ai.UNVERIFIED, v
    assert "10.9999/comment.on.it" in v.detail and "%" in v.detail
    assert v.printed_dois == ["10.9999/comment.on.it"]


def test_title_match_with_several_other_dois_names_them_all(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages",
                        lambda data, n, ex: [f"{TITLE}\ndoi: 10.9999/a.1\nsee 10.8888/b.2", ""])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "10.9999/a.1" in v.detail and "10.8888/b.2" in v.detail


def test_title_on_page_2_after_a_cover_sheet_is_ok(monkeypatch):
    """Why the title score keeps reading pages 1-2: repository cover sheets put the
    article's own first page on page 2. Page 1 prints no DOI here, so the title stands."""
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "Downloaded from an institutional repository. Terms of use apply.", f"{TITLE}\nA. Author"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.OK and v.method == "title", v


def test_title_on_page_2_with_other_doi_on_page_1_is_unverified(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "Preprint cover page https://doi.org/10.31234/osf.io/abcde", f"{TITLE}\nA. Author"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "10.31234/osf.io/abcde" in v.detail, v


# d-55a6e5: the requested DOI printed only on page 2 (e.g. in a comment's references) while
# page 1 prints a different DOI is the same case as the title rule: unconfirmed, not ok.
def test_requested_doi_only_on_page_2_with_other_doi_on_page_1_is_unverified(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "Comment on a recent paper\nhttps://doi.org/10.9999/comment.2",
        f"References\n1. Earlier work. https://doi.org/{DOI}"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, None, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "10.9999/comment.2" in v.detail, v


def test_requested_doi_on_page_1_is_ok_even_with_other_dois(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        f"https://doi.org/{DOI}\nData: https://doi.org/10.5281/zenodo.123", "body"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, None, extractor="pypdf")
    assert v.verdict == ai.OK, v


def test_requested_doi_on_page_2_after_a_doi_free_cover_sheet_is_ok(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "Downloaded from the university repository", f"https://doi.org/{DOI}\n{TITLE}"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, None, extractor="pypdf")
    assert v.verdict == ai.OK, v


# afp-review round 2 (opus seat): a different DOI printed on page 1 but broken at the
# slash or at "10." was invisible to the "page 1 prints another DOI" rule, so a title match
# read ok. Class: a printed DOI the scanner cannot see.
@pytest.mark.parametrize("page", [
    f"{TITLE}\nReply\nhttps://doi.org/10.1177/\n0956797620912345",
    f"{TITLE}\nReply 10.\n1177/0956797620912345",
    f"{TITLE}\nReply https://doi.org/10.1177/  \n  0956797620912345",
])
def test_other_doi_broken_across_lines_on_page_1_blocks_a_title_ok(monkeypatch, page):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [page, ""])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), "10.1177/0956797619999999", TITLE,
                          extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "10.1177/0956797620912345" in v.printed_dois, v


# A different, shorter DOI followed by a line that starts with a digit (date, page number)
# must not read as the longer requested DOI.
def test_requested_doi_is_not_matched_across_a_mid_token_line_break():
    assert not ai._prints_doi("DOI: 10.7554/eLife.1234\n5 June 2015", "10.7554/elife.12345")
    assert ai._prints_doi("DOI: 10.7554/eLife.\n12345", "10.7554/elife.12345")
    assert ai._prints_doi("DOI: 10.7554/\neLife.12345", "10.7554/elife.12345")


# d-0e69ee (owner decisions 2026-12-09): a requested DOI seen only on page 2 confirms the
# article only if the known title matches; a title match with no page-1 DOI stays ok even
# when page 2 prints other DOIs (a reference list).
def test_page_2_doi_with_a_known_title_that_does_not_match_is_unverified(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "A short commentary on replication", f"References\n1. https://doi.org/{DOI}"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.UNVERIFIED and "page 2" in v.detail, v


def test_page_2_doi_with_no_known_title_stays_ok(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        "Downloaded from the university repository", f"https://doi.org/{DOI}"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, None, extractor="pypdf")
    assert v.verdict == ai.OK, v


def test_title_match_with_other_dois_only_on_page_2_stays_ok(monkeypatch):
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [
        f"{TITLE}\nA. Author", "References\n1. https://doi.org/10.1037/xyz0000001"])
    v = ai.check_identity(pdfgen.article_pdf(None, "x y z"), DOI, TITLE, extractor="pypdf")
    assert v.verdict == ai.OK, v
