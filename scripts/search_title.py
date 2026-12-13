#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Find candidate DOIs for a title (and optional author/year). Downloads nothing.

    search_title.py "Why most published research findings are false" --author Ioannidis --year 2005

Asks Crossref and OpenAlex and prints up to 5 candidates from each with a
title-similarity score. Confirm the right one (title, authors, year, journal)
before passing its DOI to find_pdf.py.
Exit codes: 0 at least one candidate shares words with the title; 1 none
(candidates with title similarity 0.0 are listed but do not count); 3 a service
failed and nothing matching was listed; 2 error (also any unexpected failure).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import af_config
import af_http
import af_repo
import af_sources
from af_config import EXIT_ERROR, EXIT_FOUND, EXIT_INCOMPLETE, EXIT_NOT_FOUND, ConfigError
from af_http import FetchError, HttpClient

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


_STOPWORDS = frozenset(["the", "and", "for", "with", "from", "that", "this", "are", "was",
                        "were", "not", "but", "its", "into", "onto", "over", "under",
                        "about", "between"])


def _content_words(text: str) -> set[str]:
    """Words of 3+ letters minus the commonest English function words: two titles that only
    share "the" and "of" have nothing in common."""
    return {w.lower() for w in _WORD.findall(text or "")
            if len(w) >= 3 and w.lower() not in _STOPWORDS}


def similarity(a: str, b: str) -> float:
    sa = _content_words(a)
    sb = _content_words(b)
    return round(len(sa & sb) / len(sa | sb), 2) if sa and sb else 0.0


def crossref(http: HttpClient, title: str, author: str | None) -> list[dict]:
    q = f"query.bibliographic={urllib.parse.quote(title)}&rows=5"
    if author:
        q += f"&query.author={urllib.parse.quote(author)}"
    data = http.json(f"{af_http.BASE_URLS['crossref']}/works?{q}", polite=True)
    out = []
    for item in ((data or {}).get("message") or {}).get("items") or []:
        t = (item.get("title") or [""])[0]
        year = ((item.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        authors = [a.get("family", "") for a in item.get("author") or []][:4]
        out.append({"service": "crossref", "doi": af_repo.normalize_doi(item.get("DOI")),
                    "title": t, "year": year, "authors": authors,
                    "journal": (item.get("container-title") or [""])[0]})
    return out


def openalex(http: HttpClient, title: str, settings: dict[str, str]) -> list[dict]:
    url = af_sources.openalex_url(f"/works?search={urllib.parse.quote(title)}&per_page=5", settings)
    data = http.json(url, polite=True)
    out = []
    for item in (data or {}).get("results") or []:
        authors = [((a.get("author") or {}).get("display_name") or "")
                   for a in item.get("authorships") or []][:4]
        out.append({"service": "openalex", "doi": af_repo.normalize_doi(item.get("doi")),
                    "title": item.get("title") or "", "year": item.get("publication_year"),
                    "authors": authors,
                    "journal": (((item.get("primary_location") or {}).get("source") or {})
                                .get("display_name") or "")})
    return out


def main(argv: list[str] | None = None) -> int:
    return af_config.run_main(_main, argv)


def _main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="search_title.py", description="Find candidate DOIs for a title.")
    p.add_argument("title")
    p.add_argument("--author")
    p.add_argument("--year", type=int)
    args = p.parse_args(argv)
    try:
        email = af_config.require_email(af_config.load_settings())
    except ConfigError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return EXIT_ERROR
    settings = af_config.load_settings()
    settings["ACADEMIC_EMAIL"] = email
    http = HttpClient(email)
    found, failures, notes = [], [], []
    services = [("crossref", lambda: crossref(http, args.title, args.author))]
    # OpenAlex search counts against a daily allowance that, without a key, is meant
    # for casual use; title search uses it only with the user's own free key.
    if settings.get("OPENALEX_API_KEY"):
        services.append(("openalex", lambda: openalex(http, args.title, settings)))
    else:
        notes.append("searched Crossref only; set OPENALEX_API_KEY (free key from openalex.org) "
                     "to search OpenAlex too")
    for name, call in services:
        try:
            found.extend(call())
        except FetchError as exc:
            failures.append({"service": name, "state": exc.state, "reason": exc.reason})
    for c in found:
        c["title_similarity"] = similarity(args.title, c["title"])
        c["year_matches"] = None if args.year is None else (c["year"] == args.year)
    found = [c for c in found if c["doi"]]
    found.sort(key=lambda c: (-c["title_similarity"], c["service"]))
    # A candidate that shares no word with the title (similarity 0.0) is not a match:
    # listing only such candidates is "none found", not success.
    matching = [c for c in found if c["title_similarity"] > 0]
    code = EXIT_FOUND if matching else (EXIT_INCOMPLETE if failures else EXIT_NOT_FOUND)
    print(json.dumps({"query": vars(args), "candidates": found, "failures": failures,
                      "notes": notes, "exit_code": code,
                      "next_step": "confirm title, authors and year match, then run find_pdf.py <doi>"},
                     ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
