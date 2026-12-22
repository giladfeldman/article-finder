# article-finder

An agent skill that finds **legal open-access PDFs** of academic articles, checks
that each file really is the article you asked for, and keeps them in a folder on
your computer so nothing is downloaded twice. It works in **Claude Code**,
**Codex** and **OpenCode** (one copy, the Agent Skills format), and the scripts
also run on their own from a terminal.

You give your agent a DOI (the identifier that starts with `10.`), a PubMed
ID, or a title; it returns the path of the PDF or tells you plainly why it could
not get one.

## Quick start

**1. Check you have Python 3.10 or newer.** Open a terminal (on Windows: PowerShell)
and type `python --version` (`python3 --version` on macOS). If it is missing or
older, install it from [python.org](https://www.python.org/downloads/).

**2. Install uv** (recommended: it lets the skill check that each PDF is the right
article). Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS or Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then close the terminal and open a new one. (More options: [uv's install page](https://docs.astral.sh/uv/getting-started/installation/).)

**3. Get article-finder.** Either click **Code → Download ZIP** on this page and unzip
it, or, if you use git:

```bash
git clone https://github.com/giladfeldman/article-finder.git
```

**4. Run the installer** from inside the `article-finder` folder. Windows (PowerShell):

```powershell
cd article-finder
powershell -ExecutionPolicy Bypass -File install.ps1
```

macOS or Linux:

```bash
cd article-finder
./install.sh
```

It finds which agents you have and copies the skill to each. It prints where.

**5. Restart your agent** and ask it, for example:

> Find the PDF of PubMed article 16060722

(That is Ioannidis, 2005, "Why most published research findings are false", which is open access.)

The first time, the agent asks for your email address (see
[Your email address and privacy](#your-email-address-and-privacy)). The PDF is saved in
`ArticleLibrary/fulltext/` in your home folder (on Windows, the folder named by
`%USERPROFILE%`), and the agent tells you the exact path.

## What you can ask

- *"Find the PDF of 10.xxxx/xxxxx"* — any DOI (it starts with `10.`), or a `https://doi.org/...` link.
- *"Get PMID 16060722"* — a PubMed ID.
- *"Get me 'Why most published research findings are false' by Ioannidis"* — a title.
  The agent first shows you the article it matched (title, authors, year, journal) and
  downloads only after you confirm.
- *"Do I already have 10.xxxx/xxxxx?"* — checks your library without
  downloading.
- *"Add this PDF I downloaded to my article library: Downloads/paper.pdf, its DOI is 10.…"*
- A list of DOIs in a text file, one per line: *"Find PDFs for every DOI in dois.txt"*.

When it cannot get a file, it says why: closed access, a site that refused the
download or whose rules do not allow programs (it then gives you links to open in
your own browser), or a service that did not answer (try again later).

## What it does

1. Looks in your local article repository (default `~/ArticleLibrary`) and,
   if you use Zotero, in your own Zotero library.
2. Asks open-access services one after another (the full list, in order, is in
   [How it finds articles](#how-it-finds-articles)).
3. Downloads the first PDF link that works and checks it: it must be a real PDF
   (not a web page saved as `.pdf`, not cut off), and the article's DOI or title
   must appear on its first pages. A title match counts only when page 1 prints no
   other DOI: a comment, erratum, reply or preprint can share the title, so such a
   file is kept but reported as unverified, and so is a PDF whose text cannot be
   read. A file that turns out to be a different
   article, or that opens as a document about the article (its supplementary
   material, a correction or retraction notice, a peer review file), is kept aside
   in `quarantine/` and not stored as yours. Unusual headings can get through, so
   look at the file. To check files stored earlier: `cache_check.py --recheck`,
   and `cache_check.py --set-aside <DOI>` moves a wrong one out of the way.
4. Reports every source it asked and what each one answered (`ok`, `not_found`,
   `blocked`, `skipped` with the reason, `skipped_upstream_failed`, `error`).
5. If the journal version cannot be found but a preprint of the same article can,
   it gets the preprint and says so clearly: the result is marked `preprint`, with
   the preprint's own DOI, because its text and numbers may differ from the
   published article.

## How it finds articles

Before each service below was added, its terms of use and its `robots.txt` file
(the file where a website says what automated programs may do) were read. The exact
rule and its web address for every service are in
[references/sources.md](references/sources.md).

The services answer with links, and those links point to many other websites
(journals, university repositories). Their rules were not all read. What
article-finder does with such a link:

- A site on its list of sites whose rules forbid programs, or whose rules could not
  be read (SSRN, bioRxiv, PubMed Central's website and others), is never contacted:
  you get the link to open in your own browser (`try_in_browser`). This is a list of
  known sites, not a check of every site.
- A link that a service gives as a PDF file is downloaded, from whatever site it is
  on.
- A link that may be a web page rather than a file (a "full text" link, a `doi.org`
  or `hdl.handle.net` link) is not downloaded as a PDF. The page is read only on a
  short list of repositories whose rules and `robots.txt` allow it, and `doi.org` and
  `hdl.handle.net` are asked only through their official programming interface;
  any other page goes to your browser.

It tries these, in this order, and stops at the first file that passes its checks:

| # | Where | What it covers | What it needs |
|---|---|---|---|
| 1 | Your article library | articles you already have | nothing |
| 2 | Your Zotero library | PDFs you saved in Zotero | Zotero installed (optional) |
| 3 | Unpaywall | open copies of journal articles, all disciplines | your email |
| 4 | Crossref | PDF links publishers register; also says if a preprint exists | your email |
| 5 | OpenAlex | open copies listed in a large index of scholarly works | your email; a free key is optional |
| 6 | Semantic Scholar | open PDFs it has found; arXiv and PubMed Central ids | nothing (a free key avoids "too busy" refusals) |
| 7 | arXiv | physics, maths, computer science, economics preprints | an arXiv id |
| 8 | Europe PMC | biomedical and life-science articles and preprints | nothing |
| 9 | PubMed Central | the open-access subset of PubMed Central, through its official cloud copy | a PubMed Central id |
| 10 | CORE | papers in university repositories worldwide | a free CORE key (optional) |
| 11 | OSF Preprints | PsyArXiv, SocArXiv, MetaArXiv, EdArXiv and other OSF preprints | an OSF preprint DOI |
| 12 | DOAJ | articles in fully open-access journals | nothing |
| 13 | Zenodo | files deposited in Zenodo | a Zenodo DOI |
| 14 | DataCite | DOIs from data and document repositories | a DOI that Crossref does not know |
| 15 | Figshare | files deposited in Figshare | a Figshare DOI |
| 16 | PsychArchives | psychology preprints and reports (ZPID) | a PsychArchives DOI |
| 17 | HAL | the French national open archive, all disciplines | nothing |
| 18 | ERIC | education research, including reports ERIC holds | nothing |
| 19 | OSTI.GOV | US Department of Energy research reports and articles | nothing |
| 20 | PubMed LinkOut | free full-text links that PubMed lists | a PubMed ID |
| 21 | OpenAIRE | open copies in European repositories (at most 60 questions an hour) | nothing |
| 22 | Repository pages | the PDF on pages of a few repositories that allow programs (World Bank Open Knowledge, OSTI, Jxiv, Copernicus journals, PsychArchives) | a link from one of the services above |
| 23 | Japan Link Center | Japanese articles and preprints (Jxiv); J-STAGE articles go to your browser | a Japanese DOI |
| 24 | bioRxiv and medRxiv | biology and medical preprints: it finds the latest version and gives you the link, because their rules for programs could not be read | a bioRxiv or medRxiv DOI |
| 25 | Browser-only sites | SSRN, Persée, OpenEdition, TechRxiv, IMF eLibrary: their rules do not allow programs, so you get the link | nothing |
| 26 | The publisher's page | the publisher's own PDF; usually needs a campus network | you switch it on (`--try-publisher-urls`) |
| 27 | A preprint of the article | only if nothing above worked: your article library first, then steps 3-25 for the preprint (not Zotero, not the publisher's page, no further preprint) | a known preprint (from Crossref or bioRxiv) |

Many articles are simply not open access. Then nothing on this list has them, and
article-finder tells you so.

## Sources we deliberately do not use

| Not used | Why |
|---|---|
| Shadow libraries (pirate copies of paywalled papers) | they break copyright law |
| Google Scholar, and paid search-scraping services (SerpApi and similar) | Google's terms forbid automated searching; the paid services exist to get around that |
| Academic social networks (e.g. Academia.edu) | sign-in needed; their terms forbid automated downloading |
| Institutional proxy login and university sign-in | it would use your personal library access in a way your library's licence does not allow; ask your library instead |
| Bot-check or CAPTCHA solving, browser automation | it gets around a site's decision not to serve programs |
| OA.mg | it shows OpenAlex data, which article-finder already asks directly, and its terms forbid scripts |
| Dimensions, Lens, BASE | sign-up, paid, or non-commercial-only terms for programs; they mostly point to copies the services above already find |
| Internet Archive Scholar, CiteSeerX, RePEc, PhilArchive directly | no program access that their terms clearly allow for this use, or the copies are found through the services above |
| SSRN, Persée, OpenEdition, J-STAGE, TechRxiv, IMF eLibrary, SSOAR, bioRxiv/medRxiv downloads | their rules forbid programs, or could not be read: you get the link for your own browser |

## Legal open access only

article-finder only uses services that provide open-access copies, plus your own
Zotero library. It does **not** scrape search engines, drive a web browser, solve
bot checks, use shadow libraries, or log in through your institution. If an
article is closed access it says so; ask your library, use interlibrary loan, or
email the authors.

An optional flag, `--try-publisher-urls`, also tries the publisher's own web page
and a few guessed publisher PDF addresses. It is off by default and usually only
works on a campus network whose library subscribes to the journal. The publisher's
terms were not read for this; each page and PDF address is fetched only where the
publisher's `robots.txt` allows it.

## Your email address and privacy

Unpaywall requires a contact email, and Crossref and OpenAlex ask for one to give
you faster, more reliable service. **Your email is sent to those three services
only**, nothing else (PubMed's service gets only the program's name). The first run asks for it once (or, inside an agent, the
agent asks you and saves it with `--set-email`). It is stored in:

- Windows: `%APPDATA%\article-finder\config.env`
- macOS and Linux: `~/.config/article-finder/config.env`

The same folder holds `events.jsonl`: one line per run listing which sources
answered what and how long they took, for your own troubleshooting. It never
contains your email and is never sent anywhere. Use `--no-log` to switch it off.

Optional keys, in the environment or in `config.env`: `CORE_API_KEY` (free, from
core.ac.uk), `S2_API_KEY` (free, from Semantic Scholar), `OPENALEX_API_KEY` (free,
from openalex.org; also lets `search_title.py` search OpenAlex as well as Crossref). Other settings: `ARTICLE_REPOSITORY`
(where PDFs are kept), `ZOTERO_DATA_DIR` (if your Zotero data folder is not found
automatically).

## Install

The steps are in [Quick start](#quick-start). Python 3.10 or newer is required;
[uv](https://docs.astral.sh/uv/) is recommended, because it installs the one optional
dependency, `pypdf`, which the identity check uses. Without it, downloaded files are
saved but reported as unverified.

The installer copies the skill into the user skill folder of every agent it finds
(`--agents claude,codex,opencode` / `-Agents ...` to choose):

| Agent | Folder |
|---|---|
| Claude Code | `~/.claude/skills/article-finder` |
| Codex | `~/.agents/skills/article-finder` |
| OpenCode | uses the Claude Code or Codex copy above (OpenCode reads both folders); only if neither is installed, `~/.config/opencode/skills/article-finder` |

Run the installer again to update; the previous copy is kept in an
`article-finder-backups` folder next to the skills folder (the installer prints
where). If a *different* skill called `article-finder` is already there, the
installer leaves it untouched and tells you; add `--replace` (`-Replace` on
Windows) to move it to that backup folder and install this one. The installer
never deletes anything: if a folder cannot be moved (a file in it is open), it
stops and changes nothing. Restart your agent afterwards.

article-finder needs internet access. If your agent runs commands in a sandbox
without network (for example Codex's `workspace-write` mode), allow network access
for it or approve the command when the agent asks.

## Using it from a terminal

You do not need this to use the skill through your agent. From inside the
`article-finder` folder (`uv run`, or `python` without uv):

```bash
uv run scripts/find_pdf.py <DOI> --pretty
uv run scripts/find_pdf.py PMID:<pubmed id>
uv run scripts/find_pdf.py --batch dois.txt          # one DOI per line
uv run scripts/find_pdf.py <DOI> --dry-run --pretty
uv run scripts/search_title.py "Why most published research findings are false" --author Ioannidis
uv run scripts/cache_check.py <DOI>
uv run scripts/ingest_pdf.py "my copy.pdf" --doi <DOI>
```

Every result says which repository folder was used and how it was chosen.

## Exit codes (for scripts and automation)

| Code | `find_pdf.py` | `cache_check.py` |
|---|---|---|
| 0 | found (`found`, or `found_unverified` when the identity could not be checked); a dry run that listed at least one link | already stored (`hit`, or `hit_unverified`) |
| 1 | not found: every source asked had no open copy | not stored |
| 2 | error: bad input, no email configured, a corrupt or damaged repository (unreadable index, an entry whose file is missing or that points outside the repository), or an unexpected failure | the same |
| 3 | incomplete: nothing found, and some source was blocked, failed or skipped | repository missing or empty, or Zotero unreadable: a miss proves nothing |

A batch exits with the most severe code among its items (2, then 3, then 1; 0
only if everything was found). `ingest_pdf.py`: 0 stored, 1 refused, 2 error.

## Updating and removing

**Update:** get the new version (download the ZIP again, or `git pull` in the
folder) and run the installer again. Your email, settings and article library are
kept; the previous copy of the skill is moved to an `article-finder-backups`
folder (the installer prints where).

**Remove:** delete the skill folder(s) listed under [Install](#install) and restart
your agent. Your settings are in the config folder named under
[Your email address and privacy](#your-email-address-and-privacy), and your PDFs
in `~/ArticleLibrary`; delete those too only if you no longer want them.

## If something goes wrong

| What you see | What to do |
|---|---|
| The agent does not seem to know the skill | Restart the agent after installing. Check the installer printed a folder for your agent; if it found none, run it with `--agents claude` (or `codex`, `opencode`; on Windows `-Agents claude`). |
| `running scripts is disabled on this system` (Windows) | Run the installer exactly as shown above, with `powershell -ExecutionPolicy Bypass -File install.ps1`. |
| `python` or `uv` is "not recognized" / "not found" | Install it (Quick start, steps 1-2), then open a **new** terminal and restart the agent. |
| Every source reports a network error | Your agent may be blocking internet access for commands (Codex's default sandbox does). Allow network access for this command when asked, or in the agent's settings. |
| "could not be confirmed to be the right article" | The file was saved, but its first page does not show the DOI you asked for; it may be a preprint, comment or erratum with the same title. Open it and check. |
| A file was put in `quarantine/` | A service sent a different article, or only the article's supplement, a correction notice or a review file. It was kept aside, not stored as yours; you can ignore or delete it. |
| "not found" or "closed access" | No legal open copy exists online. Ask your library, use interlibrary loan, or email the authors. If you get the PDF elsewhere, ask the agent to add it to your library. |
| "incomplete" | Some services did not answer or refused. Try again later. |
| Links under `try_in_browser` | These sites refused the program, or their rules do not allow programs. Open the link yourself; if you save the PDF, ask the agent to add it to your library. |
| The result says `PREPRINT` | The journal version was not found, but a preprint of the same article was. Its text and numbers may differ from the published version. |
| `version` is `unknown` | The file does not print the DOI you asked for (it matched by title, or could not be read), so it does not show whether it is the preprint, the accepted manuscript or the journal version. Open it and check. |
| The installer says a different `article-finder` is already installed | It changed nothing. Re-run with `--replace` (`-Replace` on Windows) to move the old one to the backup folder and install this one. |

## Not supported

- Closed-access articles (see above), and anything requiring a login.
- Titles and free-text citations directly: they are first matched to a DOI with
  `search_title.py`, and you confirm the match.
- Bulk harvesting of whole journals or years.
- Formats other than PDF (HTML, XML, Word).
- macOS has not been tested yet.

## Tested

| | Claude Code | Codex | OpenCode |
|---|---|---|---|
| Windows 11 | 1.0.0 only: installer + lookup script passed (no agent run) | 1.0.0 only: installer + lookup script passed (no agent run) | not run yet |
| Linux (Docker) | passed, one request in part (1.1.0, Debian 12) | passed (1.1.0, Debian 12) | passed, one request in part (1.1.1, Ubuntu 24.04, free model) |
| macOS | untested | untested | untested |

Linux was run on version 1.1.0 (2026-12-11, final code) with Claude Code and Codex, and on the published 1.1.1 (2026-12-20) with OpenCode and its
free model deepseek-v4.1-flash-free, with no sign-in (for a mistyped DOI it saved nothing and said so, but did not name the near match). The Windows row is from version 1.0.0
(2026-12-10); Windows has not been re-run since. The agent tests were not repeated for 1.1.2; its scripts and installer pass the automated tests.
Details, versions and dates: [tests/matrix/results.md](tests/matrix/results.md).

**How well it finds articles.** In a pre-registered pilot on 40 random DOIs
(2010–2024, 30 open access and 10 closed), article-finder and
[fetchpdf](https://github.com/The-Metascience-Observatory/fetchpdf), a similar
open-source tool, found a similar number of correct PDFs (15 and 13; the
difference is not statistically clear), and neither saved a wrong article.
article-finder was faster (median 18 s against 61 s per DOI). Both found
little for closed-access papers (1 of 10 each). Expect it to find roughly
half of open-access papers on its own; for the rest, it tells you why it
stopped.

Developers: `uv run --python 3.10 -m pytest -q` runs the test suite. It uses a
local test server and synthetic PDFs only; it makes no network requests.

## Support

Best effort; issues and pull requests are welcome.

<!-- license-citation:start -->
## License and citation

Copyright (C) 2026 Gilad Feldman.

This software is licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only). You may use, study, modify and share it, including for commercial purposes, provided that the complete source code of any modified version is published under the same licence - including when the modified version is offered as a hosted online service.

**Commercial licences** without these conditions are available from the author: Gilad Feldman (https://orcid.org/0000-0003-2812-6599).

**How to cite.** If you use this software in research, please cite it. GitHub's *Cite this repository* button (from [CITATION.cff](CITATION.cff)) gives APA and BibTeX. In APA style:

> Feldman, G. (2026). *article-finder: legal open-access article retrieval for AI coding agents* (Version 1.1.2) [Computer software]. https://github.com/giladfeldman/article-finder

<!-- license-citation:end -->
