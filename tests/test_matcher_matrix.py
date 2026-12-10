"""Parity matrix for the identifier matchers (extractor gate Q1).

Each row writes the SAME identifier one way a user, a reference manager or a web page
can write it; every row of a family must give the same answer."""
from __future__ import annotations

import af_finder
import af_repo
import af_sources
import pytest


def _doi_renderings(doi: str) -> list[str]:
    upper = doi.upper()
    return [
        doi,
        upper,
        f"https://doi.org/{doi}",
        f"HTTPS://DOI.ORG/{doi}",
        f"http://dx.doi.org/{doi}",
        f"https://www.doi.org/{doi}",
        f"doi.org/{doi}",
        f"doi:{doi}",
        f"DOI: {doi}",
        f"  {doi}  ",
        f"﻿{doi}",
        f"{doi}.",
        doi.replace("/", "%2F", 1),
    ]


@pytest.mark.parametrize("rendering", _doi_renderings("10.1037/xge0000123"))
def test_doi_normalisation_parity(rendering):
    assert af_repo.normalize_doi(rendering) == "10.1037/xge0000123"


ROUTERS = [
    (af_sources._ARXIV_DOI, "10.48550/arXiv.2301.01234", ("2301.01234",)),
    (af_sources._OSF_DOI, "10.31234/osf.io/ab12c", ("31234", "ab12c")),
    (af_sources._OSF_DOI, "10.17605/OSF.IO/XY9Z8", ("17605", "xy9z8")),
    (af_sources._ZENODO_DOI, "10.5281/zenodo.10432348", ("10432348",)),
]


@pytest.mark.parametrize(("pattern", "doi", "groups"), ROUTERS)
@pytest.mark.parametrize("variant", range(len(_doi_renderings("10.1/x"))))
def test_source_router_parity(pattern, doi, groups, variant):
    rendering = _doi_renderings(doi)[variant]
    normalised = af_repo.normalize_doi(rendering)
    match = pattern.match(normalised or "")
    assert match is not None, rendering
    assert match.groups() == groups


@pytest.mark.parametrize("rendering", [
    "PMID:12345678", "pmid:12345678", "PMID: 12345678", "PMID 12345678",
    "PMID12345678", "  PMID:12345678  ", "Pmid : 12345678",
])
def test_pmid_parity(rendering):
    match = af_finder._PMID.match(rendering)
    assert match is not None and match.group(1) == "12345678"


@pytest.mark.parametrize("not_pmid", ["PMID:", "PMID:12a", "PMC12345", "12345678x"])
def test_pmid_rejects(not_pmid):
    assert af_finder._PMID.match(not_pmid) is None


URL = "https://example.org/article.pdf"


@pytest.mark.parametrize("tag", [
    f'<meta name="citation_pdf_url" content="{URL}">',
    f"<meta name='citation_pdf_url' content='{URL}'>",
    f'<meta content="{URL}" name="citation_pdf_url">',
    f'<META NAME="citation_pdf_url" CONTENT="{URL}">',
    f'<meta name="citation_pdf_url" content="{URL}" />',
    f'<meta data-x="1" name="citation_pdf_url" lang="en" content="{URL}">',
    f'<meta\n  name="citation_pdf_url"\n  content="{URL}">',
])
def test_citation_pdf_url_parity(tag):
    found = {href for pattern in af_sources._META_PDF for href in pattern.findall(f"<head>{tag}</head>")}
    assert found == {URL}
