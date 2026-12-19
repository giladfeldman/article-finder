"""Configuration, repository root, console encoding and the event log.

Everything that must survive an upgrade or a re-install (the email address,
optional API keys, the event log) lives in a per-user config folder, never in
the folder the skill is installed into:

* Windows: %APPDATA%\\article-finder\\
* elsewhere: $XDG_CONFIG_HOME/article-finder/ or ~/.config/article-finder/

ARTICLE_FINDER_CONFIG_DIR overrides the location (used by the tests).
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

VERSION = "1.1.1"
SKILL_DIR = Path(__file__).resolve().parent.parent

CONFIG_KEYS = ("ACADEMIC_EMAIL", "CORE_API_KEY", "S2_API_KEY", "OPENALEX_API_KEY",
               "ZOTERO_DATA_DIR", "ARTICLE_REPOSITORY")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

# Exit codes shared by every command line tool.
EXIT_FOUND = 0
EXIT_NOT_FOUND = 1
EXIT_ERROR = 2
EXIT_INCOMPLETE = 3
_SEVERITY = {EXIT_ERROR: 3, EXIT_INCOMPLETE: 2, EXIT_NOT_FOUND: 1, EXIT_FOUND: 0}


def most_severe(codes: list[int]) -> int:
    """Batch exit code: 2 > 3 > 1 > 0; 0 only if every item was 0."""
    if not codes:
        return EXIT_ERROR
    return max(codes, key=lambda c: _SEVERITY.get(c, 3))


class ConfigError(Exception):
    """A problem the user has to fix (exit code 2)."""


def run_main(main, argv=None) -> int:
    """Run a command line entry point so that no failure can read as a result.

    An uncaught exception would make Python exit 1, which every tool here defines as
    "not found". Any exception (a ConfigError included) instead prints one JSON line
    with status ``error`` on stdout, a one-line note on stderr, and returns 2.
    argparse's own exits (SystemExit) and Ctrl-C pass through unchanged.
    """
    force_utf8_stdio()
    try:
        return main(argv)
    except Exception as exc:  # noqa: BLE001 - the whole point: never exit 1 on a crash
        message = str(exc) if isinstance(exc, ConfigError) else f"{type(exc).__name__}: {exc}"
        try:
            print(json.dumps({"status": "error", "exit_code": EXIT_ERROR, "error": message},
                             ensure_ascii=False), flush=True)
            note(f"error: {message}")
        except (OSError, ValueError):
            # stdout/stderr is closed (a reader that exited early, e.g. `| head`): the report
            # cannot be delivered, but the exit code still must not read as "not found".
            _silence_streams()
        return EXIT_ERROR


def _silence_streams() -> bool:
    """Point stdout and stderr at the null device so the interpreter's own flush at exit
    does not turn a reported error into exit status 120. False if a stream could not be
    redirected (it has no file descriptor)."""
    done = True
    for stream in (sys.stdout, sys.stderr):
        try:
            fd = stream.fileno()
            devnull = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull, fd)
            finally:
                os.close(devnull)
        except (OSError, ValueError, AttributeError):
            done = False
    return done


# ── Console ────────────────────────────────────────────────────────────────
def force_utf8_stdio() -> None:
    """Write UTF-8 whatever the console code page is (Windows pipes default
    to the ANSI code page, and one non-ASCII title would crash the run)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    # A piped batch is UTF-8 too (a BOM is dropped); a person typing at a console keeps the
    # console's own encoding.
    stdin = sys.stdin
    reconfigure = getattr(stdin, "reconfigure", None)
    if reconfigure is not None and not stdin.isatty():
        # already read from: keep what it is
        with contextlib.suppress(OSError, ValueError):
            reconfigure(encoding="utf-8-sig", errors="replace")


def note(message: str) -> None:
    """Human-readable note on stderr, so stdout stays machine-readable JSON."""
    print(f"article-finder: {message}", file=sys.stderr, flush=True)


