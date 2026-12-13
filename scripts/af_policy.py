"""Which hosts a script may download from, decided from each site's own terms and
robots.txt (read 2026-12-10; clauses and URLs in references/sources.md).

Three lists:

* ``LINK_OUT`` hosts are never fetched. Their terms forbid scripted downloads, or
  could not be read, or the file is not free. A link on one of them is handed to the
  user to open in a browser (``try_in_browser``).
* PMC and Europe PMC web pages are link-out too, but a PMC id found in such a link is
  kept, so the PMC Cloud route (the service PMC names for automated retrieval) can be
  asked for the same article.
* ``LANDING_ALLOW`` hosts are repositories whose terms and robots.txt allow one
  user-triggered request: for them, and only them, a landing page may be fetched to
  read its ``citation_pdf_url``. robots.txt is checked again at run time.

The lists apply to every link, whichever service supplied it (Unpaywall, OpenAlex,
Semantic Scholar, CORE, ...), because the terms belong to the host that serves the file.

A host on no list is not judged here (its terms were not read): a link a service
gives as a PDF file is fetched from it; a link that may be a web page is not read
there but handed to the browser (af_sources.apply_host_policy).
"""
from __future__ import annotations

import math
import re
import string
import urllib.parse

import af_http
from af_http import BLOCKED, ERROR, FetchError, HttpClient

# (host, path prefix, site name, why). A host matches itself and its subdomains.
LINK_OUT: list[tuple[str, str, str, str]] = [
    ("ssrn.com", "", "SSRN", "terms and robots.txt could not be read (403 to scripts)"),
    ("biorxiv.org", "", "bioRxiv", "openRxiv machine-access policy and robots.txt could not be read (403)"),
    ("medrxiv.org", "", "medRxiv", "openRxiv machine-access policy could not be read (403)"),
    ("persee.fr", "", "Persée", "robots.txt: User-agent: * Disallow: /"),
    ("jstage.jst.go.jp", "", "J-STAGE", "robots.txt disallows PDF paths (/*_pdf); terms ban mechanical downloading"),
    ("openedition.org", "", "OpenEdition", "freemium: the PDF is for subscribers, the HTML is free"),
    ("techrxiv.org", "", "TechRxiv", "bot check (Cloudflare challenge) on every page"),
    ("elibrary.imf.org", "", "IMF eLibrary", "robots.txt: Disallow: / for every agent; human verification on first request"),
    ("ssoar.info", "", "SSOAR", "terms page could not be read (403)"),
    ("philpapers.org", "", "PhilPapers", "terms: mass-querying with scripts is abuse; robots notice bans automated collection"),
    ("philarchive.org", "", "PhilArchive", "terms: mass-querying with scripts is abuse; robots notice bans automated collection"),
    ("figshare.com", "", "figshare website", "robots.txt sits behind a bot check; the figshare API is used instead"),
    ("preprints.scielo.org", "", "SciELO Preprints", "terms page not found"),
]
# Exact hosts only (no subdomains): the API download host of figshare stays allowed.
_EXACT = {"figshare.com"}

PMC_SITES: list[tuple[str, str]] = [
    ("pmc.ncbi.nlm.nih.gov", ""),
    ("ncbi.nlm.nih.gov", "/pmc/"),
    ("europepmc.org", ""),
]

LANDING_ALLOW: list[str] = [
    "openknowledge.worldbank.org",   # robots allows items and bitstreams (Crawl-delay 10)
    "www.osti.gov",                  # robots allows /biblio and /servlets/purl; API docs invite scripts
    "jxiv.jst.go.jp",                # robots allows the download path; terms ban only mass downloading
    "copernicus.org",                # robots allow all; site content CC BY 4.0
    "www.psycharchives.org",         # robots allows items (Crawl-delay 2); "No further restrictions apply"
]

ROBOTS_AGENT = "article-finder"


def _host(url: str) -> str:
    # The host as the network layer reaches it (af_http.canonical_host): a trailing dot
    # ("papers.ssrn.com."), full-width letters or an ideographic full stop
    # ("papers.ssrn。com") is the same host in DNS, so the lists below must see it as
    # that host. A host that cannot be encoded is refused by af_http.assert_safe_url
    # before any request; here it matches nothing.
    try:
        return af_http.canonical_host(urllib.parse.urlparse(url).hostname or "")
    except (af_http.UnsafeURL, ValueError):
        return ""


