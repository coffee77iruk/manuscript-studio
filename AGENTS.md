# manuscript-studio: working rules for AI assistants

This folder is a workspace for writing papers in LaTeX or Word (.docx). It holds the studio (a local web page with an editor and a live PDF) and, next to it, one folder per paper.

```
<this folder>/
  start_studio.cmd, start_studio.sh   start the studio (http://127.0.0.1:8642/)
  studio/studio.py                    the server (aiohttp): compiles, watches files, serves the page
  studio/docx_text.py                 Word papers: the text of a .docx (one line per paragraph) and writing it back
  studio/journals.py                  journal formats: a new paper in a journal's format; an AASTeX paper rewritten for another journal
  studio/journal_files/               the journals' official files, fetched when a journal is first used (not committed)
  studio/viewer/                      the page: index.html, studio.js, studio.css, vendor/ (pdf.js, CodeMirror)
  studio/template/                    what every new paper folder starts with (no journal files)
  studio/open_studio.py               start the studio when it is not running and open the page (any system)
  integrations/claude-code/           Claude Code plugin (button, /studio); listed in .claude-plugin/marketplace.json
  integrations/codex/                 Codex skill; studio/install_codex_skill.py installs it
  <paper>/                            one folder per paper; a folder is a paper when it holds main.tex (LaTeX) or main.docx (Word)
```

## Setting up on a new computer
1. Check the requirements: Python 3.10 or later, `pip install -r studio/requirements.txt` (aiohttp), and, for LaTeX papers, a TeX distribution with `pdflatex`, `bibtex`, and `synctex` on PATH (MiKTeX on Windows, MacTeX on macOS, TeX Live on Linux). For Word papers, the PDF preview needs Microsoft Word (Windows) or LibreOffice; TeX is then not needed, and the studio starts without it.
2. Start the studio: `start_studio.cmd` on Windows, `sh start_studio.sh` on macOS or Linux. Leave that window open. On Windows, `start_studio_hidden.vbs` starts it without a window (only when it is not running) and opens the page; run it with `wscript` to bring a stopped studio back.
3. Open http://127.0.0.1:8642/. On first start the page asks the author's name, the task (paper, CV, other) and, for a paper, the journal, and makes the first folder; the answers are in `studio/.profile.json`. No journal is the default; the studio downloads a journal's official files when it is first used (A&A blocks automatic downloads: the author downloads its zip and uploads it in the page).

## Working on a paper
- When the author asks to open the studio, run `python studio/open_studio.py` (add `--paper NAME` for one paper). It starts the studio in the background when it is not running and opens the page.
- Each paper folder has its own `AGENTS.md` (from the template). Read it before editing that paper; it has the rules for figures, tables, and submission.
- Edit the files on disk. The studio compiles a paper whenever its sources change and shows errors in the page; the log is `<paper>/build/main/main.log`. Do not start a second server.
- To add an existing manuscript, make `<paper>/` here and put `main.tex` and its files in it (or a Word file as `main.docx`). The two-column preview appears only when `main_twocolumn.tex` exists.
- A Word paper (`main.docx`) is a binary file: change its text with `studio/docx_text.py` (`read_text`, `write_text`), never by rewriting the file by hand, so formatting, pictures, equations, footnotes and tables are kept.
- To move an AASTeX paper to another journal's format when the author asks, call `journals.convert(src, dest, journal)` in `studio/journals.py` (after `journals.fetch(journal)` if `journals.ready(journal)` is false): it writes a new folder and leaves the original as it is. Then resolve the `TODO`s it leaves, following the journal's instructions for authors. The page has no button for this.
- Paper folder names use letters, digits, and `. _ -`. Folders starting with `.` or `_` are not papers.

## Papers stay out of this repository
- This repository tracks only the studio (see `.gitignore`). Never add a paper folder to it.
- Keep each paper in its own git repository, private unless the author says otherwise. Do not push a paper anywhere without being asked.

## Changing the studio
- `studio/studio.py` restarts itself when it, `studio/docx_text.py`, or `studio/journals.py` is saved (when started with the start script), and open pages reload when `studio/viewer/` changes. A `studio.py` that does not compile is ignored, so check the console after editing.
- The server binds to 127.0.0.1. Only while a paper is shared (the 공유 button) does it also listen on the network address and, if `cloudflared` is installed, open a tunnel. Requests that come that way are guests: they need a share token of the paper they ask for (the edit token or the read-only token) and are refused everything in `GUEST_BLOCKED`; a read-only guest is also refused every request that is not a GET, and its edits on `/api/live` are ignored. Keep the Host/Origin checks, the `X-Paper-Editor` header on write requests, and the Origin check on the WebSocket.
- A shared paper is edited through `/api/live` (see "Sharing and live editing" in `studio.py` and `studio.js`). Edit its files on disk as usual: the server brings disk changes into the shared text.
- `studio/.history/` (automatic snapshots), `studio/.shares.json` and `studio/.profile.json` (the first-start answers) are made while running and are not committed.
- All file access from the page goes through `safe_path()`, which keeps it inside one paper folder. Keep it that way.
- Do not edit `studio/viewer/vendor/`. Do not commit journal files (classes, styles) to this repository: they are fetched into `studio/journal_files/` when needed.
- After a change, open the page and check that a paper still compiles and that switching papers works.

## Releases
- A release bumps `VERSION` (MAJOR.MINOR.PATCH), adds a section to `CHANGELOG.md`, and is tagged `vX.Y.Z` on the commit that is pushed. Installed studios read `VERSION` from the `main` branch on GitHub once a day and tell the user when it is newer, so bump it only together with the code it describes.
- Users update with `git pull`; keep changes compatible with existing paper folders and with `studio/.history/` and `studio/.shares.json` made by earlier versions.

## Commits
- Write commit messages and pull requests as the repository owner. Do not add `Co-Authored-By` lines, "Generated with" lines, or any other AI attribution to commits, pull requests, or files.
