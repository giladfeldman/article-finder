"""Parity matrix for the matchers added in 1.1.0 (extractor gate Q1): versioned DOIs,
PMC id in a link, the not-a-PDF link filter, the PMC Cloud listing key."""
from __future__ import annotations

import af_identity
import af_policy
import af_repo
import af_sources
import pytest

OSF_RENDER = ["{d}", "{d}".upper(), "https://doi.org/{d}", "doi:{d}", "  {d}  ", "{d}."]


def _render(tpl: str, doi: str) -> str:
    return tpl.format(d=doi) if "{d}" in tpl and tpl != "{d}".upper() else doi.upper()


@pytest.mark.parametrize("tpl", OSF_RENDER)
@pytest.mark.parametrize(("doi", "base", "vers"), [
    ("10.31222/osf.io/5qbxe_v1", "10.31222/osf.io/5qbxe", True),
    ("10.17605/osf.io/gf8rc_v12", "10.17605/osf.io/gf8rc", True),
    ("10.31222/osf.io/5qbxe", "10.31222/osf.io/5qbxe", False),
    ("10.6084/m9.figshare.12908282.v1", "10.6084/m9.figshare.12908282", True),
    ("10.6084/m9.figshare.12908282", "10.6084/m9.figshare.12908282", False),
])
def test_versioned_doi_parity(tpl, doi, base, vers):
    normalised = af_repo.normalize_doi(_render(tpl, doi))
    assert af_identity.unversioned_doi(normalised) == base
    assert (normalised != base) is vers
    for pat, key in ((af_sources._OSF_DOI, "osf.io"), (af_sources._FIGSHARE_DOI, "figshare")):
        if key in doi:
            assert pat.match(normalised), normalised


@pytest.mark.parametrize("doi", ["10.1101/2020.01.02.123456", "10.1101/123456"])
def test_biorxiv_matches(doi):
    assert af_sources._BIORXIV_DOI.match(doi)


@pytest.mark.parametrize("doi", ["10.1101/12345", "10.1101/2020.1.2.3", "10.1101/2020.01.02.123456v2", "10.1102/123456"])
def test_biorxiv_rejects(doi):
    assert not af_sources._BIORXIV_DOI.match(doi)


@pytest.mark.parametrize("url", [
    "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/",
    "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/pdf/",
    "https://PMC.NCBI.NLM.NIH.GOV/articles/pmc1234567",
    "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC1234567/",
    "https://europepmc.org/article/PMC/PMC1234567",
    "https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC1234567&blobtype=pdf",
])
def test_pmcid_from_url_parity(url):
    assert af_policy.pmcid_from_url(url) == "PMC1234567"


@pytest.mark.parametrize("url", ["https://example.org/articles/PMC1234567/", "https://pmc.ncbi.nlm.nih.gov/about/"])
def test_pmcid_from_url_rejects(url):
    assert af_policy.pmcid_from_url(url) is None


@pytest.mark.parametrize("url", ["https://doi.org/10.1/x", "http://dx.doi.org/10.1/x", "HTTPS://DOI.ORG/10.1/x",
                                  "https://www.osti.gov/biblio/123", "http://osti.gov/biblio/123"])
def test_not_pdf_link_matches(url):
    assert af_sources._S2_NOT_PDF.match(url)


@pytest.mark.parametrize("url", ["https://example.org/a.pdf", "https://www.osti.gov/servlets/purl/123"])
def test_not_pdf_link_rejects(url):
    assert not af_sources._S2_NOT_PDF.match(url)


@pytest.mark.parametrize("xml", ["<Key>a/b.pdf</Key>", "<Contents><Key>a/b.pdf</Key><Size>1</Size></Contents>"])
def test_s3_key_parity(xml):
    assert af_sources._S3_KEY.findall(xml) == ["a/b.pdf"]