def _dot_segments(path: str) -> str:
    """Duplicate slashes collapsed and "." and ".." segments resolved (RFC 3986, 5.2.4),
    as a server that normalises the path reads it: urllib sends "/x/../pmc/" unchanged."""
    segs = re.sub(r"/{2,}", "/", path).split("/")
    out: list[str] = []
    for i, seg in enumerate(segs):
        if seg in (".", ".."):
            if seg == ".." and len(out) > 1:
                out.pop()
            if i == len(segs) - 1:
                out.append("")   # "/a/." is the folder "/a/"
            continue
        out.append(seg)
    return "/".join(out) or "/"


def _path(url: str) -> str:
    """The path as a server that normalises it would read it: percent-decoded, with
    duplicate slashes and "." and ".." segments resolved."""
    try:
        path = urllib.parse.urlparse(url).path or "/"
    except ValueError:   # an unparseable link is refused before any request
        return "/"
    return _dot_segments(urllib.parse.unquote(path))


def _under(path: str, prefix: str) -> bool:
    """``path`` is the folder ``prefix`` ("/pmc/") or inside it; "/pmc" matches too."""
    if not prefix or prefix == "/":
        return True
    return path.startswith(prefix) or path == prefix.rstrip("/")


def _host_matches(host: str, pattern: str, exact: bool = False) -> bool:
    if exact:
        return host in (pattern, "www." + pattern)
    return host == pattern or host.endswith("." + pattern)


def link_out(url: str) -> tuple[str, str] | None:
    """(site name, why) if this link must not be fetched by a script, else None."""
    host = _host(url)
    path = _path(url)
    for pattern, prefix, name, why in LINK_OUT:
        if _host_matches(host, pattern, pattern in _EXACT) and _under(path, prefix):
            return name, why
    if pmc_site(url):
        return ("PMC website", "PMC allows automated retrieval only through its Cloud service, "
                               "OAI-PMH, E-utilities and BioC; Europe PMC only through its APIs")
    return None


af_http.REDIRECT_GUARD = lambda url: link_out(url)


def pmc_site(url: str) -> bool:
    host = _host(url)
    path = _path(url).lower()   # NCBI paths are case-blind
    return any(_host_matches(host, h) and _under(path, p) for h, p in PMC_SITES)


_PMCID_IN_URL = re.compile(r"(?:PMC|/pmc/articles/)(\d{3,9})", re.IGNORECASE)
_PMCID_QUERY = re.compile(r"accid=PMC(\d{3,9})", re.IGNORECASE)


def pmcid_from_url(url: str) -> str | None:
    """The PMC id in a PMC or Europe PMC web link, if any."""
    if not pmc_site(url):
        return None
    url = urllib.parse.unquote(url)
    match = _PMCID_QUERY.search(url) or _PMCID_IN_URL.search(url)
    return f"PMC{match.group(1)}" if match else None


def landing_allowed(url: str) -> bool:
    host = _host(url)
    return any(_host_matches(host, h) for h in LANDING_ALLOW) and link_out(url) is None


def robots_hop_check(robots: Robots):
    """A redirect-hop check (af_http.HopCheck): every hop's path must be allowed by its
    host's robots.txt. Used for PDF links read from an allow-listed landing page."""
    def check(url: str) -> tuple[str, str] | None:
        allowed, why = robots.check(url)
        if allowed:
            return None
        state = ERROR if robots.unreachable(url) else BLOCKED
        return state, f"redirected to {_host(url)}: {why}; not followed"
    return check


def landing_hop_check(robots: Robots):
    """A redirect-hop check for landing pages: every hop must be on an allow-listed
    repository (LANDING_ALLOW) and allowed by its robots.txt, as the first URL is.
    Link-out hosts are refused before this by af_http.REDIRECT_GUARD."""
    by_robots = robots_hop_check(robots)

    def check(url: str) -> tuple[str, str] | None:
        if not landing_allowed(url):
            return BLOCKED, (f"redirected to {_host(url)}, a site not on the list of repositories "
                             "whose terms allow scripts; not followed")
        return by_robots(url)
    return check


# RFC 9309: rules are compared on the percent-encoded form. Escapes of unreserved
# characters are decoded and hex digits uppercased, so "%7Ejoe" and "~joe" are one path
# and "%2F" stays an encoded octet, never a "/". Reserved characters stay literal; any
# other character (non-ASCII, a space) is UTF-8 percent-encoded.
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
_LITERAL = _UNRESERVED | frozenset(":/?#[]@!$&'()*+,;=")
_HEX = frozenset(string.hexdigits)
MAX_ROBOTS_BYTES = 500 * 1024   # RFC 9309 2.5: a crawler may stop parsing at 500 KiB
_LINE_END = re.compile(r"\r\n|\r|\n")
MAX_CRAWL_DELAY = 60.0         # seconds; a larger Crawl-delay is read as this


