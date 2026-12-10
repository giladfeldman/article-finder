"""Exit-code and status contract gaps found by the 2026-12-09 review (d-e47480,
d-7bfada, d-b7ac8e): Zotero copies, index entries that do not belong to the
repository, dry runs with nothing listed, crashes that read as "not found",
and source labels that claimed more than was asked."""
from __future__ import annotations

import json
import pathlib
import sqlite3

import pdfgen
import pytest
from conftest import by_source, run_find

DOI = "10.1234/synthetic.0007"
TITLE = "Synthetic evidence about contract gaps in article retrieval"
GOOD = pdfgen.article_pdf(DOI, TITLE)
WRONG = pdfgen.article_pdf("10.9999/someone.else.9", "An unrelated paper on sea birds")
NO_IDS = pdfgen.make_pdf(["A paper with no identifiers printed at all", "Body text"])


def make_zotero(folder, doi, attachments: list[bytes]):
    """A Zotero library with one parent item and one PDF attachment per entry, in order."""
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(folder / "zotero.sqlite")
    con.executescript("""
        CREATE TABLE items(itemID INTEGER PRIMARY KEY, key TEXT);
        CREATE TABLE fields(fieldID INTEGER PRIMARY KEY, fieldName TEXT);
        CREATE TABLE itemDataValues(valueID INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE itemData(itemID INT, fieldID INT, valueID INT);
        CREATE TABLE itemAttachments(itemID INT, parentItemID INT, path TEXT, contentType TEXT);
        INSERT INTO items VALUES (1, 'PARENT01');
        INSERT INTO fields VALUES (8, 'DOI');
    """)
    con.execute("INSERT INTO itemDataValues VALUES (1, ?)", (doi,))
    con.execute("INSERT INTO itemData VALUES (1, 8, 1)")
    for i, data in enumerate(attachments, start=2):
        key = f"ATTACH{i:02d}"
        con.execute("INSERT INTO items VALUES (?, ?)", (i, key))
        con.execute("INSERT INTO itemAttachments VALUES (?, 1, ?, 'application/pdf')",
                    (i, f"storage:copy {i}.pdf"))
        (folder / "storage" / key).mkdir(parents=True)
        (folder / "storage" / key / f"copy {i}.pdf").write_bytes(data)
    con.commit()
    con.close()
    return folder


def cache(args, capsys):
    import cache_check
    code = cache_check.main(args)
    return code, json.loads(capsys.readouterr().out)


def seed(repo, entry, doi=DOI):
    (repo / "index.json").write_text(json.dumps({doi: entry}), encoding="utf-8")


# ── 1. title evidence against another printed DOI, end to end ──────────────
def test_same_title_other_doi_is_stored_as_found_unverified(net, home, capsys):
    comment = pdfgen.article_pdf(None, TITLE, extra_dois=["10.9999/comment.on.it"])
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": net.url("arxiv", "/c.pdf")}]})
    net.pdf("/arxiv/c.pdf", comment)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found_unverified", doc
    assert "10.9999/comment.on.it" in doc["identity"]["detail"]
    index = json.loads((home["repo"] / "index.json").read_text(encoding="utf-8"))
    assert index[DOI]["identity"] == "unverified"


# ── 2. Zotero: every attachment, truncated and wrong rejected, reads guarded ─
def test_zotero_truncated_copy_is_rejected(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [pdfgen.truncated(GOOD)])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert doc["source"] != "zotero" and not doc["found"]
    assert by_source(doc)["zotero"]["state"] == "error"
    assert "truncated" in by_source(doc)["zotero"]["reason"]
    assert code == 3


def test_zotero_checks_every_attachment(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [WRONG, GOOD])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "zotero" and doc["status"] == "found"
    assert doc["path"].endswith("copy 3.pdf")
    assert net.requests == []


def test_zotero_prefers_a_verified_copy_over_an_unverified_one(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [NO_IDS, GOOD])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["status"] == "found" and doc["path"].endswith("copy 3.pdf")


