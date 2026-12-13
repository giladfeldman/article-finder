"""Live smoke run: each DOI in routes.csv through find_pdf.py, once, against the
real services. Not part of the offline test suite (pytest does not collect it).

    uv run --no-project --with "pypdf>=4.0" python tests/live/run_smoke.py [out_dir]
    uv run --no-project --with "pypdf>=4.0" python tests/live/run_smoke.py --route-only [out_dir]

The second form re-checks, in-process, each row whose route was not the one that
found the article in the full run (an earlier route found it first, or nothing
did): it asks the routes in order up to the row's route, then downloads that
route's links only and checks format and identity. Nothing is stored.

Files go to out_dir (default: a fresh folder in the system temp directory,
never inside the project, so no article file lands in the repository), with an empty
repository of their own so a cached copy cannot answer for a route. The results
table records only DOI, route, status, size and identity verdict: no article
text, no links.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def run_one(doi: str, out: Path) -> dict:
    env = dict(os.environ, ARTICLE_REPOSITORY=str(out / "repo"), PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "find_pdf.py"), doi,
                           "--output", str(out / "files"), "--no-log", "--no-zotero"],
                          capture_output=True, env=env, timeout=900, check=False,
                          creationflags=NO_WINDOW)
    lines = [x for x in proc.stdout.decode("utf-8", "replace").splitlines() if x.startswith("{")]
    return json.loads(lines[-1]) if lines else {"status": "no output", "exit_code": proc.returncode}


def route_only(doi: str, route: str) -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    import af_config
    import af_identity
    import af_sources
    from af_http import FetchError, HttpClient
    settings = af_config.load_settings()
    http = HttpClient(af_config.require_email(settings, interactive=False))
    meta = {}
    if doi.upper().startswith("PMID:"):
        pmid = doi.split(":", 1)[1]
        hits = af_sources.europe_pmc_search(http, f"EXT_ID:{pmid} AND SRC:MED")
        doi = next(h["doi"].lower() for h in hits if str(h.get("pmid")) == pmid and h.get("doi"))
        meta["pmid"] = pmid
    ctx = af_sources.Context(doi=doi, http=http, settings=settings)
    ctx.meta.update(meta)
    rep = None
    for name, fn in af_sources.COLLECTORS:
        if name == "publisher":
            continue
        rep = af_sources.run_collector(name, fn, ctx)
        if name == route:
            break
    out = {"route_state": rep.state, "route_reason": rep.reason[:160], "links": len(rep.candidates),
           "problems": [f"{r.source} {r.state}: {r.reason[:100]}" for r in ctx.reports.values()
                        if r.state in ("blocked", "error", "skipped_upstream_failed")],
           "browser_links": len(rep.browser_links), "size": "", "identity": ""}
    for cand in rep.candidates[:3]:
        try:
            data, ctype, _ = http.pdf(cand.url)
        except FetchError as exc:
            out["download"] = exc.state
            continue
        ok, _ = af_identity.check_format(data, ctype)
        if not ok:
            out["download"] = "not a PDF"
            continue
        out.update(download="ok", size=len(data),
                   identity=af_identity.check_identity(data, doi, ctx.meta.get("title")).verdict)
        break
    return out


def main_route_only(out: Path) -> int:
    results = json.loads((out / "results.json").read_text(encoding="utf-8"))
    for row in results:
        if row["found_by"] != row["route"]:
            row["route_only"] = route_only(row["doi"], row["route"])
            print(json.dumps({"doi": row["doi"], "route": row["route"], **row["route_only"]}), flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--route-only"]
    out = Path(args[0]) if args else Path(tempfile.mkdtemp(prefix="afp-live-smoke-"))
    if "--route-only" in sys.argv[1:]:
        return main_route_only(out)
    (out / "repo").mkdir(parents=True, exist_ok=True)   # empty: no cached copy answers
    rows = list(csv.DictReader((Path(__file__).parent / "routes.csv").open(encoding="utf-8")))
    results = []
    (out / "docs").mkdir(exist_ok=True)
    for n, row in enumerate(rows):
        doc = run_one(row["doi"], out)
        # the full answer (sources, reasons, links; no article text) for diagnosis, in tmp/ only
        (out / "docs" / f"{n:02d}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        ok_sizes = [a.get("size_bytes", 0) for a in doc.get("attempts") or [] if a.get("outcome") == "ok"]
        link_out = [s["source"] for s in doc.get("sources") or [] if s.get("link_out")]
        results.append({
            "doi": row["doi"], "route": row["route"], "expect": row["expect"],
            "status": doc.get("status"), "exit": doc.get("exit_code"),
            "found_by": doc.get("source") or "", "version": doc.get("version") or "",
            "size": ok_sizes[-1] if ok_sizes and doc.get("found") else "",
            "identity": (doc.get("identity") or {}).get("verdict", ""),
            "link_out": ",".join(link_out), "browser_links": len(doc.get("try_in_browser") or []),
            "route_state": next((s["state"] for s in doc.get("sources") or []
                                 if s["source"] == row["route"]), ""),
            "error": doc.get("error") or "",
        })
        print(json.dumps(results[-1]), flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"done {dt.datetime.now().isoformat(timespec='seconds')}: {len(results)} DOIs", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
