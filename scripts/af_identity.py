"""Format and identity checks for downloaded PDFs.

Format: is it a PDF at all (not an HTML page saved under a .pdf name, not a
tiny error file)?

Identity: is it the article that was asked for? Every accepted PDF gets one
verdict:

* ``ok``            the requested DOI is printed on page 1-2, or the known title is
                    and page 1 prints no other DOI
* ``wrong_article`` page 1 prints other DOIs and neither the DOI nor the title matches
* ``truncated``     the file ends before the PDF end marker (cut-off download)
* ``unreadable``    a text extractor exists but could not read the file
* ``unverified``    no text extractor available, no DOI or title to compare, or the
                    title matches but page 1 prints a different DOI (comment, erratum,
                    reply or preprint with the same title), or a versioned DOI (OSF
                    "_v2", Figshare ".v1") whose file prints only the unversioned DOI

Text comes from pypdf when installed, else the ``pdftotext`` program, else none.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import asdict, dataclass, field

import af_repo

MIN_PDF_BYTES = 10_000
# pypdf logs font and structure warnings for many real PDFs; they are not errors here.
logging.getLogger("pypdf").setLevel(logging.ERROR)

OK = "ok"
WRONG = "wrong_article"
TRUNCATED = "truncated"
UNREADABLE = "unreadable"
UNVERIFIED = "unverified"

_DOI_IN_TEXT = re.compile(r"(?<![0-9])10\.\d{4,9}/[^\s\"'<>()\[\]{}]+", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
# Characters PDF text extractors emit for an ordinary hyphen inside a DOI or word.
_HYPHENS = dict.fromkeys(map(ord, "‐‑‒–—−﹣－"), "-")


def normalize_text(text: str) -> str:
    """Undo what PDF text extraction does to DOIs and words: compatibility forms
    (fi/fl ligatures, full-width), Unicode hyphens and dashes, soft hyphens, and
    the URL-encoded slash in resolver links."""
    text = unicodedata.normalize("NFKC", text or "").translate(_HYPHENS)
    text = text.replace("­", "")
    return re.sub(r"(10\.\d{4,9})%2f", r"\1/", text, flags=re.IGNORECASE)


def _fold(text: str) -> str:
    """Accent-insensitive form for word matching (precomposed and combining accents agree)."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def check_format(data: bytes, content_type: str = "") -> tuple[bool, str]:
    if not data:
        return False, "empty response"
    head = data[:1024].lstrip().lower()
    if head.startswith(b"<!doctype html") or b"<html" in head:
        return False, "HTML page, not a PDF"
    if not data[:1024].lstrip().startswith(b"%PDF"):
        return False, f"not a PDF (content-type {content_type or 'unknown'})"
    if len(data) < MIN_PDF_BYTES:
        return False, f"too small to be an article ({len(data)} bytes)"
    return True, "PDF"


@dataclass
class Identity:
    verdict: str
    method: str
    detail: str
    printed_dois: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _text_with_pdftotext(exe: str, data: bytes, pages: int) -> str:
    fd, tmp = tempfile.mkstemp(prefix="af_identity_", suffix=".pdf")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        result = subprocess.run([exe, "-enc", "UTF-8", "-f", "1", "-l", str(pages), tmp, "-"],
                                capture_output=True, timeout=60, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"pdftotext exit {result.returncode}")
        return result.stdout.decode("utf-8", errors="replace")
    finally:
        os.unlink(tmp)


def extractor_name() -> str | None:
    try:
        import pypdf  # noqa: F401
        return "pypdf"
    except ImportError:
        return "pdftotext" if shutil.which("pdftotext") else None


def extract_pages(data: bytes, pages: int, extractor: str | None) -> list[str]:
    """Text of the first ``pages`` pages, one string per page."""
    if extractor == "pypdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data), strict=False)
        return [(p.extract_text() or "") for p in reader.pages[:pages]]
    if extractor == "pdftotext":
        exe = shutil.which("pdftotext")
        return _text_with_pdftotext(exe, data, pages).split("\f")
    return []


def _join_breaks(text: str) -> str:
    """Rejoin a DOI that a line break cut right after "10." or right after the slash."""
    text = re.sub(r"(?<![0-9])(10\.)[ \t]*\n\s*(\d{4,9}/)", r"\1\2", text)
    return re.sub(r"(?<![0-9])(10\.\d{4,9}/)\s*\n\s*(?=\S)", r"\1", text)


def dois_in_text(text: str) -> list[str]:
    """Every DOI the text prints, including one broken across lines at "10." or the slash
    (otherwise a different DOI printed that way is invisible to the identity rules)."""
    out: list[str] = []
    for variant in (text or "", _join_breaks(text or "")):
        for raw in _DOI_IN_TEXT.findall(variant):
            doi = af_repo.normalize_doi(raw.rstrip(".,;:"))
            if doi and doi not in out:
                out.append(doi)
    return out


