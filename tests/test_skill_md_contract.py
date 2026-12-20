"""SKILL.md tells the agent what some source reports MEAN. Each such claim is pinned here to the
output it relies on, so the instructions and the code cannot drift apart.

Found in the 1.1.1 release review: the draft said "Crossref and Unpaywall both 404 = not
registered", but both answer 404 for a valid DataCite DOI (arXiv, Zenodo, OSF), so a valid DOI
would have been called mistyped.
"""
from __future__ import annotations

import re

from conftest import ROOT, by_source, run_find

REGISTRATION_SOURCES = ("crossref", "datacite", "jalc")


def not_registered_paragraph(text: str) -> str:
    m = re.search(r"\n\n(If the `crossref`.*?)\n\n", text, re.S)
    return m.group(1) if m else ""


def check_skill_md(text: str) -> list[str]:
    problems = []
    para = not_registered_paragraph(text)
    if not para:
        problems.append("no paragraph that starts 'If the `crossref`'")
    named = set(re.findall(r"`([a-z_]+)`", para)) & {"crossref", "datacite", "jalc", "unpaywall"}
    if named != set(REGISTRATION_SOURCES):
        problems.append(f"not-registered rule names {sorted(named)}, expected {list(REGISTRATION_SOURCES)}")
    if "is not a swap" not in text:
        problems.append("rule 2 does not exempt a file the script returns for the requested DOI")
    return problems


def test_skill_md_registration_rule_and_swap_exemption():
    assert check_skill_md((ROOT / "SKILL.md").read_text(encoding="utf-8")) == []


def test_unregistered_doi_is_404_at_all_three_registration_sources(net, home, capsys):
    # The fixture server answers 404 for every route not set up: a DOI no agency knows.
    code, (doc,), _ = run_find(["10.5555/not.registered.0001"], capsys)
    sources = by_source(doc)
    for name in REGISTRATION_SOURCES:
        assert "HTTP 404" in sources[name]["reason"], (name, sources[name])
    assert code != 0


def test_datacite_doi_is_404_at_crossref_but_not_at_datacite(net, home, capsys):
    ddoi = "10.5555/datacite.registered.0001"
    net.json(f"/datacite/dois/{ddoi}", {"data": {"attributes": {
        "titles": [{"title": "A dataset paper"}], "url": "https://repository.example/landing"}}})
    _, (doc,), _ = run_find([ddoi], capsys)
    sources = by_source(doc)
    assert "HTTP 404" in sources["crossref"]["reason"]          # Crossref alone would mislead
    assert "HTTP 404" not in sources["datacite"]["reason"]      # the rule's discriminator
    assert sources["jalc"]["applicable"] is False                # JaLC not asked once DataCite knows it