def test_zotero_only_wrong_copies_continue_the_cascade(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [WRONG])))
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["zotero"]["state"] == "not_found"
    assert "different article" in by_source(doc)["zotero"]["reason"]
    assert net.requests and code == 1


def test_zotero_unreadable_attachment_is_skipped_not_fatal(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [GOOD])))
    real = pathlib.Path.read_bytes

    def locked(self):
        if "storage" in self.parts:
            raise PermissionError(13, "file is locked by another program")
        return real(self)
    monkeypatch.setattr(pathlib.Path, "read_bytes", locked)
    code, (doc,), _ = run_find([DOI], capsys)
    zot = by_source(doc)["zotero"]
    assert zot["state"] == "error" and "could not be read" in zot["reason"], zot
    assert net.requests, "the other sources must still be asked"
    assert code == 3


def _drop_attachment_files(folder):
    for f in (folder / "storage").rglob("*.pdf"):
        f.unlink()


def _set_attachment_path(folder, stored):
    con = sqlite3.connect(folder / "zotero.sqlite")
    con.execute("UPDATE itemAttachments SET path = ?", (stored,))
    con.commit()
    con.close()


def test_zotero_attachment_missing_on_disk_is_reported_not_dropped(net, home, capsys, monkeypatch, tmp_path):
    """A Zotero row whose file is gone is not "no PDF in Zotero": it is named, with a
    reason, and leaves the run incomplete when nothing else is found (d-38ef34)."""
    z = make_zotero(tmp_path / "z", DOI, [GOOD])
    _drop_attachment_files(z)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, (doc,), _ = run_find([DOI], capsys)
    zot = by_source(doc)["zotero"]
    assert zot["state"] == "error" and "missing on disk" in zot["reason"], zot
    assert "copy 2.pdf" in zot["reason"]
    assert net.requests, "the other sources must still be asked"
    assert code == 3


def test_zotero_missing_attachment_beside_a_good_one_is_still_named(net, home, capsys, monkeypatch, tmp_path):
    z = make_zotero(tmp_path / "z", DOI, [GOOD, GOOD])
    (z / "storage" / "ATTACH02" / "copy 2.pdf").unlink()
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, doc = cache([DOI], capsys)
    assert code == 0 and doc["where"] == "zotero" and doc["path"].endswith("copy 3.pdf"), doc
    assert any("missing on disk" in r for r in doc["zotero_not_used"]), doc


def test_cache_check_zotero_missing_attachment_is_unknown_not_miss(home, capsys, monkeypatch, tmp_path):
    seed(home["repo"], {"filename": "x.pdf"}, doi="10.1234/unrelated")
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "x.pdf").write_bytes(GOOD)
    z = make_zotero(tmp_path / "z", DOI, [GOOD])
    _drop_attachment_files(z)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, doc = cache([DOI], capsys)
    assert code == 3 and doc["zotero"]["state"] == "error", doc
    assert "missing on disk" in doc["zotero"]["reason"]


def test_zotero_relative_linked_file_without_base_folder_is_reported(net, home, capsys, monkeypatch, tmp_path):
    """'attachments:' paths are relative to Zotero's linked-file base folder; with no
    base folder known the row is reported, not read as a path in the working folder."""
    z = make_zotero(tmp_path / "z", DOI, [GOOD])
    _set_attachment_path(z, "attachments:papers/copy.pdf")
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, (doc,), _ = run_find([DOI], capsys)
    zot = by_source(doc)["zotero"]
    assert zot["state"] == "error" and "base folder" in zot["reason"], zot
    assert code == 3


def test_zotero_relative_linked_file_resolves_against_the_base_folder(net, home, capsys, monkeypatch, tmp_path):
    z = make_zotero(tmp_path / "z", DOI, [GOOD])
    _set_attachment_path(z, "attachments:papers/copy.pdf")
    base = tmp_path / "linked base ü"
    (base / "papers").mkdir(parents=True)
    (base / "papers" / "copy.pdf").write_bytes(GOOD)
    appdata = tmp_path / "appdata"
    profile = appdata / "Zotero" / "Zotero" / "Profiles" / "abc.default"
    profile.mkdir(parents=True)
    escaped = str(base).replace("\\", "\\\\")
    (profile / "prefs.js").write_text(
        f'user_pref("extensions.zotero.baseAttachmentPath", "{escaped}");\n', encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(z))
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 0 and doc["source"] == "zotero", doc
    assert pathlib.Path(doc["path"]) == base / "papers" / "copy.pdf"


