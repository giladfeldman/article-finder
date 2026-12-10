"""cache_check.py and ingest_pdf.py: repository states, Zotero, exit codes,
console encoding, and paths with spaces and non-ASCII characters."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys

import pdfgen
from conftest import SCRIPTS, by_source, run_find

DOI = "10.1234/synthetic.0002"
TITLE = "Ψυχολογία: a non-ASCII title for encoding tests"


def cache(args, capsys):
    import cache_check
    code = cache_check.main(args)
    out = capsys.readouterr().out
    return code, json.loads(out)


def seed_repo(repo, doi=DOI, title=TITLE):
    (repo / "fulltext").mkdir(exist_ok=True)
    name = doi.replace("/", "__") + ".pdf"
    (repo / "fulltext" / name).write_bytes(pdfgen.article_pdf(doi, "Seeded"))
    (repo / "index.json").write_text(json.dumps({doi: {
        "filename": name, "subdir": "fulltext", "source": "test", "title": title,
        "identity": "ok"}}, ensure_ascii=False), encoding="utf-8")


def make_zotero(folder, doi, pdf_bytes, corrupt=False):
    folder.mkdir(parents=True, exist_ok=True)
    db = folder / "zotero.sqlite"
    if corrupt:
        db.write_bytes(b"this is not a database" * 100)
        return
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE items(itemID INTEGER PRIMARY KEY, key TEXT);
        CREATE TABLE fields(fieldID INTEGER PRIMARY KEY, fieldName TEXT);
        CREATE TABLE itemDataValues(valueID INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE itemData(itemID INT, fieldID INT, valueID INT);
        CREATE TABLE itemAttachments(itemID INT, parentItemID INT, path TEXT, contentType TEXT);
        INSERT INTO items VALUES (1, 'PARENT01'), (2, 'ATTACH01');
        INSERT INTO fields VALUES (8, 'DOI');
    """)
    con.execute("INSERT INTO itemDataValues VALUES (1, ?)", (doi.upper(),))
    con.execute("INSERT INTO itemData VALUES (1, 8, 1)")
    con.execute("INSERT INTO itemAttachments VALUES (2, 1, 'storage:paper ü.pdf', 'application/pdf')")
    con.commit()
    con.close()
    (folder / "storage" / "ATTACH01").mkdir(parents=True)
    (folder / "storage" / "ATTACH01" / "paper ü.pdf").write_bytes(pdf_bytes)


# ── cache_check exit codes and repository states ───────────────────────────
def test_hit_is_0_and_reports_root(home, capsys):
    seed_repo(home["repo"])
    code, doc = cache(["https://doi.org/" + DOI.upper()], capsys)
    assert code == 0 and doc["status"] == "hit" and doc["title"] == TITLE
    assert doc["repository"]["root"] == str(home["repo"])
    assert "ARTICLE_REPOSITORY" in doc["repository"]["chosen_by"]


def test_miss_is_1(home, capsys):
    seed_repo(home["repo"])
    code, doc = cache(["10.1234/other"], capsys)
    assert code == 1 and doc["status"] == "miss"


def test_corrupt_index_is_2(home, capsys):
    (home["repo"] / "index.json").write_text("[1, 2", encoding="utf-8")
    code, doc = cache([DOI], capsys)
    assert code == 2 and doc["repository"]["state"] == "corrupt"