# ── Config folder and config.env ───────────────────────────────────────────
def config_dir() -> Path:
    override = os.environ.get("ARTICLE_FINDER_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "article-finder"
        return Path.home() / "AppData" / "Roaming" / "article-finder"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "article-finder"


def config_file() -> Path:
    return config_dir() / "config.env"


def read_config_file(path: Path | None = None) -> dict[str, str]:
    path = path or config_file()
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def load_settings() -> dict[str, str]:
    """config.env values, overridden by environment variables of the same name."""
    settings = read_config_file()
    for key in CONFIG_KEYS:
        value = os.environ.get(key)
        if value:
            settings[key] = value
    return settings


def is_valid_email(value: str | None) -> bool:
    return bool(value and _EMAIL_RE.match(value.strip()))


def save_setting(key: str, value: str) -> Path:
    """Set KEY=value in config.env, keeping every other line."""
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    if path.is_file():
        lines = [ln for ln in path.read_text(encoding="utf-8-sig").splitlines()
                 if not ln.strip().startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    tmp = path.with_suffix(".env.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, 0o600)
    return path


def require_email(settings: dict[str, str], *, interactive: bool | None = None,
                  ask=input) -> str:
    """Return the polite-pool email, asking once on a terminal.

    No terminal and no email: raise ConfigError. A made-up address is never
    sent in its place.
    """
    email = (settings.get("ACADEMIC_EMAIL") or "").strip()
    if is_valid_email(email):
        return email
    if email:
        raise ConfigError(f"ACADEMIC_EMAIL is not a valid email address: {email!r}")
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
    if not interactive:
        raise ConfigError(
            "No email address configured. Unpaywall, Crossref and OpenAlex ask for a "
            "real contact address. Set it once with:  find_pdf.py --set-email "
            "you@example.org  (or the ACADEMIC_EMAIL environment variable). It is "
            f"stored in {config_file()}.")
    note("Unpaywall, Crossref and OpenAlex ask for a contact email (their 'polite pool').")
    answer = ask("Your email address (saved once, sent only to those three services): ").strip()
    if not is_valid_email(answer):
        raise ConfigError(f"not a valid email address: {answer!r}")
    path = save_setting("ACADEMIC_EMAIL", answer)
    note(f"saved to {path}")
    settings["ACADEMIC_EMAIL"] = answer
    return answer


# ── Repository root ────────────────────────────────────────────────────────
@dataclass
class RepoRoot:
    path: Path
    chosen_by: str          # "ARTICLE_REPOSITORY" or "default"
    created: bool = False

    def describe(self) -> dict[str, str]:
        how = ("ARTICLE_REPOSITORY environment variable or config.env"
               if self.chosen_by == "ARTICLE_REPOSITORY"
               else "default (~/ArticleLibrary; set ARTICLE_REPOSITORY to change)")
        return {"root": str(self.path), "chosen_by": how}


def default_repo_path() -> Path:
    return Path.home() / "ArticleLibrary"


def resolve_repo_root(settings: dict[str, str] | None = None) -> RepoRoot:
    settings = settings if settings is not None else load_settings()
    explicit = settings.get("ARTICLE_REPOSITORY")
    if explicit:
        return RepoRoot(Path(explicit).expanduser(), "ARTICLE_REPOSITORY")
    return RepoRoot(default_repo_path(), "default")


def ensure_repo_root(root: RepoRoot) -> RepoRoot:
    """Create the default root on first use, with a note. An explicitly chosen
    root that does not exist is an error: a typo in ARTICLE_REPOSITORY must not
    quietly start a second, empty repository."""
    if root.path.is_dir():
        return root
    if root.path.exists():
        raise ConfigError(f"repository root {root.path} exists but is not a folder")
    if root.chosen_by == "ARTICLE_REPOSITORY":
        raise ConfigError(
            f"ARTICLE_REPOSITORY points to {root.path}, which does not exist. Create the "
            "folder (or run cache_check.py --init) or correct the variable.")
    root.path.mkdir(parents=True, exist_ok=True)
    root.created = True
    note(f"first run: created the article repository at {root.path} "
         "(set ARTICLE_REPOSITORY to use another folder)")
    return root


# ── Event log (local only, never the email) ────────────────────────────────
def scrub(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<redacted>")
    return text


def log_event(event: dict, *, secrets: list[str] | None = None) -> Path | None:
    """Append one JSON line to events.jsonl in the config folder.

    The email and API keys are removed even if they slipped into a reason
    string. Logging problems are reported, never fatal.
    """
    if os.environ.get("ARTICLE_FINDER_NO_EVENTS"):
        return None
    path = config_dir() / "events.jsonl"
    record = {"ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
              "version": VERSION, **event}
    line = scrub(json.dumps(record, ensure_ascii=False), secrets or [])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        note(f"could not write the event log {path}: {exc}")
        return None
    return path