def test_cache_check_zotero_wrong_article_is_not_a_hit(home, capsys, monkeypatch, tmp_path):
    seed(home["repo"], {"filename": "x.pdf"}, doi="10.1234/unrelated")
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "x.pdf").write_bytes(GOOD)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [WRONG])))
    code, doc = cache([DOI], capsys)
    assert code == 1 and doc["status"] == "miss", doc
    assert "different article" in doc["zotero"]["reason"]


def test_cache_check_zotero_unverified_copy_is_labelled(home, capsys, monkeypatch, tmp_path):
    seed(home["repo"], {"filename": "x.pdf"}, doi="10.1234/unrelated")
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "x.pdf").write_bytes(GOOD)
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [NO_IDS])))
    code, doc = cache([DOI], capsys)
    assert code == 0 and doc["status"] == "hit_unverified" and doc["where"] == "zotero", doc
    assert doc["identity"]["verdict"] == "unverified"


def test_cache_check_zotero_truncated_copy_is_unknown(home, capsys, monkeypatch, tmp_path):
    seed(home["repo"], {"filename": "x.pdf"}, doi="10.1234/unrelated")
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "x.pdf").write_bytes(GOOD)
    monkeypatch.setenv("ZOTERO_DATA_DIR",
                       str(make_zotero(tmp_path / "z", DOI, [pdfgen.truncated(GOOD)])))
    code, doc = cache([DOI], capsys)
    assert code == 3 and doc["zotero"]["state"] == "error", doc


def test_cache_check_repository_hit_with_unverified_identity_is_labelled(home, capsys):
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "a.pdf").write_bytes(GOOD)
    seed(home["repo"], {"filename": "a.pdf", "subdir": "fulltext", "identity": "unverified"})
    code, doc = cache([DOI], capsys)
    assert code == 0 and doc["status"] == "hit_unverified", doc


# ── 3. index entries that do not belong to the repository ──────────────────
@pytest.mark.parametrize("shape", ["subdir_dotdot", "filename_dotdot", "absolute_filename"])
def test_index_entry_outside_the_repository_is_an_error(home, capsys, tmp_path, shape):
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(GOOD)
    entry = {"subdir_dotdot": {"subdir": "..", "filename": "outside.pdf"},
             "filename_dotdot": {"subdir": "fulltext", "filename": "../../outside.pdf"},
             "absolute_filename": {"filename": str(outside)}}[shape]
    seed(home["repo"], entry)
    code, doc = cache([DOI, "--no-zotero"], capsys)
    assert code == 2 and doc["status"] == "error", doc
    assert "outside" in doc["error"]


@pytest.mark.parametrize("entry", ["just a string", {"subdir": "fulltext"}, {"filename": 5},
                                   {"filename": "a.pdf", "subdir": ["x"]}])
def test_malformed_index_entry_is_an_error_not_a_miss(home, capsys, entry):
    seed(home["repo"], entry)
    code, doc = cache([DOI, "--no-zotero"], capsys)
    assert code == 2 and doc["status"] == "error", doc


def test_indexed_file_missing_stops_find_pdf_as_error(net, home, capsys):
    seed(home["repo"], {"filename": "gone.pdf", "subdir": "fulltext"})
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and doc["status"] == "error" and "missing" in doc["error"], doc
    assert net.requests == []


def test_find_pdf_refuses_an_entry_outside_the_repository(net, home, capsys, tmp_path):
    (tmp_path / "outside.pdf").write_bytes(GOOD)
    seed(home["repo"], {"subdir": "..", "filename": "outside.pdf"})
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and doc["status"] == "error" and doc.get("path") is None, doc