def _prints_doi(text: str, doi: str) -> bool:
    """The DOI is printed in the text, possibly broken across lines, and is not just the
    start of a longer DOI (10.1/ab is not on a page that prints 10.1/abc).

    A line break is accepted only next to a separator ("/", ".", "-", "_", ":"), where
    URLs wrap. A break inside a run of letters or digits is not: "10.1/elife.1234" then
    "5 June" is not "10.1/elife.12345"."""
    seps = "/.-_:"
    parts = []
    for i, ch in enumerate(doi):
        if i and (ch in seps or doi[i - 1] in seps):
            parts.append(r"\s*")
        parts.append(re.escape(ch))
    spaced = "".join(parts)
    pattern = rf"(?<![0-9]){spaced}(?![\w\-(/]|[.,;:]\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


_VERSION_SUFFIX = [
    re.compile(r"^(10\.\d{4,9}/osf\.io/[a-z0-9]+)_v\d+$", re.IGNORECASE),
    re.compile(r"^(10\.6084/m9\.figshare\.\d+)\.v\d+$", re.IGNORECASE),
]


def unversioned_doi(doi: str) -> str:
    """The DOI without its version suffix (OSF "_v2", Figshare ".v1"), else the DOI."""
    for pattern in _VERSION_SUFFIX:
        match = pattern.match(doi)
        if match:
            return match.group(1)
    return doi


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(_fold(normalize_text(text)))]


def title_match(title: str, text: str) -> float:
    """Share of the title's words (3+ letters) found in the text."""
    words = [w for w in _words(title) if len(w) >= 3]
    if len(words) < 3:
        return 0.0
    # a word hyphenated at a line end counts both joined ("finan-\ncial") and split
    have = set(_words(text)) | set(_words(re.sub(r"-\s*\n\s*", "", normalize_text(text))))
    return sum(1 for w in words if w in have) / len(words)


def is_truncated(data: bytes) -> bool:
    return b"%%EOF" not in data[-2048:]


def check_identity(data: bytes, doi: str, title: str | None = None,
                   extractor: str | None = "auto") -> Identity:
    if is_truncated(data):
        return Identity(TRUNCATED, "structure", "file ends before the PDF end marker (%%EOF)")
    if extractor == "auto":
        extractor = extractor_name()
    if extractor is None:
        return Identity(UNVERIFIED, "none",
                        "no text extractor (install pypdf, or poppler's pdftotext)")
    try:
        pages = extract_pages(data, 2, extractor)
    except Exception as exc:  # noqa: BLE001 - any parser failure means the file could not be read
        return Identity(UNREADABLE, extractor, f"{extractor} could not read it: "
                        f"{type(exc).__name__}: {exc}")
    text = normalize_text("\n".join(pages))
    first = normalize_text(pages[0] if pages else "")
    if not text.strip():
        return Identity(UNVERIFIED, extractor, "no extractable text on pages 1-2 (scanned?)")
    printed = dois_in_text(first)
    if _prints_doi(first, doi):
        return Identity(OK, "doi", f"page 1 prints {doi}", printed)
    base = unversioned_doi(doi)
    if base != doi and _prints_doi(text, base):
        # The same work, but the file does not say which version it is (live 2026-12-10:
        # a PDF for 10.6084/m9.figshare.12908282.v1 printed the DOI without ".v1").
        return Identity(UNVERIFIED, "doi",
                        f"pages 1-2 print {base}, the unversioned DOI of the requested {doi}; "
                        "the version is not printed", printed)
    if _prints_doi(text, doi):
        if printed:
            # Page 1 is another article (a comment, reply, erratum) that only cites the
            # requested DOI further on: the same rule as the title case below.
            return Identity(UNVERIFIED, "doi",
                            f"{doi} is printed only on page 2, and page 1 prints "
                            f"{', '.join(printed)}", printed)
        # e.g. a repository cover sheet with no DOI, then the article itself on page 2.
        # When the title is known it must match too: a comment can cite the requested DOI
        # in a reference list on page 2 (owner decision 2026-12-09).
        if title:
            score = title_match(title, text)
            if score < 0.85:
                return Identity(UNVERIFIED, "doi",
                                f"{doi} is printed only on page 2 and only {score:.0%} of "
                                "the title words were found", printed)
        return Identity(OK, "doi", f"page 2 prints {doi}", printed)
    # The title score reads pages 1-2: a repository cover sheet puts the article's own
    # first page on page 2 (tests/test_identity.py, cover-sheet case).
    score = title_match(title or "", text)
    if score >= 0.85 and not printed:
        return Identity(OK, "title", f"title words found on pages 1-2 ({score:.0%})", printed)
    if score >= 0.85:
        # A comment, erratum, reply or preprint can share the title and print its own DOI.
        # Title words alone cannot tell them apart (owner decision 2026-12-09).
        return Identity(UNVERIFIED, "title",
                        f"title words found on pages 1-2 ({score:.0%}), but page 1 prints "
                        f"{', '.join(printed)}, not the requested {doi}", printed)
    if printed:
        return Identity(WRONG, "doi",
                        f"requested {doi}, page 1 prints {', '.join(printed)}"
                        + (f"; title match {score:.0%}" if title else ""), printed)
    if title:
        return Identity(UNVERIFIED, "title",
                        f"no DOI on page 1 and only {score:.0%} of the title words found")
    return Identity(UNVERIFIED, extractor, "no DOI on page 1 and no title to compare")
