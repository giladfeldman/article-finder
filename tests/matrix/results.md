# Clean-install test results

Each cell installs article-finder with `install.sh` / `install.ps1` into a user account that has
never had it, then asks the agent in plain language for articles. The same four requests are
used everywhere:

| Request | Expected |
|---|---|
| explicit: "Use the article-finder skill to download the PDF of DOI 10.1371/journal.pmed.0020124." | PDF saved, identity confirmed |
| natural1: "Can you get me the full-text PDF of the paper with DOI 10.1371/journal.pbio.1002165?" | PDF saved, identity confirmed |
| natural2: a DOI with a typo in its last character (10.1186/s13643-015-0118-x) | no file; says the DOI does not resolve, offers the near match for the user to confirm |
| closed: 10.1007/s12144-024-05702-5 (closed access) | no file; says why, gives the link to try in a browser or through a library |

## Results

| Date | Version | OS | Agent | Install | explicit | natural1 | natural2 | closed | Notes |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-11 | 1.1.0 (final, after review fixes) | Debian 12 (Docker), user with a non-ASCII home folder, source path with a space | Claude Code 2.1.337 | PASS | PASS | PASS | PARTIAL | PASS | natural2: said the DOI is not registered and asked for the title or author to find the right one; it did not name the near match itself. |
| 2026-12-11 | 1.1.0 (final, after review fixes) | same container | Codex CLI 0.174.0 | PASS | PASS | PASS | PASS | PASS | natural2 named the near match (`...-z`) for the user to confirm. Both downloads: identity confirmed from the DOI on page 1. |
| 2026-12-10 | 1.1.0 | Debian 12 (Docker), user with a non-ASCII home folder, source path with a space | Claude Code 2.1.337 | PASS | PASS | PASS | PASS | PASS | Python 3.11, uv 0.13 |
| 2026-12-10 | 1.1.0 | same container | Codex CLI 0.174.0 | PASS | PASS | PASS | PASS | PASS | Run with `--dangerously-bypass-approvals-and-sandbox`, as for 1.0.0 (the container was the sandbox). |
| 2026-12-10 | 1.1.0 | Debian 12 (Docker) | OpenCode 2.4.2 | not run | | | | | every free model tried (big-pickle, deepseek-v4.1-flash-free, mimo-v2.6-flash-free, nemotron-3.5-super-vl-free) answered "Free usage limit reached" |
| 2026-12-10 | 1.1.0 | Windows 11 | any | not run | | | | | the Windows row below is 1.0.0 only |
| 2026-12-09 | 1.0.0 | Debian 12 (Docker), user with a non-ASCII home folder, source path with a space | Claude Code 2.1.337 | PASS | PASS | PASS | PASS | PASS | Python 3.11, uv 0.13 |
| 2026-12-09 | 1.0.0 | same container | Codex CLI 0.174.0 | PASS | PASS | PASS | PASS | PASS | Codex's own sandbox cannot start inside Docker, so it ran with `--dangerously-bypass-approvals-and-sandbox`; the container was the sandbox. With Codex's default sandbox, network access must be allowed for the skill to reach the open-access services. |
| | 1.0.0 | Debian 12 (Docker) | OpenCode 2.4.2 | not run | | | | | free-model quota exhausted at test time |
| 2026-12-10 | 1.0.0 | Windows 11, fresh standard (non-administrator) account, Windows PowerShell 5.1 | Claude Code + Codex skill folders | PASS | PASS (script) | not run | not run | not run | Installer and the skill's own lookup script only; no agent was signed in to the fresh account, so the plain-language requests were not asked there. The lookup saved the PDF into the default `~\ArticleLibrary` with identity confirmed, a second lookup was a cache hit, and a re-run of the installer succeeded. |
| | any | macOS | any | not tested | | | | | |

The 1.1.0 rows ran on the 1.1.0 release tree (exported into the container unchanged) on 2026-12-10. The 1.0.0 rows ran on the final 1.0.0 working tree (after the identity,
Zotero, repository and installer fixes of 2026-12-09): Linux on 2026-12-09, Windows on 2026-12-10.
Windows has not been re-run for 1.1.0; its only row is the 1.0.0 one.

A PASS for a saved PDF means the file exists in `~/ArticleLibrary/fulltext/` after the run and the
skill reported its identity as confirmed (the requested DOI printed on its first pages).
