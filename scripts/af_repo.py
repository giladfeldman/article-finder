"""The local article repository: DOI helpers and index.json input/output.

Layout under the repository root:

    index.json          {doi: entry}
    fulltext/           <doi with / replaced by __>.pdf
    quarantine/         PDFs that turned out to be a different article (never indexed)

The index has four distinct states, because "not in the index" means very
different things in each: ``absent`` (no root folder), ``empty`` (root exists,
no index or an empty one), ``corrupt`` (index exists but cannot be read), ``ok``.
A corrupt index is never overwritten.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

STATE_OK = "ok"
STATE_EMPTY = "empty"
STATE_ABSENT = "absent"
STATE_CORRUPT = "corrupt"

MAX_STEM = 150
_DOI_SHAPE = re.compile(r"^10[.][0-9]{4,9}(?:[.][0-9]+)*/[^\s\x00-\x1f\x7f]+\Z")
# Resolver links in every form people paste (http/https, www./dx., any case) and "doi:".
_DOI_PREFIX = re.compile(r"^(?:(?:https?://)?(?:www\.|dx\.)?doi\.org/|doi:)\s*", re.IGNORECASE)


_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)
_HYPHENS = dict.fromkeys(map(ord, "‐‑‒–—−﹣－"), "-")


def normalize_doi(raw: str | None) -> str | None:
    """Strip URL prefixes and link tails, URL-decode, lowercase. None if it is not a DOI."""
    if not raw:
        return None
    doi = raw.strip().translate(_INVISIBLE).translate(_HYPHENS)
    prefixed = _DOI_PREFIX.sub("", doi, count=1)
    if re.match(r"(?:https?://)", doi, re.IGNORECASE) and prefixed != doi:
        prefixed = re.split(r"[?#]", prefixed, maxsplit=1)[0]   # tracking query or anchor of a pasted link
    doi = urllib.parse.unquote(prefixed).lower().strip().rstrip(".,;")
    return doi if _DOI_SHAPE.match(doi) else None


def doi_to_stem(doi: str) -> str:
    """Filesystem-safe stem: '/' becomes '__'; characters Windows forbids become '_'."""
    stem = doi.replace("/", "__")
    for ch in '<>:"' + chr(92) + '|?*':
        stem = stem.replace(ch, "_")
    # The substitutions are lossy: "10.1/a/b" and "10.1/a__b" would share one file and one
    # article would overwrite the other. A DOI that does not map back to itself gets a short
    # hash of the real DOI, and so does a stem that already contains "~" (it could be another
    # DOI's hashed name) or is too long for a file name (Windows MAX_PATH is the tightest).
    # Ordinary DOIs keep the plain, documented name.
    if stem.replace("__", "/") != doi or "~" in stem or len(stem) > MAX_STEM:
        digest = hashlib.sha256(doi.encode("utf-8")).hexdigest()[:8]
        stem = stem[:MAX_STEM - 9].replace("~", "_") + "~" + digest
    return stem


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def entry_version(entry: dict) -> str:
    """The ``version`` of an index entry. An entry without the field is ``requested``
    only when its identity was confirmed by the DOI (entries stored before 1.1, and 1.1
    entries of the requested version, carry no field); otherwise ``unknown``: a title
    match or an unconfirmed file does not show which version it is."""
    version = entry.get("version")
    if isinstance(version, str) and version:
        return version
    detail = str(entry.get("identity_detail") or "")
    if entry.get("identity") == "ok" and "title words" not in detail:
        return "requested"
    return "unknown"


@dataclass
class Repository:
    root: Path
    state: str = STATE_ABSENT
    detail: str = ""
    index: dict = field(default_factory=dict)

    @property
    def index_path(self) -> Path:
        return self.root / "index.json"

    @classmethod
    def open(cls, root: Path) -> Repository:
        repo = cls(root=root)
        repo.reload()
        return repo

    def reload(self) -> None:
        self.index = {}
        if not self.root.is_dir():
            self.state, self.detail = STATE_ABSENT, f"no folder at {self.root}"
            return
        if not self.index_path.exists():
            self.state, self.detail = STATE_EMPTY, "no index.json yet"
            return
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.state, self.detail = STATE_CORRUPT, f"index.json unreadable: {exc}"
            return
        if not isinstance(data, dict):
            self.state, self.detail = STATE_CORRUPT, "index.json is not a JSON object"
            return
        self.index = data
        if data:
            self.state, self.detail = STATE_OK, f"{len(data)} entries"
        else:
            self.state, self.detail = STATE_EMPTY, "index.json has no entries"

    def describe(self) -> dict[str, str]:
        return {"state": self.state, "detail": self.detail}

    def entry_path(self, entry: dict) -> Path:
        """Where an index entry's file lives. Raises ValueError for an entry that is
        malformed or points outside the repository root.

        The check is on the path as written (no '..', no absolute or drive path, a bare
        file name), not on the resolved path: a subfolder that is a link or junction to
        another drive (a synced folder, say) is the owner's own layout and stays valid.
        """
        subdir = entry.get("subdir")
        subdir = "fulltext" if subdir is None else subdir
        name = entry.get("filename")
        if not isinstance(name, str) or not name or not isinstance(subdir, str) or not subdir:
            raise ValueError("index entry has no valid 'filename'/'subdir' "
                             f"(filename={name!r}, subdir={subdir!r})")
        bare = name.replace("\\", "/")
        if "/" in bare or bare in (".", "..") or ":" in name:
            raise ValueError(f"index entry filename {name!r} is not a plain file name; "
                             "it would point outside the repository")
        parts = subdir.replace("\\", "/").split("/")
        if (os.path.isabs(subdir) or subdir.startswith(("/", "\\")) or ":" in subdir
                or any(part in ("..", "") for part in parts)):
            raise ValueError(f"index entry subdir {subdir!r} points outside the repository")
        root = os.path.normcase(os.path.abspath(self.root))
        path = os.path.normcase(os.path.abspath(os.path.join(self.root, *parts, name)))
        if os.path.commonpath([root, path]) != root or path == root:
            raise ValueError(f"index entry {subdir}/{name} points outside the repository")
        return self.root.joinpath(*parts, name)

    def lookup(self, doi: str) -> tuple[str, dict]:
        """('hit'|'miss'|'missing_file'|'damaged_file'|'bad_entry'|'unknown', info).

        ``missing_file``, ``damaged_file`` and ``bad_entry`` mean the repository itself is
        damaged: the index claims the article but its file is gone, empty (0 bytes) or of
        another size than the index recorded, or the entry is malformed or points outside
        the root. Callers report them as errors (exit 2), never a miss.
        """
        if self.state in (STATE_ABSENT, STATE_CORRUPT):
            return "unknown", {"reason": f"repository {self.state}: {self.detail}"}
        if doi not in self.index:
            return "miss", {}
        entry = self.index[doi]
        if not isinstance(entry, dict):
            return "bad_entry", {"reason": f"index entry for {doi} is not an object: {entry!r:.80}"}
        try:
            path = self.entry_path(entry)
        except ValueError as exc:
            return "bad_entry", {"reason": f"index entry for {doi}: {exc}"}
        if not path.is_file():
            return "missing_file", {"path": str(path),
                                    "reason": f"index entry for {doi} exists but the file is "
                                              f"missing: {path}"}
        size = path.stat().st_size
        recorded = entry.get("size_bytes")
        if size == 0:
            return "damaged_file", {"path": str(path),
                                    "reason": f"index entry for {doi} points to an empty file "
                                              f"(0 bytes): {path}"}
        if isinstance(recorded, int) and not isinstance(recorded, bool) and recorded != size:
            return "damaged_file", {"path": str(path),
                                    "reason": f"index entry for {doi}: the file is {size} bytes "
                                              f"but the index recorded {recorded} when it was "
                                              f"stored (changed or cut off): {path}"}
        return "hit", {"path": str(path), "size": size,
                       "source": entry.get("source", "unknown"),
                       "title": entry.get("title", ""),
                       "identity": entry.get("identity", "unrecorded"),
                       "version": entry_version(entry),
                       "version_doi": entry.get("version_doi")}

    BROKEN = ("missing_file", "damaged_file", "bad_entry")

    def save(self) -> None:
        if self.state == STATE_CORRUPT:
            raise RuntimeError(f"refusing to overwrite a corrupt index: {self.index_path}")
        self.root.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="index_", suffix=".json.tmp", dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(self.index, fh, indent=2, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, self.index_path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        self.state, self.detail = STATE_OK, f"{len(self.index)} entries"

    def write_atomic(self, dest: Path, data: bytes) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".partial_", suffix=".tmp", dir=str(dest.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, dest)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def add(self, doi: str, data: bytes, record: dict) -> Path:
        """Store a PDF under fulltext/ and index it. Caller has checked identity."""
        if self.state == STATE_CORRUPT:
            raise RuntimeError(f"refusing to write: index is corrupt ({self.detail})")
        dest = self.root / "fulltext" / f"{doi_to_stem(doi)}.pdf"
        self.write_atomic(dest, data)
        self.reload()
        self.index[doi] = {
            "format": "pdf",
            "filename": dest.name,
            "subdir": "fulltext",
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "added": now_iso(),
            **record,
        }
        self.save()
        return dest

    def quarantine(self, doi: str, data: bytes, record: dict) -> dict:
        """Hold a refused PDF beside the corpus with a note saying why. Never indexed."""
        digest = hashlib.sha256(data).hexdigest()
        held_dir = self.root / "quarantine"
        held = held_dir / f"{doi_to_stem(doi)}__{digest[:8]}.pdf"
        self.write_atomic(held, data)
        full = {"requested_doi": doi, "path": str(held), "sha256": digest,
                "size_bytes": len(data), "held": now_iso(), **record}
        held.with_suffix(".json").write_text(
            json.dumps(full, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return full
