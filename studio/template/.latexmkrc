# Manual build: `latexmk` -> build/main.pdf (manuscript layout)
#               `latexmk main_twocolumn.tex` -> build/main_twocolumn.pdf
$pdf_mode = 1;
$pdflatex = 'pdflatex -interaction=nonstopmode -file-line-error -synctex=1 %O %S';
$out_dir = 'build';
@default_files = ('main.tex');
