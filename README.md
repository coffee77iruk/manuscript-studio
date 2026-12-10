# manuscript-studio

A local, Overleaf-like page for writing papers in LaTeX or in Word (.docx): file tree and editor on the left, the PDF on the right, for every paper folder in one workspace. It runs on your own computer (127.0.0.1 only) and is meant to be used together with an AI assistant such as Claude: you ask for changes in the chat, the assistant edits the files, and the page recompiles and shows the result.

한국어 안내: [README.ko.md](README.ko.md)

## Quick start with Claude

Give Claude access to an empty folder and paste this:

> Clone https://github.com/coffee77iruk/manuscript-studio into this folder, read AGENTS.md, and set it up on this computer: check Python, aiohttp, and the TeX tools (or, for Word papers, Word or LibreOffice), and tell me what is missing. Then tell me how to start the studio.

## Updating

Run `git pull` in the studio folder. The running server restarts itself and open pages reload; your paper folders are not touched. The paper menu (top left) shows the installed version and says when a newer one is out. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Manual setup

Requirements: Python 3.10 or later, and
- for LaTeX papers: a TeX distribution with `pdflatex`, `bibtex`, and `synctex` (MiKTeX, MacTeX, or TeX Live);
- for Word papers: Microsoft Word (Windows) or [LibreOffice](https://www.libreoffice.org/) (any system), which make the PDF preview. Without either, Word papers can still be edited and saved.

TeX is not needed if you write only Word papers: the studio starts without it.

```
git clone https://github.com/coffee77iruk/manuscript-studio.git
cd manuscript-studio
pip install -r studio/requirements.txt
start_studio.cmd          # Windows (or double-click it)
sh start_studio.sh        # macOS, Linux
```

Then open http://127.0.0.1:8642/. Closing the window stops the server. Use `--port 9000` to change the port and `--workspace <folder>` to show the papers of another folder.

## Papers

One folder per paper, next to `studio/`. A folder is a paper when it holds `main.tex` (LaTeX) or `main.docx` (Word).

- **Switch**: click the paper name at the top left. `http://127.0.0.1:8642/?paper=<folder>` opens a paper directly, and different browser tabs can show different papers.
- **First start**: the page asks your name, what you are writing (a paper, a CV, or something else), and, for a paper, the journal you will submit to (AAS, AGU, A&A, MNRAS, Elsevier, Springer Nature, or not decided yet) and LaTeX or Word. It then makes the first folder: a paper in that journal's format, a CV, or a plain document, with your name filled in. The answers are kept in `studio/.profile.json`; change them from the paper menu (`바꾸기` next to your name).
- **New**: type a folder name in the paper menu, pick `논문` (your journal), `CV`, `기타 문서`, or `Word`, and press `만들기`.
- **Another journal**: ask your AI assistant (for example Claude Code) to copy the paper into another journal's format; it uses `journals.convert()` (see [Journal formats](#journal-formats)). The original stays as it is.
- **Rename**: change the name in the paper menu and press `바꾸기`. This renames the folder.
- **Existing manuscript**: make a folder here and put `main.tex` and its files in it, or a Word file renamed to `main.docx`.

Your papers are not part of this repository: `.gitignore` excludes every paper folder. Keep each paper in its own private repository.

## Journal formats

This repository holds no journal's files. When a journal is first used (for a new paper or a copy), the studio gets its official files and keeps them in `studio/journal_files/<journal>/`:

| Journal | Class | Where the studio gets it |
|---|---|---|
| AAS (ApJ, ApJL, ApJS, AJ, PSJ) | `aastex7xx` | [CTAN](https://ctan.org/pkg/aastex), downloaded |
| AGU (Space Weather, JGR Space Physics, GRL, ...) | `agujournal2025` | [AGU on GitHub](https://github.com/AGU-Publications/agujournal2025-latex-template), downloaded |
| A&A | `aa` | [A&A](https://www.aanda.org/for-authors/latex-issues/texnical-background-information): the site refuses automatic downloads, so download `macro-latex-aa.zip` in your browser and upload it in the box the page shows |
| MNRAS | `mnras` | [CTAN](https://ctan.org/pkg/mnras), downloaded |
| Elsevier (Advances in Space Research, JASTP, Icarus, ...) | `elsarticle` | [CTAN](https://ctan.org/pkg/elsarticle), downloaded and built with TeX |
| Springer Nature (Solar Physics, Space Science Reviews, ...) | `sn-jnl` | [Springer Nature](https://www.springernature.com/gp/authors/campaigns/latex-author-support), downloaded |

If a download fails, the page shows the official page and a box to upload the zip from there.

`journals.convert()` in `studio/journals.py` rewrites an AASTeX paper into a new folder for another journal, only when you ask for it:

- The title, authors, affiliations, e-mails, corresponding author, abstract and keywords are written with the commands of the new class. ORCIDs stay as comments (A&A takes them from its submission system, so they are left out there).
- AASTeX-only commands in the text are replaced: `deluxetable` becomes `table` with `tabular` (table notes go below it), `\plotone`, `\plottwo` and `\gridline` become `\includegraphics`, `\added`/`\deleted`/`\replaced` keep the new text. For AGU, whose class uses apacite, `\citep` becomes `\cite` and `\citet` becomes `\citeA`.
- Acknowledgments, facilities and software, the appendix, and the bibliography go where the journal puts them, with its bibliography style. Macros that AASTeX defines and the other class does not (`\sun`, `\nodata`, the ADS journal abbreviations such as `\apj` in `references.bib`) get a fallback definition.
- Every other file is copied as it is. What the journal asks for and the AASTeX version did not have (AGU Key Points, Plain Language Summary and Open Research; the A&A structured abstract; MNRAS Data Availability and keyword list; Elsevier highlights; Springer declarations) is marked `TODO`, and the page lists what to check after the conversion.
- The conversion is a starting point: read the journal's instructions for authors before submitting.

## Word papers

A Word paper is edited in the same page. The editor shows the text of `main.docx`, one line per paragraph; saving writes the changes back into the file, and Word or LibreOffice makes the PDF on the right.

- Formatting stays: changed words keep the formatting of the text around them, and a new paragraph takes the style of the one before it (after a heading, body text).
- Tables, pictures, equations, footnote marks and page breaks show as tokens such as `⟦표 1⟧`, `⟦그림⟧`, `⟦수식⟧`, `⟦각주 1⟧`. A token can be deleted or moved (cut and paste, or Enter to split a paragraph) but not changed; a line break inside a paragraph is `↵`.
- To change tables, pictures, equations or formatting, press `Word에서 열기` and work in Word. When you save there, the page shows the changes. While the file is open in Word, the studio cannot save it, so close Word when you are done.
- Double-clicking a word in the PDF selects it in the editor. Sharing, history, and the edit log work as for LaTeX papers.

## Editing together (sharing)

`공유` (top right) → `공유 시작` makes two links for the open paper. Whoever has the **edit** link enters a name and edits the same text at the same time; each person's caret is shown in a color, with the name on hover. Whoever has the **read-only** link watches the changes live but cannot change anything.

- **Same network**: opens from computers on the same lab or campus network. Windows Firewall may ask once to allow Python.
- **Anywhere**: made as well when `cloudflared` is installed (`winget install Cloudflare.cloudflared`); it goes through a Cloudflare quick tunnel, and its address changes when the studio is closed and started again or sharing is switched off and on (not when the studio restarts itself after a code change).
- A guest can read and edit that one paper only: no other papers, no new or renamed papers, no changes to scripts (`.py`) and no script runs, no history.
- Give the edit link only to people you trust: whoever can edit the manuscript can also make LaTeX pull other files of this computer into the PDF.
- The manuscript is stored only on the computer that shares it, and the link works only while that computer and the studio are on.
- `공유 끝내기` turns the link off.

## History

While a paper changes, its files are committed every minute to a git repository in `studio/.history/` (separate from the paper's own repository; needs Git). `기록` (top right) shows one timeline: each saved version, who changed what since the version before (while the paper was shared), and a button to restore it; the state just before a restore is kept too.

## One click to open (Windows)

Double-click `setup_shortcuts.vbs` once. It puts a `Manuscript Studio` shortcut on the desktop and, if you say yes, makes the studio start when Windows starts. The shortcut starts the studio when it is not running (without a console window) and opens the page; a studio that is running is left alone, so a share stays on. Run `setup_shortcuts.vbs` again to remove the shortcuts.

Without shortcuts: `start_studio_hidden.vbs` does the same, `stop_studio.cmd` stops the studio.

## Open it from Claude Code or Codex

**Claude Code**: a `📄 논문 Studio` button above the prompt and a `/studio` command start the studio when it is not running and open it, in the Claude desktop app's browser pane, or in your browser when Claude Code runs in a terminal. Install it at the prompt of a Claude Code session:

```
/plugin install manuscript-studio --marketplace coffee77iruk/manuscript-studio
```

Answer `y` to add the marketplace and pick a scope. On the settings screen, set `Studio folder` to the folder you cloned this repository into (it is needed to start a studio that is not running); `Paper to open` and `Open when a session starts` are optional. From a shell: `claude plugin install manuscript-studio --marketplace coffee77iruk/manuscript-studio`. In the desktop app, where `/plugin` does not run: click + next to the prompt box, then Plugins, Add marketplace with `coffee77iruk/manuscript-studio`, then Add plugin. Change the settings later with `/config`.

**Codex**: run once in this folder

```
python studio/install_codex_skill.py
```

It installs the `manuscript-studio` skill into Codex's skills folder (`~/.codex/skills`, or `$CODEX_HOME/skills`) with this folder's path. Restart Codex; then "open the manuscript studio" (or `$manuscript-studio`) starts the studio when needed and opens the page in your browser. Run it again after moving this folder.

Both use `studio/open_studio.py`, which also works by hand: `python studio/open_studio.py [--paper NAME]`.

## Using the page

- **Ctrl+S** (or the compile button) saves all edited files and compiles. With live compile on, this happens when you stop typing. Unsaved edits are kept in the browser and restored after a reload.
- Files changed on disk (by Claude or another editor) are compiled automatically and reloaded in the editor. If the editor has unsaved changes to the same file, you choose which version to keep.
- **SyncTeX**: Ctrl+Enter in the editor shows the position in the PDF; double-clicking the PDF jumps to the source line.
- **Figures**: drop image files on the file list to save them in `figures/`, then insert them from the tree or the insert menu. A CSV in `figures_src/` can be inserted as a `deluxetable`.
- `?view=editor` and `?view=pdf` show one area only, so the two can sit in separate windows.
- The interface text is in Korean.

## Files

| Path | Content |
|---|---|
| `start_studio.cmd`, `start_studio.sh` | start the studio; it restarts itself when `studio/studio.py` changes |
| `start_studio_hidden.vbs`, `stop_studio.cmd` | Windows: start without a console window and open the page, stop |
| `setup_shortcuts.vbs` | Windows: desktop shortcut, start with Windows |
| `studio/open_studio.py` | start the studio when it is not running and open the page (any system) |
| `integrations/claude-code/`, `.claude-plugin/marketplace.json` | the Claude Code plugin (button, `/studio`) |
| `integrations/codex/`, `studio/install_codex_skill.py` | the Codex skill, and its installer |
| `studio/studio.py` | the server |
| `studio/docx_text.py` | Word papers: the text of a `.docx`, and writing edited text back |
| `studio/journals.py` | journal formats: new papers in a journal's format, and AASTeX papers rewritten for another journal |
| `studio/journal_files/` | the journals' official files, downloaded or uploaded when a journal is first used (not committed) |
| `studio/viewer/` | the page; bundled pdf.js 4.10.38 (Apache-2.0), CodeMirror 5.65.18 (MIT), marked (MIT) |
| `studio/template/` | what every new paper folder starts with (no journal files) |
| `AGENTS.md`, `CLAUDE.md` | working rules read by AI assistants |
