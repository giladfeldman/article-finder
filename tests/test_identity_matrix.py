"""Parity matrix for the two matchers the identity check uses (extractor gate Q1):
the requested DOI printed on pages 1-2, and the title's words. Each row renders the
SAME fact one way a PDF text extractor can produce it; every row must give the same
verdict. Text is injected directly (extract_pages is replaced), so no PDF is needed."""
from __future__ import annotations

import af_identity as ai
import pdfgen
import pytest

DOI = "10.1234/abc-def.2020.05"
TITLE = "Moral judgments of financial decisions under uncertainty"
PDF = pdfgen.article_pdf(None, "placeholder text for a structurally valid file")


def verdict(monkeypatch, page1: str, title: str | None = None, page2: str = "") -> ai.Identity:
    monkeypatch.setattr(ai, "extract_pages", lambda data, n, ex: [page1, page2])
    return ai.check_identity(PDF, DOI, title, extractor="pypdf")


DOI_RENDERINGS = {
    "plain": f"{DOI}",
    "doi: prefix": f"doi: {DOI}",
    "DOI uppercase prefix": f"DOI:{DOI}",
    "https resolver": f"https://doi.org/{DOI}",
    "dx resolver": f"http://dx.doi.org/{DOI}",
    "uppercase DOI": DOI.upper(),
    "trailing period": f"Available at {DOI}.",
    "trailing comma": f"({DOI}),",
    "trailing semicolon": f"{DOI};",
    "line break inside": "10.1234/abc-\ndef.2020.05",
    "space after slash": "10.1234/ abc-def.2020.05",
    "unicode hyphen U+2010": DOI.replace("-", "\u2010"),
    "non-breaking hyphen U+2011": DOI.replace("-", "\u2011"),
    "en dash U+2013": DOI.replace("-", "\u2013"),
    "soft hyphen inserted": "10.1234/abc-\u00addef.2020.05",
    "url-encoded slash": "https://doi.org/10.1234%2Fabc-def.2020.05",
    "on page 2 only": None,
}


@pytest.mark.parametrize("name", list(DOI_RENDERINGS))
def test_requested_doi_found_in_every_rendering(monkeypatch, name):
    shown = DOI_RENDERINGS[name]
    v = (verdict(monkeypatch, "Header text", None, page2=f"doi: {DOI}") if shown is None
         else verdict(monkeypatch, f"Journal of Tests 12(3)\n{shown}\nAbstract text"))
    assert v.verdict == ai.OK and v.method == "doi", (name, v)


@pytest.mark.parametrize("name", ["plain", "uppercase DOI", "unicode hyphen U+2010", "trailing period"])
def test_other_doi_is_wrong_article_in_every_rendering(monkeypatch, name):
    other = "10.9999/zzz-yyy.2019.01"
    shown = DOI_RENDERINGS[name].replace(DOI, other).replace(DOI.upper(), other.upper()).replace(
        DOI.replace("-", "\u2010"), other.replace("-", "\u2010"))
    v = verdict(monkeypatch, f"Journal\n{shown}\nAbstract")
    assert v.verdict == ai.WRONG, (name, v)


TITLE_RENDERINGS = {
    "plain": TITLE,
    "all caps": TITLE.upper(),
    "line breaks": TITLE.replace(" under ", "\nunder\n"),
    "fi/fl ligatures": TITLE.replace("fi", "\ufb01"),
    "hyphenated line end": TITLE.replace("financial", "finan-\ncial"),
    "curly punctuation around": f"\u201c{TITLE}\u201d",
    "accented letters in text": TITLE.replace("decisions", "d\u00e9cisions").replace("d\u00e9", "de"),
}


@pytest.mark.parametrize("name", list(TITLE_RENDERINGS))
def test_title_found_in_every_rendering(monkeypatch, name):
    v = verdict(monkeypatch, f"{TITLE_RENDERINGS[name]}\nA. Author\nAbstract", TITLE)
    assert v.verdict == ai.OK and v.method == "title", (name, v)


def test_title_with_combining_accent_matches_precomposed(monkeypatch):
    title = "Pr\u00e9diction des d\u00e9cisions \u00e9conomiques chez les \u00e9tudiants"
    page = "Pre\u0301diction des de\u0301cisions e\u0301conomiques chez les e\u0301tudiants"
    v = verdict(monkeypatch, page, title)
    assert v.verdict == ai.OK, v


@pytest.mark.parametrize("tail", ["x", "9", ".5", "-b", "_b", ";2", "/2"])
def test_requested_doi_that_is_a_prefix_of_the_printed_doi_is_wrong_article(monkeypatch, tail):
    """The requested DOI as a bare substring of a LONGER printed DOI is another article."""
    v = verdict(monkeypatch, f"Journal of Tests\nhttps://doi.org/{DOI}{tail}\nAbstract")
    assert v.verdict == ai.WRONG, (tail, v)


def test_requested_doi_not_matched_inside_a_longer_digit_run(monkeypatch):
    v = verdict(monkeypatch, f"Journal\n9{DOI}\nAbstract")
    assert v.verdict != ai.OK, v
