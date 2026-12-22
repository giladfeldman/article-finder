"""Read-only lookup in the user's own Zotero library.

The Zotero data folder is found in this order:
1. ZOTERO_DATA_DIR (environment variable or config.env)
2. the custom data folder set in a Zotero profile (prefs.js, extensions.zotero.dataDir)
3. ~/Zotero (Zotero's default on Windows, macOS and Linux)

If none holds zotero.sqlite the lookup reports that Zotero was not found; it
never guesses a path. The database is opened read-only and never modified.
"""
from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import af_identity

_PREF = re.compile(r'user_pref\("extensions\.zotero\.dataDir",\s*"((?:[^"\\]|\\.)*)"\)')
_BASE_PREF = re.compile(
    r'user_pref\("extensions\.zotero\.baseAttachmentPath",\s*"((?:[^"\\]|\\.)*)"\)')


def _profile_dirs() -> list[Path]:
    home = Path.home()
    roots = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "Zotero" / "Zotero" / "Profiles")
    roots.append(home / "Library" / "Application Support" / "Zotero" / "Profiles")
    roots.append(home / ".zotero" / "zotero")
    out = []
    for root in roots:
        if root.is_dir():
            out.extend(p for p in root.iterdir() if p.is_dir())
    return out


def _pref_path(pattern: re.Pattern[str]) -> Path | None:
    for profile in _profile_dirs():
        prefs = profile / "prefs.js"
        if not prefs.is_file():
            continue
        match = pattern.search(prefs.read_text(encoding="utf-8", errors="replace"))
        if match:
            raw = re.sub(r"\\(.)", r"\1", match.group(1))   # prefs.js escapes \ and "
            return Path(raw)
    return None


def _data_dir_from_prefs() -> Path | None:
    return _pref_path(_PREF)


def _base_attachment_dir() -> Path | None:
    """Zotero's base folder for linked files stored as 'attachments:<relative path>'."""
    return _pref_path(_BASE_PREF)


def find_data_dir(settings: dict[str, str]) -> tuple[Path | None, str]:
    """(folder holding zotero.sqlite or None, how it was found / where we looked)."""
    explicit = settings.get("ZOTERO_DATA_DIR")
    if explicit:
        path = Path(explicit).expanduser()
        if (path / "zotero.sqlite").is_file():
            return path, "ZOTERO_DATA_DIR"
        return None, f"ZOTERO_DATA_DIR={path} holds no zotero.sqlite"
    looked = []
    pref = _data_dir_from_prefs()
    if pref is not None:
        if (pref / "zotero.sqlite").is_file():
            return pref, "Zotero profile setting"
        looked.append(str(pref))
    default = Path.home() / "Zotero"
    if (default / "zotero.sqlite").is_file():
        return default, "default ~/Zotero"
    looked.append(str(default))
    return None, "Zotero library not found (looked in " + ", ".join(looked) + \
        "; set ZOTERO_DATA_DIR if it lives elsewhere)"


_QUERY = """
SELECT ia.path, att.key FROM items i
JOIN itemData d ON i.itemID = d.itemID
JOIN itemDataValues v ON d.valueID = v.valueID
JOIN fields f ON d.fieldID = f.fieldID
JOIN itemAttachments ia ON ia.parentItemID = i.itemID
JOIN items att ON ia.itemID = att.itemID
WHERE f.fieldName = 'DOI' AND LOWER(TRIM(v.value)) = ?
AND ia.contentType = 'application/pdf'
"""


_TITLE_QUERY = """
SELECT tv.value FROM itemData d
JOIN itemDataValues v ON d.valueID = v.valueID
JOIN fields f ON d.fieldID = f.fieldID
JOIN itemData td ON td.itemID = d.itemID
JOIN itemDataValues tv ON td.valueID = tv.valueID
JOIN fields tf ON td.fieldID = tf.fieldID
WHERE f.fieldName = 'DOI' AND LOWER(TRIM(v.value)) = ? AND tf.fieldName = 'title'
"""


def lookup_title(data_dir: Path, doi: str) -> str | None:
    """The title Zotero holds for this DOI, or None (no title, or two different ones)."""
    uri = (data_dir / "zotero.sqlite").resolve().as_uri() + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    try:
        titles = {str(row[0]).strip() for row in conn.execute(_TITLE_QUERY, (doi.lower(),))}
    finally:
        conn.close()
    return titles.pop() or None if len(titles) == 1 else None