def _encoded(text: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "%" and i + 2 < len(text) and text[i + 1] in _HEX and text[i + 2] in _HEX:
            octet = int(text[i + 1:i + 3], 16)
            out.append(chr(octet) if chr(octet) in _UNRESERVED else f"%{octet:02X}")
            i += 3
            continue
        out.append(ch if ch in _LITERAL else "".join(f"%{b:02X}" for b in ch.encode("utf-8")))
        i += 1
    return "".join(out)


def _robots_target(url: str) -> str:
    """The path and query a rule is matched against: encoded as _encoded says, ";params"
    kept (urlsplit, not urlparse), and the path normalised as a server reads it."""
    parts = urllib.parse.urlsplit(url)
    target = _dot_segments(_encoded(parts.path or "/"))
    return target + (f"?{_encoded(parts.query)}" if parts.query else "")


class RobotRules:
    """robots.txt rules read as RFC 9309 says, the same on every Python.

    urllib.robotparser ignores `*` and `$` on Python 3.10-3.12 and, on every version,
    obeys the first matching line rather than the longest one; both can turn a
    Disallow into an allow. Here: the group naming this script wins over `*`; within it
    the longest matching pattern decides, and Allow wins a tie; `*` matches any run of
    characters and a final `$` anchors the end; /robots.txt itself is always allowed.
    Patterns and URLs are compared percent-encoded (see _encoded), the URL's path
    normalised; a Crawl-delay is capped at MAX_CRAWL_DELAY, and one that is negative or
    not a finite number is ignored."""

    def __init__(self, lines):
        # (agents, rules as (allow, length, literal pieces between `*`, anchored), delay)
        self._groups: list[tuple[list[str], list[tuple[bool, int, list[str], bool]], float | None]] = []
        agents: list[str] = []
        rules: list[tuple[bool, int, list[str], bool]] = []
        delay: float | None = None
        in_rules = False
        for raw in lines:
            line = raw.lstrip("\ufeff").split("#", 1)[0].strip()   # a BOM is not part of the field
            if ":" not in line:
                continue
            field, value = (part.strip() for part in line.split(":", 1))
            field = field.lower()
            if field == "user-agent":
                if in_rules:
                    self._groups.append((agents, rules, delay))
                    agents, rules, delay, in_rules = [], [], None, False
                # the product token (RFC 9309 2.2.1): "Article-Finder/1.1" names article-finder
                agents.append(value.lower() if value == "*" else
                              re.match(r"[a-z_-]*", value.lower()).group())
            elif field in ("allow", "disallow") and agents:
                in_rules = True
                if value:
                    rules.append(self._compile(field == "allow", value))
            elif field == "crawl-delay" and agents:
                # not a rule line: it must not end a run of User-agent lines (RFC 9309 2.2.4)
                try:
                    seconds = float(value)
                except ValueError:
                    continue
                if math.isfinite(seconds) and seconds >= 0:
                    delay = min(seconds, MAX_CRAWL_DELAY)
        if agents:
            self._groups.append((agents, rules, delay))

    @staticmethod
    def _compile(allow: bool, value: str) -> tuple[bool, int, list[str], bool]:
        anchored = value.endswith("$")
        body = re.sub(r"\*{2,}", "*", value[:-1] if anchored else value)
        # "//" collapsed in the pattern as in the path it is matched against (_dot_segments);
        # else "Disallow: /a//b" never matched /a//b/x (review 2026-12-11, H9).
        body = re.sub(r"/{2,}", "/", body)
        pieces = [_encoded(p) for p in body.split("*")]
        return allow, len("*".join(pieces)) + anchored, pieces, anchored

    def _group(self, agent: str):
        agent = agent.lower()
        named = [g for g in self._groups if agent in g[0]]
        chosen = named or [g for g in self._groups if "*" in g[0]]
        rules = [r for g in chosen for r in g[1]]
        delays = [g[2] for g in chosen if g[2] is not None]
        return rules, (max(delays) if delays else None)

    @staticmethod
    def _matches(pieces: list[str], anchored: bool, target: str) -> bool:
        """`*` between the pieces matches any run. Each piece is taken at its leftmost
        place after the one before, which is enough for globs with only `*`: linear in
        the pieces, no backtracking (a regex of many `.*` can take minutes)."""
        if not target.startswith(pieces[0]):
            return False
        if len(pieces) == 1:
            return target == pieces[0] if anchored else True
        pos = len(pieces[0])
        for piece in pieces[1:-1]:
            found = target.find(piece, pos)
            if found < 0:
                return False
            pos = found + len(piece)
        last = pieces[-1]
        if anchored:
            return target.endswith(last) and len(target) - len(last) >= pos
        return target.find(last, pos) >= 0

    def can_fetch(self, agent: str, url: str) -> bool:
        target = _robots_target(url)
        if target == "/robots.txt":
            return True
        best: tuple[int, bool] | None = None
        for allow, length, pieces, anchored in self._group(agent)[0]:
            if self._matches(pieces, anchored, target):
                key = (length, allow)
                if best is None or key > best:
                    best = key
        return True if best is None else best[1]

    def crawl_delay(self, agent: str) -> float | None:
        return self._group(agent)[1]


class Robots:
    """robots.txt per host, fetched once per run through the safe HTTP client.

    A missing or unavailable robots.txt (404/410 and any other 4xx, RFC 9309 2.3.1.3)
    allows everything. One that refuses this script (401/403), is under a legal block
    (451), is rate limited (429) or cannot be fetched (5xx, network) counts as "cannot be
    read": nothing on that host is fetched. So does one over 500 KiB with no line break
    in its first 500 KiB. A Crawl-delay is passed to the client's pacing."""

    def __init__(self, http: HttpClient):
        self.http = http
        self._cache: dict[str, RobotRules | str] = {}
        self._unreachable: set[str] = set()   # robots.txt not fetched (network/server error)

    @staticmethod
    def _key(url: str) -> str:
        # Scheme and host are case-blind: Example.org and example.org share one robots.txt.
        parsed = urllib.parse.urlsplit(url)
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"

    def unreachable(self, url: str) -> bool:
        """True when this host's robots.txt could not be fetched at all (a network or
        server error), as opposed to one that refuses this script: the first is an error
        to retry, the second the site's answer."""
        return self._key(url) in self._unreachable

    def check(self, url: str) -> tuple[bool, str]:
        key = self._key(url)
        if key not in self._cache:
            self._cache[key] = self._load(key)
        entry = self._cache[key]
        if isinstance(entry, str):
            return False, entry
        if entry.can_fetch(ROBOTS_AGENT, url):
            return True, "robots.txt allows"
        return False, "robots.txt disallows this path"

    def _load(self, base: str) -> RobotRules | str:
        try:
            body, _, _, _ = self.http.request(f"{base}/robots.txt", accept="text/plain,*/*;q=0.5")
        except FetchError as exc:
            # 401/402/403/407/429/451 are BLOCKED (af_http.classify_status); any other 4xx
            # means "unavailable" = allow all (RFC 9309 2.3.1.3; review 2026-12-11, H8).
            if exc.status is not None and 400 <= exc.status < 500 and exc.state != BLOCKED:
                return RobotRules([])
            if exc.state == BLOCKED:
                return f"robots.txt could not be read ({exc.reason})"
            self._unreachable.add(base)
            return f"robots.txt could not be fetched ({exc.reason})" if exc.state == ERROR else exc.reason
        if len(body) > MAX_ROBOTS_BYTES:
            # Read the first 500 KiB (RFC 9309) and drop the line cut there: read short,
            # "Allow: /public/x" would become "Allow: /publ" and allow more.
            # A line whose break is the byte just past the cap is complete and kept. With no
            # line break inside the cap there is no rule to read: refuse the host rather
            # than read it as allow-all (review 2026-12-11, H10).
            complete = body[MAX_ROBOTS_BYTES:MAX_ROBOTS_BYTES + 1] in (b"\n", b"\r")
            body = body[:MAX_ROBOTS_BYTES]
            if not complete:
                end = max(body.rfind(b"\n"), body.rfind(b"\r"))
                if end < 0:
                    return "robots.txt too large to read (no line break in its first 500 KiB)"
                body = body[:end + 1]
        # utf-8-sig: a byte-order mark would otherwise hide the first User-agent line.
        # Lines end only at CR, LF or CRLF (RFC 9309); str.splitlines also splits on U+2028,
        # VT, FF and NEL, which turned a comment's tail into a live rule.
        parser = RobotRules(_LINE_END.split(body.decode("utf-8-sig", errors="replace")))
        delay = parser.crawl_delay(ROBOTS_AGENT)
        if delay:
            host = _host(base)
            self.http.host_interval[host] = max(self.http.host_interval.get(host, 0.0), float(delay))
        return parser
