# Changelog

Versions are tagged `vMAJOR.MINOR.PATCH`. To update an installed studio, run `git pull` in its folder: the server restarts itself and open pages reload.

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
