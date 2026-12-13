"""Host spellings that must not slip past the link-out list (afp-review 2026-12-10)."""
from __future__ import annotations

import af_policy
import pytest


@pytest.mark.parametrize("url", [
    "https://papers.ssrn.com./sol3/Delivery.cfm?abstractid=1",
    "https://PAPERS.SSRN.COM:443/x.pdf",
    "https://pmc.ncbi.nlm.nih.gov./articles/PMC1234567/pdf/",
    "https://europepmc.org./articles/PMC1234567?pdf=render",
    "https://www.ncbi.nlm.nih.gov/PMC/articles/PMC1234567/pdf/",
    "https://www.biorxiv.org./content/10.1101/2020.01.02.123456v1.full.pdf",
])
def test_link_out_hosts_are_matched_however_spelled(url):
    assert af_policy.link_out(url) is not None


@pytest.mark.parametrize("url", [
    "https://europepmc.org.evil.example/x", "https://notssrn.com/x",
    "https://ndownloader.figshare.com/files/1", "https://pmc-oa-opendata.s3.amazonaws.com/PMC1.1/PMC1.1.pdf",
])
def test_allowed_hosts_are_not_caught(url):
    assert af_policy.link_out(url) is None
