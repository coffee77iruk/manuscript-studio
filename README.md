# manuscript-studio

A local, Overleaf-like page for writing LaTeX papers: file tree and editor on the left, the compiled PDF on the right, for every paper folder in one workspace. It runs on your own computer (127.0.0.1 only) and is meant to be used together with an AI assistant such as Claude: you ask for changes in the chat, the assistant edits the files, and the page recompiles and shows the result.

한국어 안내: [README.ko.md](README.ko.md)

## Quick start with Claude

Give Claude access to an empty folder and paste this:

> Clone https://github.com/coffee77iruk/manuscript-studio into this folder, read AGENTS.md, and set it up on this computer: check Python, aiohttp, and the TeX tools, and tell me what is missing. Then tell me how to start the studio, and make a first paper folder called `My_Paper` from the template.

## Updating

Run `git pull` in the studio folder. The running server restarts itself and open pages reload; your paper folders are not touched. The paper menu (top left) shows the installed version and says when a newer one is out. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Manual setup

Requirements: Python 3.10 or later, and a TeX distribution with `pdflatex`, `bibtex`, and `synctex` (MiKTeX, MacTeX, or TeX Live).

```
git clone https://github.com/coffee77iruk/manuscript-studio.git
cd manuscript-studio
pip install -r studio/requirements.txt
start_studio.cmd          # Windows (or double-click it)
sh start_studio.sh        # macOS, Linux
```

Then open http://127.0.0.1:8642/. Closing the window stops the server. Use `--port 9000` to change the port and `--workspace <folder>` to show the papers of another folder.

## Papers

One folder per paper, next to `studio/`. A folder is a paper when it holds `main.tex`.

- **Switch**: click the paper name at the top left. `http://127.0.0.1:8642/?paper=<folder>` opens a paper directly, and different browser tabs can show different papers.
- **New**: type a folder name in the paper menu and press `만들기`. The folder is made from `studio/template/` (AASTeX v7.0.2).
- **Rename**: change the name in the paper menu and press `바꾸기`. This renames the folder.
- **Existing manuscript**: make a folder here and put `main.tex` and its files in it.

Your papers are not part of this repository: `.gitignore` excludes every paper folder. Keep each paper in its own private repository.

## Editing together (sharing)

`공유` (top right) → `공유 시작` makes a link for the open paper. Whoever has the link enters a name and edits the same text at the same time; each person's caret is shown in a color, with the name on hover.

- **Same-network link**: opens from computers on the same lab or campus network. Windows Firewall may ask once to allow Python.
- **Link that works anywhere**: made as well when `cloudflared` is installed (`winget install Cloudflare.cloudflared`); it goes through a Cloudflare quick tunnel, and its address changes each time the studio starts.
- A guest can read and edit that one paper only: no other papers, no new or renamed papers, no script runs, no history.
- The manuscript is stored only on the computer that shares it, and the link works only while that computer and the studio are on.
- `공유 끝내기` turns the link off.

## History

While a paper changes, its files are committed every five minutes to a git repository in `studio/.history/` (separate from the paper's own repository; needs Git). `기록` (top right) lists the snapshots and restores one; the state just before a restore is kept too.

## Without a console window (Windows)

Double-click `start_studio_hidden.vbs` to start, `stop_studio.cmd` to stop.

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
| `start_studio_hidden.vbs`, `stop_studio.cmd` | Windows: start without a console window, stop |
| `studio/studio.py` | the server |
| `studio/viewer/` | the page; bundled pdf.js 4.10.38 (Apache-2.0), CodeMirror 5.65.18 (MIT), marked (MIT) |
| `studio/template/` | the new-paper template, including the AAS class and bibliography style files |
| `AGENTS.md`, `CLAUDE.md` | working rules read by AI assistants |
