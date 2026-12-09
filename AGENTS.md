# manuscript-studio: working rules for AI assistants

This folder is a workspace for writing LaTeX papers. It holds the studio (a local web page with an editor and a live PDF) and, next to it, one folder per paper.

```
<this folder>/
  start_studio.cmd, start_studio.sh   start the studio (http://127.0.0.1:8642/)
  studio/studio.py                    the server (aiohttp): compiles, watches files, serves the page
  studio/viewer/                      the page: index.html, studio.js, studio.css, vendor/ (pdf.js, CodeMirror)
  studio/template/                    copied to make a new paper (AASTeX v7.0.2)
  <paper>/                            one folder per paper; a folder is a paper when it holds main.tex
```

## Setting up on a new computer
1. Check the requirements: Python 3.10 or later, `pip install -r studio/requirements.txt` (aiohttp), and a TeX distribution with `pdflatex`, `bibtex`, and `synctex` on PATH (MiKTeX on Windows, MacTeX on macOS, TeX Live on Linux).
2. Start the studio: `start_studio.cmd` on Windows, `sh start_studio.sh` on macOS or Linux. Leave that window open.
3. Open http://127.0.0.1:8642/. Make the first paper from the paper menu (top left), or create `<paper>/` by copying `studio/template/`.

## Working on a paper
- Each paper folder has its own `AGENTS.md` (from the template). Read it before editing that paper; it has the rules for figures, tables, and submission.
- Edit the files on disk. The studio compiles a paper whenever its sources change and shows errors in the page; the log is `<paper>/build/main/main.log`. Do not start a second server.
- To add an existing manuscript, make `<paper>/` here and put `main.tex` and its files in it. The two-column preview appears only when `main_twocolumn.tex` exists.
- Paper folder names use letters, digits, and `. _ -`. Folders starting with `.` or `_` are not papers.

## Papers stay out of this repository
- This repository tracks only the studio (see `.gitignore`). Never add a paper folder to it.
- Keep each paper in its own git repository, private unless the author says otherwise. Do not push a paper anywhere without being asked.

## Changing the studio
- `studio/studio.py` restarts itself when it is saved (when started with the start script), and open pages reload when `studio/viewer/` changes. A `studio.py` that does not compile is ignored, so check the console after editing.
- The server must keep binding to 127.0.0.1 only, and keep the Host/Origin checks and the `X-Paper-Editor` header on write requests.
- All file access from the page goes through `safe_path()`, which keeps it inside one paper folder. Keep it that way.
- Do not edit `studio/viewer/vendor/` or the AAS files in `studio/template/` (`aastex702.cls`, `aasjournalv7.1.bst`, `orcid-ID.png`).
- After a change, open the page and check that a paper still compiles and that switching papers works.

## Commits
- Write commit messages and pull requests as the repository owner. Do not add `Co-Authored-By` lines, "Generated with" lines, or any other AI attribution to commits, pull requests, or files.