def test_ingest_refuses_when_the_index_entry_is_broken(home, capsys, tmp_path):
    import ingest_pdf
    seed(home["repo"], {"subdir": "..", "filename": "outside.pdf"})
    pdf = tmp_path / "mine.pdf"
    pdf.write_bytes(GOOD)
    code = ingest_pdf.main([str(pdf), "--doi", DOI])
    doc = json.loads(capsys.readouterr().out.splitlines()[0])
    assert code == 2 and doc["status"] == "error", doc


def _damaged_hit(repo, shape):
    """An index entry whose file exists but is empty, or whose size disagrees with the
    size the index recorded when it was stored (d-ece9a0)."""
    (repo / "fulltext").mkdir(exist_ok=True)
    entry = {"filename": "a.pdf", "subdir": "fulltext", "identity": "ok"}
    if shape == "empty":
        (repo / "fulltext" / "a.pdf").write_bytes(b"")
    else:
        (repo / "fulltext" / "a.pdf").write_bytes(GOOD[: len(GOOD) // 2])
        entry["size_bytes"] = len(GOOD)
    seed(repo, entry)


@pytest.mark.parametrize("shape", ["empty", "size_differs"])
def test_cache_check_damaged_repository_file_is_an_error_not_a_hit(home, capsys, shape):
    _damaged_hit(home["repo"], shape)
    code, doc = cache([DOI, "--no-zotero"], capsys)
    assert code == 2 and doc["status"] == "error", doc
    assert doc["repository_lookup"] == "damaged_file"
    assert ("0 bytes" if shape == "empty" else "index recorded") in doc["error"]


@pytest.mark.parametrize("shape", ["empty", "size_differs"])
def test_find_pdf_damaged_repository_file_is_an_error_not_found(net, home, capsys, shape):
    _damaged_hit(home["repo"], shape)
    code, (doc,), _ = run_find([DOI], capsys)
    assert code == 2 and doc["status"] == "error" and doc.get("path") is None, doc
    assert net.requests == []


@pytest.mark.parametrize("shape", ["empty", "size_differs"])
def test_ingest_refuses_over_a_damaged_repository_file(home, capsys, tmp_path, shape):
    import ingest_pdf
    _damaged_hit(home["repo"], shape)
    before = (home["repo"] / "fulltext" / "a.pdf").read_bytes()
    pdf = tmp_path / "mine.pdf"
    pdf.write_bytes(GOOD)
    code = ingest_pdf.main([str(pdf), "--doi", DOI])
    doc = json.loads(capsys.readouterr().out.splitlines()[0])
    assert code == 2 and doc["status"] == "error" and "damaged" in doc["reason"], doc
    assert (home["repo"] / "fulltext" / "a.pdf").read_bytes() == before


def test_matching_recorded_size_still_hits(home, capsys):
    (home["repo"] / "fulltext").mkdir()
    (home["repo"] / "fulltext" / "a.pdf").write_bytes(GOOD)
    seed(home["repo"], {"filename": "a.pdf", "subdir": "fulltext", "identity": "ok",
                        "size_bytes": len(GOOD)})
    code, doc = cache([DOI, "--no-zotero"], capsys)
    assert code == 0 and doc["status"] == "hit", doc


def test_other_subfolders_inside_the_repository_still_hit(home, capsys):
    (home["repo"] / "abstracts").mkdir()
    (home["repo"] / "abstracts" / "a.pdf").write_bytes(GOOD)
    seed(home["repo"], {"subdir": "abstracts", "filename": "a.pdf", "identity": "ok"})
    code, doc = cache([DOI, "--no-zotero"], capsys)
    assert code == 0 and doc["status"] == "hit"


# ── 4. a dry run with nothing listed is not a success ──────────────────────
def test_dry_run_with_zero_links_is_not_exit_0(net, home, capsys):
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    assert code == 1 and doc["status"] == "not_found", doc
    assert any("dry run" in n for n in doc["notes"])
    assert not doc.get("candidates")


def test_dry_run_lists_a_zotero_copy(net, home, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ZOTERO_DATA_DIR", str(make_zotero(tmp_path / "z", DOI, [GOOD])))
    code, (doc,), _ = run_find([DOI, "--dry-run"], capsys)
    assert code == 0 and doc["status"] == "dry_run"
    assert doc["candidates"][0]["source"] == "zotero"


# ── 5. an unexpected exception is exit 2, never 1 (= not found) ────────────
def _one_json_line(out: str) -> dict:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) == 1, out
    return json.loads(lines[0])


def test_find_pdf_crash_outside_find_is_exit_2(home, capsys, monkeypatch):
    import af_config
    import find_pdf

    def boom(*a, **k):
        raise RuntimeError("synthetic crash")
    monkeypatch.setattr(af_config, "resolve_repo_root", boom)
    code = find_pdf.main([DOI])
    doc = _one_json_line(capsys.readouterr().out)
    assert code == 2 and doc["status"] == "error" and "synthetic crash" in doc["error"]


def test_cache_check_crash_is_exit_2(home, capsys, monkeypatch):
    import af_config
    import cache_check

    def boom(*a, **k):
        raise RuntimeError("synthetic crash")
    monkeypatch.setattr(af_config, "resolve_repo_root", boom)
    code = cache_check.main([DOI])
    doc = _one_json_line(capsys.readouterr().out)
    assert code == 2 and doc["status"] == "error"


def test_search_title_crash_is_exit_2(home, capsys, monkeypatch):
    import search_title

    def boom(*a, **k):
        raise RuntimeError("synthetic crash")
    monkeypatch.setattr(search_title, "crossref", boom)
    code = search_title.main(["Some title of a paper"])
    doc = _one_json_line(capsys.readouterr().out)
    assert code == 2 and doc["status"] == "error"


def test_ingest_unreadable_batch_is_exit_2(home, capsys, tmp_path):
    import ingest_pdf
    code = ingest_pdf.main(["--batch", str(tmp_path)])    # a folder, not a file
    doc = _one_json_line(capsys.readouterr().out)
    assert code == 2 and doc["status"] == "error"


def test_ingest_unreadable_pdf_is_one_item_error_not_the_batch(home, capsys, tmp_path, monkeypatch):
    import ingest_pdf
    good = tmp_path / "good.pdf"
    good.write_bytes(GOOD)
    bad = tmp_path / "locked.pdf"
    bad.write_bytes(GOOD)
    real = pathlib.Path.read_bytes

    def locked(self):
        if self.name == "locked.pdf":
            raise PermissionError(13, "locked")
        return real(self)
    monkeypatch.setattr(pathlib.Path, "read_bytes", locked)
    batch = tmp_path / "list.tsv"
    batch.write_text(f"{bad}\t10.1234/other.1\n{good}\t{DOI}\n", encoding="utf-8")
    code = ingest_pdf.main(["--batch", str(batch)])
    docs = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert [d["status"] for d in docs] == ["error", "stored"], docs
    assert code == 2


# ── 7. labels and small exit-code gaps ─────────────────────────────────────
def test_source_whose_links_were_all_tried_is_not_ok(net, home, capsys):
    link = net.url("arxiv", "/missing.pdf")
    net.json(f"/unpaywall/{DOI}", {"doi": DOI, "title": TITLE, "is_oa": True, "best_oa_location": None,
                                   "oa_locations": [{"url_for_pdf": link}]})
    net.json(f"/crossref/works/{DOI}", {"message": {"title": [TITLE], "link": [
        {"URL": link, "content-type": "application/pdf"}]}})
    code, (doc,), _ = run_find([DOI], capsys)
    cr = by_source(doc)["crossref"]
    assert cr["state"] == "not_found" and "already tried" in cr["reason"], cr
    assert code == 1


def test_pmc_is_upstream_skipped_when_only_openalex_failed(net, home, capsys):
    net.route("/openalex/", (500, "application/json", b"{}"))
    net.json(f"/semantic_scholar/paper/DOI:{DOI}", {"title": TITLE, "externalIds": {}})
    code, (doc,), _ = run_find([DOI], capsys)
    assert by_source(doc)["pmc"]["state"] == "skipped_upstream_failed", by_source(doc)["pmc"]
    assert code == 3


def test_search_title_with_only_unrelated_titles_is_not_exit_0(home, capsys, monkeypatch):
    import search_title
    monkeypatch.setattr(search_title, "crossref", lambda *a: [
        {"service": "crossref", "doi": "10.1234/x", "title": "Sea birds", "year": 2000,
         "authors": [], "journal": ""}])
    monkeypatch.setattr(search_title, "openalex", lambda *a: [])
    code = search_title.main(["Moral judgments of financial decisions"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 1, doc
    assert doc["candidates"][0]["title_similarity"] == 0.0


# ---- afp-review round 2 (opus seat, 2026-12-09) -------------------------------------------
def test_broken_stdout_pipe_is_exit_2_not_exit_1(monkeypatch, capsys):
    """Class: an exception that escapes run_main exits 1, which means "not found".
    A closed stdout makes the error report itself raise."""
    import af_config

    class Dead:
        encoding = "utf-8"

        def write(self, *_):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            raise BrokenPipeError(32, "Broken pipe")

    def main(argv=None):
        raise RuntimeError("boom")
    monkeypatch.setattr("sys.stdout", Dead())
    assert af_config.run_main(main, []) == 2


def test_http_client_exceptions_become_fetch_errors(monkeypatch):
    """Class: a library exception that is not a URLError/OSError aborts the whole search
    instead of marking one link as an error."""
    import http.client

    import af_http
    client = af_http.HttpClient("tester@example.org", min_interval=0)
    for exc in (http.client.InvalidURL("URL can't contain control characters"),
                http.client.IncompleteRead(b"abc"), ValueError("bad url")):
        def boom(*a, _e=exc, **k):
            raise _e
        monkeypatch.setattr(client._opener, "open", boom)
        with pytest.raises(af_http.FetchError) as info:
            client.request("https://example.org/a b.pdf")
        assert info.value.state == af_http.ERROR, exc


def test_unreadable_zotero_attachment_ranks_below_an_unverified_one(tmp_path):
    """Class: a fallback copy that cannot be read must not beat one that can."""
    import af_zotero
    corrupt = tmp_path / "a.pdf"
    corrupt.write_bytes(b"%PDF-1.4\n" + b"\x00garbage" * 2000 + b"\n%%EOF\n")
    plain = tmp_path / "b.pdf"
    plain.write_bytes(NO_IDS)
    copy = af_zotero.choose_copy([corrupt, plain], DOI)
    assert copy.path == plain and copy.identity.verdict == "unverified"
    only = af_zotero.choose_copy([corrupt], DOI)
    assert only.path is None and only.failed and "could not be read" in only.rejected[0]


def test_cache_check_init_on_a_corrupt_index_reports_error(home, capsys):
    import cache_check
    (home["repo"] / "index.json").write_text("{not json", encoding="utf-8")
    code = cache_check.main(["--init"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 2 and doc["status"] == "error", doc


def test_stopwords_alone_are_not_a_title_match():
    import search_title
    assert search_title.similarity("The effect of sleep on memory", "On the origin of species") == 0.0
    assert search_title.similarity("Sleep and memory in adults", "Memory and sleep in children") > 0


def test_doi_stem_is_collision_free_filesystem_safe_and_bounded():
    import hashlib

    import af_repo
    victim = "10.1/a:"
    digest = hashlib.sha256(victim.encode()).hexdigest()[:8]
    lookalike = f"10.1/a_~{digest}"
    assert af_repo.doi_to_stem(victim) != af_repo.doi_to_stem(lookalike)
    assert len(af_repo.doi_to_stem("10.1234/" + "a" * 400)) <= 150
    assert af_repo.doi_to_stem("10.1234/" + "a" * 400) != af_repo.doi_to_stem("10.1234/" + "a" * 399 + "b")
    assert af_repo.normalize_doi("10.1234/abc\x01def") is None
    assert af_repo.normalize_doi("10.1234/abc\x00def") is None
    assert af_repo.doi_to_stem("10.1371/journal.pmed.0020124") == "10.1371__journal.pmed.0020124"
