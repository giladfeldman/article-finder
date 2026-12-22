#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pypdf>=4.0"]
# ///
"""Add a PDF you already have to the local repository under its DOI.

    ingest_pdf.py "my paper.pdf" --doi 10.1371/journal.pmed.0020124
    ingest_pdf.py --batch list.tsv        (lines of "<pdf path><TAB><doi>"; '-' reads stdin)
    ingest_pdf.py paper.pdf --doi 10.x/y --dry-run

Copies the file (never moves it). Refuses: a file that is not a PDF; a PDF
whose first page prints other DOIs and not this one (unless --accept-mismatch);
and a DIFFERENT file when the DOI is already held (overwriting is never done).
Exit codes: 0 stored or already held; 1 refused, nothing changed; 2 error (also a
damaged repository entry for this DOI, or an unexpected failure).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import af_config
import af_identity
import af_repo
from af_config import EXIT_ERROR, EXIT_FOUND, EXIT_NOT_FOUND, ConfigError


def ingest(pdf: Path, raw_doi: str, repo: af_repo.Repository, *, dry_run: bool,
           accept_mismatch: bool) -> dict:
    out = {"file": str(pdf), "input_doi": raw_doi}
    doi = af_repo.normalize_doi(raw_doi)
    if not doi:
        return {**out, "status": "error", "exit_code": EXIT_ERROR, "reason": "not a DOI"}
    out["doi"] = doi
    if not pdf.is_file():
        return {**out, "status": "error", "exit_code": EXIT_ERROR, "reason": "file not found"}
    data = pdf.read_bytes()
    if data.lstrip()[:5] != b"%PDF-":
        return {**out, "status": "refused", "exit_code": EXIT_NOT_FOUND,
                "reason": "not a PDF (no %PDF header; perhaps an HTML page saved as .pdf)"}
    ident = af_identity.check_identity(data, doi)
    out["identity"] = ident.to_dict()
    if ident.verdict == af_identity.WRONG and not accept_mismatch:
        return {**out, "status": "refused", "exit_code": EXIT_NOT_FOUND,
                "reason": f"looks like a different article ({ident.detail}); "
                          "use --accept-mismatch if you are sure"}
    if ident.verdict == af_identity.COMPANION and not accept_mismatch:
        return {**out, "status": "refused", "exit_code": EXIT_NOT_FOUND,
                "reason": f"{ident.detail}; use --accept-mismatch if this is the document you want "
                          "(for example when the DOI is the notice's own)"}
    if ident.verdict == af_identity.TRUNCATED:
        return {**out, "status": "refused", "exit_code": EXIT_NOT_FOUND, "reason": ident.detail}
    status, info = repo.lookup(doi)
    if status in af_repo.Repository.BROKEN:
        return {**out, "status": "error", "exit_code": EXIT_ERROR,
                "reason": f"the repository is damaged: {info['reason']}; fix or remove that "
                          "index entry first. Nothing was changed."}
    if status == "hit":
        held = Path(info["path"])
        if af_repo.file_sha256(held) == af_repo.file_sha256(pdf):
            return {**out, "status": "already_held", "exit_code": EXIT_FOUND, "path": str(held)}
        return {**out, "status": "refused", "exit_code": EXIT_NOT_FOUND,
                "reason": f"a different file is already held for {doi} at {held}; not overwritten"}
    if dry_run:
        return {**out, "status": "would_store", "exit_code": EXIT_FOUND}
    verdict = {af_identity.WRONG: "wrong_article_accepted",
               af_identity.COMPANION: "companion_file_accepted"}.get(ident.verdict, ident.verdict)
    dest = repo.add(doi, data, {"source": "local_file", "source_url": "", "final_url": "",
                                "title": "", "identity": verdict,
                                "identity_detail": ident.detail})
    return {**out, "status": "stored", "exit_code": EXIT_FOUND, "path": str(dest)}


def main(argv: list[str] | None = None) -> int:
    return af_config.run_main(_main, argv)


def _main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ingest_pdf.py", description="Add a local PDF to the repository.")
    p.add_argument("pdf", nargs="?", type=Path)
    p.add_argument("--doi")
    p.add_argument("--batch", help="TSV of '<pdf path>\\t<doi>' lines, or '-'")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--accept-mismatch", action="store_true",
                   help="store even if page 1 prints a different DOI, or opens as a "
                        "supplement, a correction notice or a review file")
    args = p.parse_args(argv)

    pairs: list[tuple[Path, str]] = []
    if args.batch:
        text = sys.stdin.read() if args.batch == "-" else Path(args.batch).read_text(encoding="utf-8-sig")
        for line in text.splitlines():
            line = line.lstrip("\ufeff")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 2:
                print(json.dumps({"status": "error", "line": line[:120],
                                  "reason": "expected '<pdf path><TAB><doi>'"}, ensure_ascii=False))
                pairs.append((Path(""), ""))
                continue
            pairs.append((Path(parts[0].strip()), parts[1].strip()))
    elif args.pdf and args.doi:
        pairs.append((args.pdf, args.doi))
    else:
        p.error("give '<pdf> --doi <doi>' or --batch FILE")

    try:
        root = af_config.ensure_repo_root(af_config.resolve_repo_root())
    except ConfigError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return EXIT_ERROR
    repo = af_repo.Repository.open(root.path)
    if repo.state == af_repo.STATE_CORRUPT:
        print(json.dumps({"status": "error", "repository": {**root.describe(), **repo.describe()},
                          "error": "repository index is corrupt; nothing was changed"}))
        return EXIT_ERROR

    codes = []
    for pdf, doi in pairs:
        if not doi:
            codes.append(EXIT_ERROR)
            continue
        try:
            res = ingest(pdf, doi, repo, dry_run=args.dry_run, accept_mismatch=args.accept_mismatch)
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not end the batch; exit 2
            res = {"file": str(pdf), "input_doi": doi, "status": "error", "exit_code": EXIT_ERROR,
                   "reason": f"{type(exc).__name__}: {exc}"}
        res["repository"] = root.describe()
        codes.append(res["exit_code"])
        print(json.dumps(res, ensure_ascii=False))
    return af_config.most_severe(codes)


if __name__ == "__main__":
    raise SystemExit(main())
