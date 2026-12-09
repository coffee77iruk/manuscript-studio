# Manuscript: working rules

This folder holds one manuscript (AASTeX v7.0.2). It is edited from the browser studio (`start_studio.cmd` or `start_studio.sh` in the folder above, http://127.0.0.1:8642/, paper menu in the top bar) by the author and by Claude at the same time. The studio recompiles this paper whenever a source file changes on disk.

## Files
- `main.tex`: the manuscript. It always compiles in the `manuscript` layout, which is the one submitted. `main_twocolumn.tex` is only a two-column preview wrapper; do not edit it.
- `references.bib`: BibTeX entries, preferably exported from NASA ADS. Keep cite keys stable once they are used.
- `aastex702.cls`, `aasjournalv7.1.bst`, `orcid-ID.png`: official AAS files. Never modify them.
- `build/`: compiler output, ignored by git.

## Figures (paper figures are kept separately)
- `figures/` holds **only the final figures that appear in the manuscript**: no drafts, no alternatives, no experiment dumps. Name them `figNN_short-name.pdf` (or `.png`), numbered in order of appearance.
- Use vector PDF for plots and PNG (≥300 dpi at final size) for images.
- Generate each figure with a script in `figures_src/`, named `figNN_short-name.py`. The script reads results from the research folder of this work and writes only to `figures/`. To change a figure, edit its script and rerun it; do not hand-edit the image.
- `main.tex` refers to figures by file name only (`\includegraphics{fig01_x.pdf}`; `\graphicspath` already points to `figures/`).

## Tables
- Write tables in `main.tex` with AASTeX `deluxetable` / `deluxetable*`.
- Take numbers only from verified result files. Keep a CSV of the values in `figures_src/` (e.g. `tab01_metrics.csv`) so the table can be regenerated and checked.

## Compiling
- The studio recompiles automatically when a source file changes on disk. Just save; you do not need to run latexmk yourself. To check manually, run `latexmk main.tex` in this folder (output in `build/`).
- After editing, check that the build has no LaTeX errors and no undefined references or citations.

## Writing
- Open the abstract with the research question; state data and methods, the comparison with observations or baselines, and the key quantitative results.
- Use "we" for the authors' actions. Define each abbreviation at first use. Give units and the evaluation conditions with every number.
- Keep observations, model outputs, and interpretation distinct. Do not use "significant", "robust", or "state-of-the-art" without a supporting comparison.
- Do not invent numbers, citations, or results. Mark anything that still needs checking with `TODO`.

## Submission
- `submit/` stays empty until the paper is actually submitted. At submission, create `submit/YYMMDD_AAS#####/`. Revisions submitted after reviewer comments use the suffix `R1`, `R2`, and so on.
