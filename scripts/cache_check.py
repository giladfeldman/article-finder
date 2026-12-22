#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pypdf>=4.0"]
# ///
"""Check whether an article is already in the local repository (and, unless
--no-zotero, in your Zotero library). Makes no network requests.

    cache_check.py 10.1371/journal.pmed.0020124
    cache_check.py --batch dois.txt       ('-' reads stdin)
    cache_check.py --stats
    cache_check.py --recheck              (list stored files that are only a supplement,
                                          a correction notice or a review file)
    cache_check.py --set-aside <DOI>      (move that stored file to quarantine/)
    cache_check.py --init                 (create the repository folder)

A Zotero copy gets the same identity check as find_pdf.py: a different article
or a cut-off file is never a hit; a copy that cannot be confirmed is reported as
``hit_unverified`` (still exit 0), as is a repository entry stored unverified.

Exit codes: 0 hit; 1 miss; 2 repository unreadable, corrupt or damaged (an index
entry whose file is missing or that points outside the repository), or bad input;
3 repository absent or empty, or Zotero could not be read, so a miss proves
nothing; or --recheck could not read a file. A batch exits with its most severe item code (2 > 3 > 1 > 0).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import af_config
import af_identity
import af_repo
import af_zotero
from af_config import EXIT_ERROR, EXIT_FOUND, EXIT_INCOMPLETE, EXIT_NOT_FOUND


def check_one(raw: str, repo: af_repo.Repository, settings: dict, use_zotero: bool) -> dict:
    out: dict = {"input": raw}
    doi = af_repo.normalize_doi(raw)
    if not doi:
        return {**out, "status": "error", "exit_code": EXIT_ERROR, "error": "not a DOI"}
    out["doi"] = doi
    if repo.state == af_repo.STATE_CORRUPT:
        return {**out, "status": "error", "exit_code": EXIT_ERROR,
                "error": f"repository index is corrupt: {repo.detail}"}
    status, info = repo.lookup(doi)
    if status == "hit":
        verified = info.get("identity") == af_identity.OK
        return {**out, "status": "hit" if verified else "hit_unverified", "exit_code": EXIT_FOUND,
                "found": True, "where": "repository", **info}
    if status in af_repo.Repository.BROKEN:
        return {**out, "status": "error", "exit_code": EXIT_ERROR, "found": False,
                "repository_lookup": status,
                "error": f"the repository is damaged: {info['reason']}"}
    out["repository_lookup"] = status if status != "unknown" else repo.state
    incomplete = []
    if repo.state in (af_repo.STATE_ABSENT, af_repo.STATE_EMPTY):
        incomplete.append(f"repository {repo.state}: {repo.detail}")
    if use_zotero:
        data_dir, how = af_zotero.find_data_dir(settings)
        if data_dir is None:
            out["zotero"] = {"state": "skipped", "reason": how}
            if settings.get("ZOTERO_DATA_DIR"):
                incomplete.append("ZOTERO_DATA_DIR is set but holds no Zotero library")
        else:
            try:
                paths = af_zotero.lookup_all(data_dir, doi)
                title = af_zotero.lookup_title(data_dir, doi) if paths else None
            except Exception as exc:  # noqa: BLE001 - report a broken Zotero database, never a miss
                out["zotero"] = {"state": "error", "reason": f"{type(exc).__name__}: {exc}"}
                incomplete.append("Zotero database could not be read")
            else:
                # The same identity check find_pdf.py applies: a wrong or cut-off copy is
                # never a hit; a copy that cannot be confirmed is labelled.
                copy = af_zotero.choose_copy(paths, doi, title)
                if copy.path is not None:
                    ok = copy.identity.verdict == af_identity.OK
                    hit = {**out, "status": "hit" if ok else "hit_unverified",
                           "exit_code": EXIT_FOUND, "found": True, "where": "zotero",
                           "path": str(copy.path), "identity": copy.identity.to_dict()}
                    if copy.rejected:
                        hit["zotero_not_used"] = copy.rejected
                    return hit
                if copy.failed:
                    out["zotero"] = {"state": "error", "reason": "; ".join(copy.rejected)}
                    incomplete.append("a Zotero copy could not be read or is cut off")
                elif copy.rejected:
                    out["zotero"] = {"state": "not_found",
                                     "reason": "no usable copy: " + "; ".join(copy.rejected)}
                else:
                    out["zotero"] = {"state": "not_found", "reason": how}
    if incomplete:
        return {**out, "status": "unknown", "exit_code": EXIT_INCOMPLETE, "found": False,
                "reason": "; ".join(incomplete)}
    return {**out, "status": "miss", "exit_code": EXIT_NOT_FOUND, "found": False}


def stats(repo: af_repo.Repository) -> dict:
    sources: dict[str, int] = {}
    identity: dict[str, int] = {}
    size = 0
    for entry in repo.index.values():
        if isinstance(entry, dict):
            sources[entry.get("source", "unknown")] = sources.get(entry.get("source", "unknown"), 0) + 1
            ident = entry.get("identity", "unrecorded")
            identity[ident] = identity.get(ident, 0) + 1
            size += int(entry.get("size_bytes") or 0)
    held = list((repo.root / "quarantine").glob("*.pdf")) if repo.root.is_dir() else []
    return {"entries": len(repo.index), "sources": sources, "identity": identity,
            "total_size_mb": round(size / 1048576, 1), "quarantined": len(held)}


def recheck(repo: af_repo.Repository) -> dict:
    """Stored files that open as a document about the article. Read-only: versions before
    1.1.2 could store one as the article, and a cache hit would go on returning it."""
    suspect, skipped = [], []
    extractor = af_identity.extractor_name()
    for doi in sorted(repo.index):
        status, info = repo.lookup(doi)
        path = Path(info.get("path") or "")
        if status != "hit" or path.suffix.lower() != ".pdf":
            skipped.append({"doi": doi, "reason": info.get("reason") or "not a PDF file"})
            continue
        entry = repo.index[doi]
        urls = tuple(str(entry.get(k) or "") for k in ("source_url", "final_url"))
        try:
            title = info["title"] if isinstance(info["title"], str) else None
            data = path.read_bytes()
            ident = af_identity.check_identity(data, doi, title, extractor, urls=urls)
        except OSError as exc:
            skipped.append({"doi": doi, "reason": f"could not be read: {exc}"})
            continue
        if ident.verdict in (af_identity.TRUNCATED, af_identity.UNREADABLE) or ident.method == "none":
            skipped.append({"doi": doi, "reason": ident.detail})
            continue
        if ident.verdict == af_identity.COMPANION or ident.method == "heading":
            suspect.append({"doi": doi, "path": str(path), "verdict": ident.verdict,
                            "detail": ident.detail})
        elif not ident.printed_dois and not af_identity.page_1_has_text(data, extractor):
            skipped.append({"doi": doi, "reason": "page 1 has no text (scanned?)"})
    return {"checked": len(repo.index) - len(skipped), "not_checked": len(skipped),
            "suspect": suspect, "not_checked_items": skipped}


def set_aside(repo: af_repo.Repository, raw_doi: str) -> dict:
    """Move a stored file to quarantine and drop its index entry, so the right one can be
    fetched. The file is kept, with a note saying where it came from."""
    doi = af_repo.normalize_doi(raw_doi)
    status, info = repo.lookup(doi) if doi else ("bad_entry", {"reason": "not a DOI"})
    if status != "hit":
        return {"status": "error", "exit_code": EXIT_ERROR, "doi": doi,
                "reason": info.get("reason") or f"nothing is stored for {raw_doi}"}
    path, entry = Path(info["path"]), repo.index[doi]
    if path.suffix.lower() != ".pdf":
        return {"status": "error", "exit_code": EXIT_ERROR, "doi": doi,
                "reason": f"not a PDF file: {path}"}
    held = repo.quarantine(doi, path.read_bytes(), {
        "verdict": "set_aside", "reason": "set aside by the user", "was_at": str(path),
        "index_entry": entry})
    repo.reload()   # another run may have added an article meanwhile
    if repo.index.get(doi) != entry or os.path.samefile(held["path"], path) \
            or af_repo.file_sha256(Path(held["path"])) != af_repo.file_sha256(path):
        return {"status": "error", "exit_code": EXIT_ERROR, "doi": doi,
                "reason": "the stored file or its entry changed meanwhile, or is already in "
                          "quarantine/; nothing was removed"}
    repo.index.pop(doi, None)
    repo.save()
    result = {"status": "set_aside", "exit_code": EXIT_FOUND, "doi": doi, "path": held["path"]}
    used = [repo.lookup(other)[1].get("path") for other in repo.index]
    if not any(p and os.path.exists(p) and os.path.samefile(p, path) for p in used):
        try:
            path.unlink()   # no other entry uses this file, and quarantine/ holds the copy
        except OSError as exc:   # e.g. still open in a PDF viewer on Windows
            result["note"] = (f"the old file could not be removed ({exc}); it is no longer in the "
                              f"index and can be deleted: {path}")
    return result


def main(argv: list[str] | None = None) -> int:
    return af_config.run_main(_main, argv)


def _main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cache_check.py", description="Look up articles in the local repository.")
    p.add_argument("identifier", nargs="?", help="DOI or DOI URL")
    p.add_argument("--batch", help="file with one DOI per line, or '-' for stdin")
    p.add_argument("--stats", action="store_true", help="repository statistics")
    p.add_argument("--recheck", action="store_true",
                   help="list stored files that are a supplement, a correction notice or a "
                        "review file, not the article (changes nothing)")
    p.add_argument("--set-aside", metavar="DOI",
                   help="move the file stored for this DOI to quarantine/, so the right one can be fetched")
    p.add_argument("--init", action="store_true", help="create the repository folder")
    p.add_argument("--no-zotero", action="store_true", help="do not look in Zotero")
    args = p.parse_args(argv)
    chosen = [args.identifier, args.batch, args.stats, args.recheck, args.set_aside]
    if (args.recheck or args.set_aside) and sum(map(bool, chosen)) > 1:
        p.error("use --recheck or --set-aside <DOI> alone")

    settings = af_config.load_settings()
    root = af_config.resolve_repo_root(settings)
    if args.init:
        root.path.mkdir(parents=True, exist_ok=True)
        (root.path / "fulltext").mkdir(exist_ok=True)
        repo = af_repo.Repository.open(root.path)
        if repo.state == af_repo.STATE_EMPTY and not repo.index_path.exists():
            repo.save()
            repo.reload()
        corrupt = repo.state == af_repo.STATE_CORRUPT
        print(json.dumps({"status": "error" if corrupt else "initialized",
                          "repository": {**root.describe(), **repo.describe()}},
                         ensure_ascii=False))
        return EXIT_ERROR if corrupt else EXIT_FOUND

    repo = af_repo.Repository.open(root.path)
    repo_info = {**root.describe(), **repo.describe()}
    if repo.state == af_repo.STATE_ABSENT:
        af_config.note(f"no repository at {root.path} ({repo_info['chosen_by']}); "
                       "run cache_check.py --init or find_pdf.py to create it")
    elif repo.state == af_repo.STATE_EMPTY:
        af_config.note(f"the repository at {root.path} is empty; a miss here does not mean "
                       "the article is stored nowhere (check ARTICLE_REPOSITORY)")

    if args.set_aside:
        result = set_aside(repo, args.set_aside)
        print(json.dumps({"repository": repo_info, **result}, ensure_ascii=False, indent=2))
        return result["exit_code"]

    if args.stats or args.recheck:
        if repo.state == af_repo.STATE_CORRUPT:
            print(json.dumps({"status": "error", "repository": repo_info}, ensure_ascii=False))
            return EXIT_ERROR
        report = recheck(repo) if args.recheck else stats(repo)
        unread = bool(report.get("not_checked")) or (args.recheck and repo.state != af_repo.STATE_OK)
        print(json.dumps({"status": "incomplete" if unread else "ok", "repository": repo_info, **report},
                         ensure_ascii=False, indent=2))
        return EXIT_FOUND if repo.state == af_repo.STATE_OK and not unread else EXIT_INCOMPLETE

    if args.batch:
        try:
            if args.batch == "-":
                lines = sys.stdin.read().splitlines()
            else:
                lines = Path(args.batch).read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            print(json.dumps({"status": "error", "error": f"cannot read batch input: {exc}"}))
            return EXIT_ERROR
        items = [ln.strip().lstrip("\ufeff").strip() for ln in lines]
        items = [i for i in items if i and not i.startswith("#")]
        results = [check_one(i, repo, settings, not args.no_zotero) for i in items]
        code = af_config.most_severe([r["exit_code"] for r in results])
        print(json.dumps({"repository": repo_info, "total": len(results),
                          "hits": sum(1 for r in results if r.get("found")),
                          "exit_code": code, "results": results}, ensure_ascii=False, indent=2))
        return code

    if not args.identifier:
        p.print_usage(sys.stderr)
        return EXIT_ERROR
    result = check_one(args.identifier, repo, settings, not args.no_zotero)
    result["repository"] = repo_info
    print(json.dumps(result, ensure_ascii=False))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