def test_absent_repository_is_3(home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ARTICLE_REPOSITORY", str(tmp_path / "nowhere"))
    code, doc = cache([DOI], capsys)
    assert code == 3 and doc["repository"]["state"] == "absent"


def test_unintended_empty_root_is_3_not_a_plain_miss(home, capsys):
    code, doc = cache([DOI], capsys)        # root exists, no index.json
    assert code == 3 and doc["repository"]["state"] == "empty"
    assert "empty" in doc["reason"]


def test_index_entry_without_file_is_a_repository_error_not_a_miss(home, capsys):
    """The index claims the article but its file is gone: the repository is damaged,
    so this is exit 2 (as for a corrupt index), never a plain miss (d-7bfada)."""
    seed_repo(home["repo"])
    for f in (home["repo"] / "fulltext").iterdir():
        f.unlink()
    code, doc = cache([DOI], capsys)
    assert code == 2 and doc["status"] == "error" and "file is missing" in doc["error"]
    assert doc["repository_lookup"] == "missing_file"


def test_batch_most_severe_and_bom(home, capsys, tmp_path):
    seed_repo(home["repo"])
    b = tmp_path / "dois with space.txt"
    b.write_bytes(b"\xef\xbb\xbf" + f"{DOI}\n10.1234/missing\n".encode())
    code, doc = cache(["--batch", str(b)], capsys)
    assert [r["status"] for r in doc["results"]] == ["hit", "miss"]
    assert code == 1
    b.write_text(f"{DOI}\nnot a doi\n", encoding="utf-8")
    code, doc = cache(["--batch", str(b)], capsys)
    assert code == 2


def test_init_creates_repository(home, capsys, monkeypatch, tmp_path):
    target = tmp_path / "new repo ü"
    monkeypatch.setenv("ARTICLE_REPOSITORY", str(target))
    code, doc = cache(["--init"], capsys)
    assert code == 0 and (target / "index.json").is_file()


# ── Zotero ─────────────────────────────────────────────────────────────────
def test_zotero_hit_via_env(home, capsys, monkeypatch, tmp_path):
    seed_repo(home["repo"], doi="10.1234/unrelated")
    z = tmp_path / "My Zotero"
    make_zotero(z, DOI, pdfgen.article_pdf(DOI, "From Zotero"))
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, doc = cache([DOI], capsys)
    assert code == 0 and doc["where"] == "zotero" and doc["path"].endswith("paper ü.pdf")


def test_zotero_found_at_default_location(home, capsys):
    seed_repo(home["repo"], doi="10.1234/unrelated")
    make_zotero(home["home"] / "Zotero", DOI, pdfgen.article_pdf(DOI, "x"))
    code, doc = cache([DOI], capsys)
    assert code == 0 and doc["where"] == "zotero"


def test_zotero_absence_is_reported(home, capsys):
    seed_repo(home["repo"], doi="10.1234/unrelated")
    code, doc = cache([DOI], capsys)
    assert code == 1 and doc["zotero"]["state"] == "skipped"
    assert "ZOTERO_DATA_DIR" in doc["zotero"]["reason"]


def test_zotero_failure_is_a_failure_not_a_miss(home, capsys, monkeypatch, tmp_path):
    seed_repo(home["repo"], doi="10.1234/unrelated")
    z = tmp_path / "broken zotero"
    make_zotero(z, DOI, b"", corrupt=True)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, doc = cache([DOI], capsys)
    assert code == 3 and doc["zotero"]["state"] == "error"


def test_find_pdf_reports_zotero_error_as_error(net, home, capsys, monkeypatch, tmp_path):
    z = tmp_path / "broken zotero"
    make_zotero(z, DOI, b"", corrupt=True)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["zotero"]["state"] == "error"
    assert code == 3


def test_find_pdf_returns_zotero_copy(net, home, capsys, monkeypatch, tmp_path):
    z = tmp_path / "zot"
    make_zotero(z, DOI, pdfgen.article_pdf(DOI, "From Zotero"))
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "zotero" and doc["identity"]["verdict"] == "ok"
    assert net.requests == []


# ── console encoding and isolation ─────────────────────────────────────────
def test_utf8_output_under_a_legacy_code_page(home, tmp_path):
    seed_repo(home["repo"])
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    proc = subprocess.run([sys.executable, "-I", str(SCRIPTS / "cache_check.py"), DOI],
                          capture_output=True, env=env, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    doc = json.loads(proc.stdout.decode("utf-8"))
    assert doc["title"] == TITLE


def test_scripts_run_isolated_from_their_own_folder(home, tmp_path):
    """python -I does not put the script folder on sys.path; the scripts must
    find their own modules anyway, from any working directory."""
    proc = subprocess.run([sys.executable, "-I", str(SCRIPTS / "find_pdf.py"), "--help"],
                          capture_output=True, cwd=tmp_path, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")


# ── ingest_pdf ─────────────────────────────────────────────────────────────
def ingest(args, capsys):
    import ingest_pdf
    code = ingest_pdf.main(args)
    return code, [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]


def test_ingest_stores_and_is_idempotent(home, capsys, tmp_path):
    pdf = tmp_path / "my paper ü.pdf"
    pdf.write_bytes(pdfgen.article_pdf(DOI, "Mine"))
    code, (doc,) = ingest([str(pdf), "--doi", DOI], capsys)
    assert code == 0 and doc["status"] == "stored" and doc["identity"]["verdict"] == "ok"
    code, (doc,) = ingest([str(pdf), "--doi", DOI], capsys)
    assert code == 0 and doc["status"] == "already_held"


def test_ingest_refuses_html_wrong_article_and_overwrite(home, capsys, tmp_path):
    html = tmp_path / "page.pdf"
    html.write_bytes(pdfgen.html_as_pdf())
    code, (doc,) = ingest([str(html), "--doi", DOI], capsys)
    assert code == 1 and "not a PDF" in doc["reason"]

    wrong = tmp_path / "wrong.pdf"
    wrong.write_bytes(pdfgen.article_pdf("10.9999/someone.else", "Unrelated"))
    code, (doc,) = ingest([str(wrong), "--doi", DOI], capsys)
    assert code == 1 and "different article" in doc["reason"]

    seed_repo(home["repo"])
    other = tmp_path / "other.pdf"
    other.write_bytes(pdfgen.article_pdf(DOI, "Another copy with different bytes"))
    code, (doc,) = ingest([str(other), "--doi", DOI], capsys)
    assert code == 1 and "not overwritten" in doc["reason"]
