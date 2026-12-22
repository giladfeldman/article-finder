"""Format and identity checks for downloaded PDFs.

Format: is it a PDF at all (not an HTML page saved under a .pdf name, not a
tiny error file)?

Identity: is it the article that was asked for? Every accepted PDF gets one
verdict:

* ``ok``            the requested DOI is printed on page 1-2, or the known title is
                    and page 1 prints no other DOI
* ``wrong_article`` page 1 prints other DOIs and neither the DOI nor the title matches
* ``companion_file`` the file opens as a document *about* the article (supplementary
                    tables, a correction or retraction notice, a peer review file), whatever
                    DOI or title it prints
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
COMPANION = "companion_file"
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


# A document about the article prints the article's own title, and often its DOI, so neither
# can tell it from the article. What it calls itself in its opening lines can, and so can the
# address it came from. (Live 2026-12-22: Unpaywall's link for 10.1097/ACM.0000000000001033
# is the article's supplementary tables; the title matched 100% and it was stored as the
# article.) Headings have many forms, so this catches the common ones, not every one.
_LABEL_END = (r"(?=\W*$|\s*(?:[:.,;()\[\]\d&]|-(?![A-Za-z]))|\s+(?:for|to|of|and|from|"
              r"accompanying|to accompany|[a-z]?\d+|[ivx]+)\b|\s+[a-h]\s*(?:$|[:.]))")
_SUPPLEMENT = re.compile(
    r"^(?:(?:online|electronic|web|web-based|data|additional|statistical|technical|methodological)"
    r"[- ]?(?:only )?)?"
    r"(?:suppl(?:ement(?:s|al|ary)?)?\.?|supporting)[ -]+(?:online |digital |electronic )?"
    r"(?:information appendix|content|contents|materials?|information|data|files?|tables?|figures?|"
    r"figs?\.?|data sheets?|discussion|appendix|appendices|methods?|results?|text|notes?|documents?|analys[ei]s)" + _LABEL_END +
    r"|^(?:online|electronic|web|data|esm)[- ](?:only |data )?(?:supplements?|appendix|appendices)"
    + _LABEL_END +
    r"|^supplements? to\b|^supplement \d+\W*$|^online resource \d"
    r"|^e-?(?:appendix|tables?|figures?|methods?)\b(?:[ .:]*\W*$|[ .:]*\d)"
    r"|^(?:multimedia |methods? )?appendix(?: [a-z0-9]{1,2})?(?:\W*$|:| (?:of|to|for)\b)"
    r"|^appendices\W*$|^SI appendix\W*$|^extended data(?:\W*$| (?:fig|figure|table)s?\.? \d)"
    r"|^S\d+ (?:appendix|tables?|figures?|fig|text|files?|data|methods?)\b"
    r"|^(?:tables?|figures?|fig\.?|text|appendix|notes?|methods?) S\d+\b", re.IGNORECASE)
# One list for the heading in the file and the title that was asked for.
_NOTICE_WORDS = (r"(?:corrections?|corrigendum|corrigenda|erratum|errata|addendum|retraction|withdrawal|"
                 r"(?:correction|retraction|withdrawal) (?:note|notice|statement)|"
                 r"(?:notice|statement) of (?:retraction|correction|concern|withdrawal)|"
                 r"(?:notice of )?retraction and replacement|expression of concern|department of error|"
                 r"corrections? and clarifications?)")
# "Correction for multiple testing" is a title; "Correction for Smith et al." is a notice.
_NOTICE = re.compile(
    r"^(?:(?:author|publisher|editorial)(?:'s)? )?(?:" + _NOTICE_WORDS +
    r"(?:\W*$|\s*[:.]| to\b| (?:for|of)\s*(?:[:\"'\u201c\u2018(\[]|\S+(?:,? \S+){0,3} et al\b))"
    r"|(?:corrigendum|erratum|expression of concern) (?:for|of|regarding)\b"
    r"|retraction of .*\((?:19|20)\d\d[a-z]?\)\W*$)"
    r"|.* - (?:corrigendum|erratum|addendum|retraction|correction)$", re.IGNORECASE)
_NATURE_SUMMARY = re.compile(r"^(?:nature (?:research|portfolio) ?)?(?:\| ?)?reporting summary\W*$",
                             re.IGNORECASE)
_REVIEW = re.compile(
    r"^(?:transparent |open )?(?:peer[ -])?review(?: process)? (?:file|files|history)\W*$"
    r"|^(?:transparent |open )?peer[ -]review (?:reports?|information)\W*$"
    r"|^(?:reviewer|referee)s?(?:'s?)? (?:comments|reports?)(?: (?:to|for) (?:the )?authors?)?\W*$"
    r"|^(?:reviewer|referee) #?\d+ ?\((?:remarks|comments) (?:to|for) (?:the )?authors?\)\W*$"
    r"|^(?:author )?responses? to (?:the )?(?:reviewer|referee)s?(?:'s?)?(?: #?\d+)?(?: comments)?\W*$"
    r"|^authors?(?:'s?)? responses? to (?:the )?reviews?\W*$"
    r"|^(?:(?:editorial )?decision letter|author response)\W*$|" + _NATURE_SUMMARY.pattern, re.IGNORECASE)
# Titles that ask for a notice, beside those _NOTICE matches. APA: "Title": Correction to Author
# et al. (2019). PNAS: Correction for Author and Author, Title. ("Retracted: Title" is left out:
# that is how publishers rename the retracted article itself.)
_NOTICE_TITLE = re.compile(
    r"[\"\u201d'\u2019.:?!]\W*(?:(?:author|publisher) )?" + _NOTICE_WORDS +
    r"(?: to\b[^:]{0,120}| (?:of|for)\b[^:]{0,120}\((?:19|20)\d\d\w?\))?\W*$"
    r"|^(?:correction|retraction|expression of concern) for [^:]{1,80}?,", re.IGNORECASE)
NOTICE_KIND = "a correction or retraction notice"
REVIEW_KIND = "a peer review or reporting file"
SUPPLEMENT_KIND = "supplementary material"
_COMPANION_KINDS = ((SUPPLEMENT_KIND, _SUPPLEMENT), (NOTICE_KIND, _NOTICE), (REVIEW_KIND, _REVIEW))
# Peer Community In registers its published reviews and recommendations as DOIs.
_REVIEW_DOI = re.compile(r"^10\.24072/pci\.", re.IGNORECASE)
# An article's own page 1 often points to its supplement: "Supplementary material [for this
# article] is available at ...". There the label is the subject of a sentence, not a heading.
# Matched right after the label, so the next line (a title, a data statement) cannot
# excuse it; "is" in lower case, so a title that starts with "Is" cannot either.
_POINTER = re.compile(
    r"^\W*(?:(?:for|to|of|from) (?:this|the) (?:\w+ )?(?:article|paper|study|manuscript|work)\W+"
    r"|and [\w ]{1,25}? )?(?:(?-i:is|are|can be|may be|has been|have been|accompanies)"
    r"|(?:is |are )?available (?:at|from|online|on|in|as|via|through|here|for))\b", re.IGNORECASE)
_LINK = re.compile(r"\bhttps?:|\bwww\.", re.IGNORECASE)
_BODY = re.compile(r"^\W*(?:\d\W*)?(?:abstract|summary|introduction)\W*$|^\W*abstract\s*[:.-]",
                   re.IGNORECASE)
# Lines a publisher prints above the heading.
_MASTHEAD = re.compile(r"^contents lists? available|^journal homepage|^www\.|^https?:|\bdoi\b|"
                       r"\b(?:19|20)\d\d\b.*\d", re.IGNORECASE)
_OPENING_LINES = 4
_NOTICE_MAX_PAGES = 3
_COVER_SHEET_WORDS = 400
# Addresses that serve only supplementary files, never the article.
_SUPPLEMENT_URL = re.compile(
    r"^https?://[^/]*\blinks\.lww\.com/|_MOESM\d+_ESM\.|/mmc\d+\.pdf|/suppl_file/|"
    r"/doi/suppl/|^https?://[^/]+/.*[/.]DC\d+(?:[/.]|$)|\.sapp\.pdf", re.IGNORECASE)


def supplement_url(url: str) -> bool:
    return _SUPPLEMENT_URL.search(url or "") is not None


def _companion_label(line: str) -> bool:
    return any(pattern.match(line) for _, pattern in _COMPANION_KINDS)


def companion_kind(page: str, title: str | None = None) -> tuple[str, str] | None:
    """(kind, line) when the page opens as a document about the article, else None.

    Only the first few printed lines count. Not evidence: a kind the requested title itself
    opens with (the reader may have asked for the correction or the supplement), and a line
    that is part of the title (a long title wraps: "The quality of" / "peer review reports")."""
    # A journal banner can run into the heading: "PSYCHOLOGICAL SCIENCECorrigendum".
    page = re.sub(r"(?<=[A-Z]{4})(?=[A-Z][a-z]{3})", "\n", page.replace("\u2019", "'"))
    lines = [re.sub(r"^\W+", "", " ".join(line.split())) for line in page.splitlines()]
    lines = [line for line in lines if len(_words(line)) >= 1 and not line.isdigit()]
    wanted = " ".join((title or "").split()).replace("\u2019", "'")
    title_words = f" {' '.join(_words(wanted))} "

    def in_title(*parts: str) -> bool:
        return f" {' '.join(_words(' '.join(parts)))} " in title_words

    opening = 0
    for i, line in enumerate(lines):
        if _MASTHEAD.search(line) and not _companion_label(line):
            continue   # not counted, but still a neighbour of the lines around it
        opening += 1
        if opening > _OPENING_LINES:
            break
        if line[:1].islower() and not re.match(r"e-?(?:App|Tab|Fig|Met)", line) \
                and not _NATURE_SUMMARY.match(line):
            continue   # the rest of a wrapped line
        if in_title(line) and (_words(line) == _words(wanted)
                               or (i and in_title(lines[i - 1], line))
                               or (i + 1 < len(lines) and in_title(line, lines[i + 1]))):
            continue   # the title itself, or a piece of it
        # A heading set in large type can break: "Supplementary" / "Materials".
        whole = f"{line} {lines[i + 1]}" if len(_words(line)) <= 2 and i + 1 < len(lines) else line
        for kind, pattern in _COMPANION_KINDS:
            shown = line if pattern.match(line) else whole
            found = pattern.match(shown)
            asked = pattern.match(wanted) or (kind == NOTICE_KIND and _NOTICE_TITLE.search(wanted))
            if not found or asked or (shown != line and in_title(shown)):
                continue
            after = " ".join(lines[i:i + 3])[found.end():] if shown != line \
                else " ".join(lines[i:i + 2])[found.end():]
            if kind == SUPPLEMENT_KIND and (_LINK.search(shown) or _POINTER.match(after)):
                continue
            return kind, shown[:100]
    return None


def _article_follows(data: bytes, extractor: str) -> bool | None:
    """Some publishers put the one-page correction in front of the article's own PDF.
    False: a short file with only a notice. True: a longer one with an article behind it.
    None: the length and the later pages disagree, so nobody can say from here."""
    try:
        pages = extract_pages(data, _NOTICE_MAX_PAGES + 1, extractor)
    except Exception:  # noqa: BLE001 - unreadable later pages: judge by page 1 alone
        return False
    article = any(_BODY.match(line) for page in pages[1:] for line in page.splitlines())
    long = sum(1 for page in pages if page.strip()) > _NOTICE_MAX_PAGES
    return article if article == long else None


def _companion(data: bytes, pages: list[str], doi: str, title: str | None,
               extractor: str, printed: list[str]) -> Identity | None:
    """The verdict when the file is, or may be, a document about the article; else None."""
    first = normalize_text(pages[0] if pages else "")
    found = companion_kind(first, title)
    if not found:
        # A repository cover sheet hides the document's own first page on page 2.
        second = normalize_text(pages[1]) if len(pages) > 1 else ""
        behind = companion_kind(second, title) if len(_words(first)) < _COVER_SHEET_WORDS else None
        if behind and not (behind[0] == REVIEW_KIND and _REVIEW_DOI.match(doi)):
            return Identity(UNVERIFIED, "heading", f"page 2 opens with \"{behind[1]}\": it may be "
                            f"{behind[0]}, not the article", printed)
        return None
    kind, line = found
    if kind == REVIEW_KIND and _REVIEW_DOI.match(doi):
        return None   # the review was asked for
    if kind == NOTICE_KIND:
        follows = _article_follows(data, extractor)
        if follows:
            return None
        if follows is None:
            return Identity(UNVERIFIED, "heading", f"page 1 opens with \"{line}\": it may be "
                            f"{kind}, not the article", printed)
    return Identity(COMPANION, "heading",
                    f"not the article but {kind}: page 1 opens with \"{line}\"", printed)


def page_1_has_text(data: bytes, extractor: str) -> bool:
    pages = extract_pages(data, 1, extractor)
    return bool(pages and normalize_text(pages[0]).strip())


def is_truncated(data: bytes) -> bool:
    return b"%%EOF" not in data[-2048:]


def check_identity(data: bytes, doi: str, title: str | None = None,
                   extractor: str | None = "auto", urls: tuple[str, ...] = (),
                   asked_for: str | None = None) -> Identity:
    """``urls``: the address the file came from (and was redirected to), when known.
    ``asked_for``: a title used only to see whether a notice or supplement was itself
    requested; ``title`` serves for that too, and is also matched against the text."""
    asked_for = asked_for or title
    if is_truncated(data):
        return Identity(TRUNCATED, "structure", "file ends before the PDF end marker (%%EOF)")
    from_supplement = next((u for u in urls if supplement_url(u)), None)
    if from_supplement and not _SUPPLEMENT.match(" ".join((asked_for or "").split())):
        return Identity(COMPANION, "address", f"not the article but {SUPPLEMENT_KIND}: "
                        f"{from_supplement} serves supplementary files only")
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
    companion = _companion(data, pages, doi, asked_for, extractor, printed)
    if companion and companion.verdict == COMPANION:
        return companion
    ident = _compare(text, first, doi, title, extractor, printed)
    # A doubt about the kind of document never softens "wrong article".
    return companion if companion and ident.verdict != WRONG else ident


def _compare(text: str, first: str, doi: str, title: str | None, extractor: str,
             printed: list[str]) -> Identity:
    """The verdict from the DOIs and the title on pages 1-2 (``first``: page 1)."""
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
