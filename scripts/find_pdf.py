#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pypdf>=4.0"]
# ///
"""Find a legal open-access PDF of an article by DOI (or PMID) and store it in
the local article repository.

    find_pdf.py 10.1371/journal.pmed.0020124
    find_pdf.py "https://doi.org/10.1371/journal.pmed.0020124" --pretty
    find_pdf.py PMID:<pubmed id>
    find_pdf.py --batch dois.txt          (one identifier per line; '-' reads stdin)
    find_pdf.py 10.xxxx/yyyy --dry-run    (list links, download nothing)
    find_pdf.py --set-email you@example.org

Prints one JSON object per identifier on stdout (one line each in batch mode).
Exit codes: 0 found, 1 not found (every source answered no), 3 incomplete
(nothing found and some source was blocked, failed or skipped), 2 error.
A batch exits with its most severe item code (2 > 3 > 1 > 0).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import af_config
from af_config import EXIT_ERROR, EXIT_FOUND
from af_finder import Finder, Options, Result


def iter_batch(path: str):
    """Identifiers from a file (UTF-8, with or without BOM) or stdin."""
    if path == "-":
        lines = sys.stdin.read().splitlines()
    else:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    for line in lines:
        item = line.strip().lstrip("\ufeff").strip()
        if item and not item.startswith("#"):
            yield item


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="find_pdf.py",
                                description="Find a legal open-access PDF by DOI or PMID.")
    p.add_argument("identifier", nargs="?", help="DOI, DOI URL, or PMID:<number>")
    p.add_argument("--batch", help="file with one identifier per line, or '-' for stdin")
    p.add_argument("--output", type=Path,
                   help="save PDFs into this folder instead of the repository (not indexed)")
    p.add_argument("--dry-run", action="store_true", help="list PDF links, download nothing")
    p.add_argument("--try-publisher-urls", action="store_true",
                   help="also try the publisher's own pages and guessed PDF addresses "
                        "(off by default; usually works only on a campus network)")
    p.add_argument("--no-zotero", action="store_true", help="do not look in the Zotero library")
    p.add_argument("--no-log", action="store_true", help="do not append to events.jsonl")
    p.add_argument("--set-email", metavar="EMAIL",
                   help="save the contact email for Unpaywall, Crossref and OpenAlex, then exit")
    p.add_argument("--pretty", action="store_true", help="indent the JSON")
    return p


def emit(data: dict, pretty: bool) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2 if pretty else None), flush=True)


def summary_line(res: Result) -> str:
    repo = res.repository
    where = f"repository {repo.get('root')} ({repo.get('chosen_by')})"
    if res.found:
        return f"{res.status}: {res.path} via {res.source}; {where}"
    return f"{res.status}: {res.doi or res.input}; {where}"


def main(argv: list[str] | None = None) -> int:
    return af_config.run_main(_main, argv)


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.set_email:
        if not af_config.is_valid_email(args.set_email):
            emit({"status": "error", "error": f"not a valid email: {args.set_email!r}"}, args.pretty)
            return EXIT_ERROR
        path = af_config.save_setting("ACADEMIC_EMAIL", args.set_email.strip())
        emit({"status": "saved", "config_file": str(path)}, args.pretty)
        return EXIT_FOUND
    if not args.identifier and not args.batch:
        build_parser().print_usage(sys.stderr)
        emit({"status": "error", "error": "give an identifier or --batch FILE"}, args.pretty)
        return EXIT_ERROR

    settings = af_config.load_settings()
    root = af_config.resolve_repo_root(settings)
    finder = Finder(settings, root)
    opts = Options(dry_run=args.dry_run, output_dir=args.output,
                   try_publisher_urls=args.try_publisher_urls,
                   use_zotero=not args.no_zotero, log_events=not args.no_log)

    if args.batch:
        try:
            items = list(iter_batch(args.batch))
        except (OSError, UnicodeDecodeError) as exc:
            emit({"status": "error", "error": f"cannot read batch input: {exc}"}, args.pretty)
            return EXIT_ERROR
        codes = []
        for item in items:
            try:
                res = finder.find(item, opts)
            except Exception as exc:  # noqa: BLE001 - one bad item must not end the batch; reported as error
                res = Result(input=item, error=f"{type(exc).__name__}: {exc}",
                             repository=root.describe())
            codes.append(res.exit_code)
            emit(res.to_dict(), False)
            af_config.note(summary_line(res))
            if res.exit_code == EXIT_ERROR and res.error and "email" in res.error.lower():
                break   # a missing email fails every item; stop after the first
        code = af_config.most_severe(codes)
        af_config.note(f"batch: {len(codes)} item(s), exit code {code}")
        return code

    try:
        res = finder.find(args.identifier, opts)
    except Exception as exc:  # noqa: BLE001 - reported as status error, exit 2
        res = Result(input=args.identifier, error=f"{type(exc).__name__}: {exc}",
                     repository=root.describe())
    emit(res.to_dict(), args.pretty)
    af_config.note(summary_line(res))
    return res.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
