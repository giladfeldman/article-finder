"""URL safety checks: unsafe hosts are refused, DNS failures are reported as
network errors (never as "unsafe"). No real network: getaddrinfo is faked."""
from __future__ import annotations

import socket

import af_http
import pytest


def _fake_dns(answers):
    def getaddrinfo(host, *args, **kwargs):
        if host not in answers:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers[host], 0))]
    return getaddrinfo


@pytest.fixture
def dns(monkeypatch):
    monkeypatch.setattr(af_http, "ALLOW_PRIVATE_HOSTS", False)
    answers = {"public.example": "93.184.215.14", "inside.example": "10.0.0.5"}
    monkeypatch.setattr(socket, "getaddrinfo", _fake_dns(answers))
    return answers


def test_private_address_is_refused_as_unsafe(dns):
    with pytest.raises(af_http.UnsafeURL):
        af_http.assert_safe_url("https://inside.example/a.pdf")


def test_public_address_passes(dns):
    af_http.assert_safe_url("https://public.example/a.pdf")


def test_dns_failure_is_not_called_unsafe(dns):
    with pytest.raises(af_http.HostNotFound):
        af_http.assert_safe_url("https://gone.example/a.pdf")


def test_dns_failure_reported_as_network_error(dns):
    client = af_http.HttpClient("someone@example.org", sleep=lambda s: None)
    with pytest.raises(af_http.FetchError) as info:
        client.pdf("https://gone.example/a.pdf")
    assert info.value.state == af_http.ERROR
    assert "does not resolve" in str(info.value) and "unsafe" not in str(info.value)


def test_unsafe_url_still_says_unsafe(dns):
    client = af_http.HttpClient("someone@example.org", sleep=lambda s: None)
    with pytest.raises(af_http.FetchError) as info:
        client.pdf("https://inside.example/a.pdf")
    assert "unsafe" in str(info.value)