@dataclass(frozen=True)
class Unresolved:
    """An attachment row whose file cannot be located; ``reason`` says why."""
    name: str
    reason: str


def lookup_all(data_dir: Path, doi: str) -> list[Path | Unresolved]:
    """Every stored PDF attachment for this DOI, in database order: a Path for each
    attachment file (which may be missing on disk; choose_copy reports that), or an
    Unresolved for a row whose file cannot be located at all. No row is dropped
    silently, so "no PDF in Zotero" is only said when Zotero lists none.
    Raises on a database error.

    ``immutable=1`` reads without taking a lock, so a running Zotero does not
    make the lookup fail.
    """
    db = data_dir / "zotero.sqlite"
    uri = db.resolve().as_uri() + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    try:
        rows = conn.execute(_QUERY, (doi.lower(),)).fetchall()
    finally:
        conn.close()
    out: list[Path | Unresolved] = []
    base: Path | None = None
    for stored, key in rows:
        if not stored:
            item: Path | Unresolved = Unresolved(f"attachment {key}",
                                                 "Zotero records no file path for it")
        elif stored.startswith("storage:"):
            item = data_dir / "storage" / key / stored[len("storage:"):]
        elif stored.startswith("attachments:"):
            # a linked file stored relative to Zotero's linked-attachment base folder
            rel = stored[len("attachments:"):]
            base = base or _base_attachment_dir()
            if base is None:
                item = Unresolved(rel, "linked file relative to Zotero's linked-attachment "
                                       "base folder, and no base folder is set in any "
                                       "Zotero profile (prefs.js)")
            else:
                item = base.joinpath(*rel.replace("\\", "/").split("/"))
        else:
            item = Path(stored)   # a linked file outside Zotero's storage
        if item not in out:
            out.append(item)
    return out


@dataclass
class ZoteroCopy:
    """Outcome of checking every Zotero attachment for a DOI.

    ``path``/``identity``: the copy to use (a verified one if any, else the first
    unverified one), or None. ``rejected``: one line per
    attachment that was not used. ``failed``: an attachment could not be read, was
    cut off, or is missing on disk, so "no usable copy" is not proven.
    """
    path: Path | None = None
    identity: af_identity.Identity | None = None
    rejected: list[str] = field(default_factory=list)
    failed: bool = False


def choose_copy(paths: list[Path | Unresolved], doi: str, title: str | None = None) -> ZoteroCopy:
    """Check each attachment's identity; a wrong or cut-off file is never used. ``title``: what
    Zotero calls the item, so that a correction kept under its own DOI is recognised."""
    out = ZoteroCopy()
    for path in paths:
        # A row Zotero lists whose file is gone leaves the answer open, like an
        # unreadable one: reported, never read as "no PDF in Zotero".
        if isinstance(path, Unresolved):
            out.failed = True
            out.rejected.append(f"{path.name}: {path.reason}")
            continue
        if not path.is_file():
            out.failed = True
            out.rejected.append(f"{path.name}: file missing on disk ({path})")
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            out.failed = True
            out.rejected.append(f"{path.name}: could not be read ({type(exc).__name__}: {exc})")
            continue
        ident = af_identity.check_identity(data, doi, None, asked_for=title)
        if ident.verdict in (af_identity.WRONG, af_identity.COMPANION, af_identity.TRUNCATED,
                             af_identity.UNREADABLE):
            # A file the extractor cannot read is not a copy to hand over (it ranks below
            # an unverified one and ends no search); like a cut-off file it leaves the
            # answer open, so the search goes on and is reported incomplete if nothing else
            # turns up.
            out.failed = out.failed or ident.verdict not in (af_identity.WRONG,
                                                             af_identity.COMPANION)
            what = {af_identity.WRONG: "different article",
                    af_identity.COMPANION: "not the article itself",
                    af_identity.TRUNCATED: "truncated",
                    af_identity.UNREADABLE: "could not be read"}[ident.verdict]
            out.rejected.append(f"{path.name}: {what} ({ident.detail})")
            continue
        if ident.verdict == af_identity.OK:
            out.path, out.identity = path, ident
            return out
        if out.path is None:
            out.path, out.identity = path, ident
    return out
