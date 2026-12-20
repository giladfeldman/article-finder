"""The shipped tree must not carry personal paths, private-project names,
excluded access routes, or silent exception swallowing.

The deny patterns are assembled from fragments so this file does not match
itself. The scan is proven to work by planting a canary in a temporary copy.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from conftest import ROOT

J = "".join
DENY = [
    (J(["~/", r"\.cl", "aude"]) + r"(?!/skills\b)", "personal agent folder other than the skills folder"),
    (J([r"\.cl", "aude/skills/"]) + r"(?!article-finder\b)[\w.-]", "another skill's folder"),
    (r"\b[A-Za-z]:[/\\]+" + J(["Us", "ers"]) + r"\b", "absolute Windows user path"),
    (r"\b" + J(["fil", "in"]) + r"\b", "personal user name"),
    (J(["Drop", "box"]), "personal sync folder"),
    (r"\b" + J(["Vi", "be"]) + r"\b", "private workspace name"),
    (J(["VIBE", "_ROOT"]), "private workspace variable"),
    (r"(?<![\w-])" + J(["_sha", "red"]) + r"\b", "private shared folder"),
    (J(["mc", "p__"]), "agent-specific tool name"),
    (J(["AskUser", "Question"]), "agent-specific tool name"),
    (J(["scraper", "api"]), "excluded route"),
    (J(["scholar", r"\.google"]), "excluded route"),
    (J(["curl", "_cffi"]), "excluded route"),
    (J(["research", "gate"]), "excluded route"),
    (J(["play", "wright"]), "excluded route"),
    (J(["ez", "proxy"]), "excluded route"),
    (J(["ui", "bk"]), "private institution"),
    (J(["doc", "pluck"]) + "|" + J(["science", "arena"]) + "|" + J(["citation", "guard"]) + "|"
     + J(["esci", "mate"]) + "|" + J(["sci", "meto"]) + "|" + J(["esci", "check"]) + "|"
     + J(["meta", "esci"]) + "|" + J(["behavior", "sim"]) + "|" + J(["metamis", "citations"]) + "|"
     + J(["survey", "volt"]) + "|" + J(["free", "ai", "setup"]), "private project name"),
    (r"except\b[^\n]*:\s*(#[^\n]*)?\n\s*pass\b|except\b[^\n]*:\s*pass\b", "silently swallowed exception"),
]
# Local, gitignored entries that never ship (the installers copy named files only).
# TODO.md is the maintainer's local issue list and communications/ the maintainer's local inbox;
# both are in .gitignore. test_every_plain_gitignore_entry_is_skipped keeps this set in step with it.
SKIP_DIRS = {".git", "_export", "tmp", ".venv", "__pycache__", ".pytest_cache", ".claude", ".ruff_cache",
             "TODO.md", "communications", ".env"}
TEXT_SUFFIXES = {".py", ".md", ".sh", ".ps1", ".toml", ".cff", ".txt", ".cfg", ".json", ".yml",
                 ".yaml", ".env", ""}


def shipped_files(root: Path):
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in ("LICENSE", ".gitignore"):
            yield path


def scan(root: Path) -> list[str]:
    hits = []
    compiled = [(re.compile(p, re.IGNORECASE if "private project" in why or "route" in why else 0), why)
                for p, why in DENY]
    for path in shipped_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        for rx, why in compiled:
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"{path.relative_to(root)}:{line}: {why}: {m.group(0)[:40]!r}")
    return hits


def test_shipped_tree_is_clean():
    hits = scan(ROOT)
    assert hits == [], "\n".join(hits)


def test_scan_catches_a_planted_canary(tmp_path):
    copy = tmp_path / "copy"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(*SKIP_DIRS))
    assert scan(copy) == []
    canaries = [
        "path = 'C:" + "/Users/someone/x'",
        "x = '" + J(["scraper", "api"]) + "'",
        "try:\n    f()\nexcept Exception:\n    pass\n",
        "see ~/" + ".cl" + "aude/skills/" + "_sha" + "red/preflight.md",
        "uses " + J(["doc", "pluck"]),
    ]
    target = copy / "scripts" / "af_config.py"
    original = target.read_text(encoding="utf-8")
    for canary in canaries:
        target.write_text(original + "\n" + canary + "\n", encoding="utf-8")
        assert scan(copy), f"canary not caught: {canary!r}"
    target.write_text(original, encoding="utf-8")
    assert scan(copy) == []


def test_only_allow_listed_top_level_entries_ship():
    allowed = {"SKILL.md", "README.md", "LICENSE", "CITATION.cff", "CHANGELOG.md",
               "pyproject.toml", "install.sh", "install.ps1", "scripts", "references", "tests",
               ".gitignore", ".gitattributes", "uv.lock"}
    present = {p.name for p in ROOT.iterdir() if p.name not in SKIP_DIRS}
    assert present <= allowed, present - allowed


def test_every_plain_gitignore_entry_is_skipped():
    # A gitignored local folder (e.g. a maintainer's inbox) never ships, but if SKIP_DIRS lacks it
    # the scans above read it as shipped and go red on a clean release. Keep the two lists in step.
    entries = set()
    for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines():
        name = line.strip().strip("/")
        if name and not name.startswith("#") and not any(c in name for c in "*?[!/"):
            entries.add(name)
    assert entries, "no plain entries read from .gitignore"
    assert entries <= SKIP_DIRS, entries - SKIP_DIRS
