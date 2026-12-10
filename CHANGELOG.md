# Changelog

Versions are tagged `vMAJOR.MINOR.PATCH`. To update an installed studio, run `git pull` in its folder: the server restarts itself and open pages reload.

## v0.3.0 (2026-12-10)

- **Word papers**: a folder with `main.docx` is a paper too, and the paper menu makes new ones (`LaTeX` or `Word`). The editor shows the text of the document, one line per paragraph, and saving writes the changes back into the .docx: formatting, pictures, equations, footnotes and tables are kept, and tables and other objects show as tokens (`⟦표 1⟧`) that can be deleted or moved. Microsoft Word (Windows) or LibreOffice makes the PDF; `Word에서 열기` opens the file in Word for what the text cannot change. Sharing, live editing and history work as for LaTeX papers. Double-clicking a word in the PDF selects it in the editor.
- **First start**: the page asks the author's name, the task (paper, CV, other) and, for a paper, the journal (AAS, AGU, A&A, MNRAS, Elsevier, Springer Nature, or not decided) and LaTeX or Word, then makes the first folder with the name filled in. The answers are kept in `studio/.profile.json` and can be changed from the paper menu. A CV starts from a CurVe-class template (one file per section); other documents from a plain LaTeX article.
- **Journal formats**: the repository no longer ships the AAS files. A journal's official files are downloaded when it is first used (A&A: the author downloads the zip and uploads it in the page) and kept in `studio/journal_files/`. `journals.convert()` rewrites an AASTeX paper into a new folder for another journal (front matter in the new class, `deluxetable` and the AASTeX figure commands in standard LaTeX, the journal's bibliography style, `TODO` for what the journal asks for in addition); it is run by the author's AI assistant on request, and the page has no button for it.
- **TeX is optional**: the studio starts without `pdflatex`; LaTeX papers then say that TeX is missing.
- **Sharing**: two links per paper, one to edit and one to read only. A reader sees every change live but cannot change, save, upload, or compile anything. The share panel shows both links, with a switch between the link that works anywhere and the one for the same network.
- **History**: one timeline. Each saved version lists who changed what since the version before, and can be restored. Snapshots are taken every minute while a paper changes (was five), once more after the last change, and no longer delay a compile.
- **Sharing, safer and steadier**: the outside link keeps its address when the studio restarts itself (the tunnel is left running and taken over again); guests can read but not change scripts (`.py`), since those are run on the computer of whoever shares; shared text that nobody saved is written to disk when the last person leaves.
- **Shared editing, undo**: Ctrl+Z and redo take back only your own edits; what others typed stays, also when it is in the middle of your text.
- **Shared editing, without a connection**: editing goes on while the connection is down (network drop, sleeping computer, the studio restarting). When it is back, what was typed is merged with what the others did meanwhile and saved.
- The record of who changed what no longer grows without limit.
- **Claude Code and Codex**: a Claude Code plugin (`/plugin install manuscript-studio --marketplace coffee77iruk/manuscript-studio`) adds a `📄 논문 Studio` button and `/studio`, which start the studio when needed and show it in the Claude desktop app's browser pane, or in the browser elsewhere. `python studio/install_codex_skill.py` installs a Codex skill that does the same. Both use the new `studio/open_studio.py`, which works on Windows, macOS and Linux.
- **Windows, one click**: `setup_shortcuts.vbs` makes a desktop shortcut and can start the studio with Windows. `start_studio_hidden.vbs` now starts the studio only when it is not running, then opens the page.
- **PDF**: dragging a selection is lighter (no translucent layer over the page); pieces of text that lie on top of each other no longer double the highlight.

## v0.2.2 (2026-12-09)

- PDF: the selectable text is laid out in the fonts of the PDF itself, so a double click marks exactly the word that is seen (before, the mark was shifted inside a line). The word stays marked in the PDF and in the editor for a few seconds.

## v0.2.1 (2026-12-09)

- PDF: the selection highlight no longer gets darker where symbols, superscripts, or accents overlap.

## v0.2.0 (2026-12-09)

- **Sharing**: the 공유 button makes a link for one paper. Guests enter a name and edit the same text live; each person's caret is shown with the name on hover. A second link through a Cloudflare quick tunnel works outside the local network when `cloudflared` is installed.
- **History**: automatic snapshots every five minutes in `studio/.history/`, restore from the 기록 button; while a paper is shared, a record of who changed what.
- **PDF**: double-clicking a word selects that word in the editor; copying from the PDF leaves out running heads, page numbers, and footnotes.
- **Papers**: rename a paper from the paper menu.
- Windows: `start_studio_hidden.vbs` starts without a console window, `stop_studio.cmd` stops; the paper menu shows the version and says when a newer one is out.

## v0.1.0 (2026-12-09)

- First public version: editor and live PDF for several paper folders, new paper from an AASTeX template, SyncTeX, figure and table helpers.
