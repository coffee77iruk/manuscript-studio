# Journal files

The studio ships no journal's LaTeX files. When a journal is first used (a new paper on the first-start
screen or in the paper menu, or a copy made with `journals.convert()`), its official class and bibliography style are put here,
one folder per journal, and every paper made for that journal gets a copy:

- downloaded by the studio: AAS (CTAN), AGU (AGU's GitHub), MNRAS (CTAN), Elsevier (CTAN, the class
  is built with TeX), Springer Nature (springernature.com);
- uploaded by the author: A&A, whose site refuses automatic downloads. Download
  `macro-latex-aa.zip` from https://www.aanda.org/for-authors/latex-issues/texnical-background-information
  and upload it in the box the page shows.

Each folder has a `source.txt` saying where its files came from. Delete a folder to fetch that
journal's files again. The files here are not committed (see `.gitignore`).
