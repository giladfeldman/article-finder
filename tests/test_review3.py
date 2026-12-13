"""Review round 3 (consult findings, 2026-12-09): a service answer that lacks the field
every real answer carries is an error, never a clean "no results"; a response over the
size cap is refused, never cut; stdin batches are read as UTF-8 whatever the code page;
the unused Zotero lookup (a file handed back with no identity check) is gone."""
from __future__ import annotations

import os
import subprocess
import sys

import af_http
import af_zotero
import pytest
from conftest import SCRIPTS
from test_find_pdf import DOI, by_source, run_find


@pytest.mark.parametrize("service,path", [
    ("unpaywall", f"/unpaywall/{DOI}"),
    ("openalex", "/openalex/works/"),
    ("semantic_scholar", "/semantic_scholar/"),
    ("europe_pmc", "/europe_pmc_api/search"),
    ("doaj", "/doaj/search"),
])
def test_a_200_answer_without_the_expected_field_is_an_error_not_a_miss(net, home, capsys, service, path):
    net.json(path, {})
    code, (doc,), _ = run_find([DOI], capsys)
    state = by_source(doc)[service]
    assert state["state"] == "error" and "unexpected answer shape" in state["reason"], state
    assert code == 3


def test_a_response_over_the_size_cap_is_refused_not_cut(net, home, monkeypatch):
    monkeypatch.setattr(af_http, "MAX_BYTES", 100)
    net.pdf("/arxiv/big.pdf", b"%PDF-1.4\n" + b"x" * 500 + b"\n%%EOF\n")
    client = af_http.HttpClient("tester@example.org", min_interval=0)
    with pytest.raises(af_http.FetchError) as exc:
        client.request(net.url("arxiv", "/big.pdf"))
    assert exc.value.state == af_http.ERROR and "larger than" in str(exc.value)


def test_a_response_at_the_size_cap_is_accepted(net, home, monkeypatch):
    body = b"%PDF-1.4\n" + b"x" * 91
    monkeypatch.setattr(af_http, "MAX_BYTES", len(body))
    net.pdf("/arxiv/ok.pdf", body)
    client = af_http.HttpClient("tester@example.org", min_interval=0)
    assert client.request(net.url("arxiv", "/ok.pdf"))[0] == body


@pytest.mark.parametrize("script", ["cache_check.py", "find_pdf.py"])
def test_stdin_batch_is_read_as_utf8_with_bom_under_a_legacy_code_page(home, script):
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0",
               # The subprocess cannot use the fixture server: send every request to a
               # closed local port so the test stays offline and fast.
               HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9", NO_PROXY="")
    for var in ("http_proxy", "https_proxy", "no_proxy"):
        env.pop(var, None)
    # PYTHONIOENCODING is ignored by -I, so name the stdin encoding the way a Windows pipe gets it
    proc = subprocess.run([sys.executable, "-X", "utf8=0", str(SCRIPTS / script), "--batch", "-"],
                          input=b"\xef\xbb\xbf10.1234/syn.review3\n", capture_output=True,
                          env=env, timeout=60, check=False)
    out = proc.stdout.decode("utf-8", "replace")
    assert "not a DOI" not in out and "ï»¿" not in out, out + proc.stderr.decode("utf-8", "replace")


def test_zotero_has_no_unchecked_lookup():
    assert not hasattr(af_zotero, "lookup")
