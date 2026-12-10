"""Journal formats: a LaTeX paper in the format of a journal, from the journal's official files.

The studio ships no journal files. When an author makes a LaTeX paper, they first pick the journal;
the journal's official class and bibliography style are then downloaded once (`fetch`) into
studio/journal_files/<journal>/ (not committed), or, where the publisher's site refuses automatic
downloads, the author downloads the official zip in a browser and uploads it (`install_zip`).

`new_paper(dest, journal)` writes main.tex in the journal's format (with TODO placeholders), and
`convert(src, dest, journal)` rewrites an AASTeX paper in the format of another journal:

  * the front matter (title, authors, affiliations, e-mails, corresponding author, abstract,
    keywords) is written with the commands of the target class;
  * AASTeX-only commands in the body are replaced: deluxetable becomes table + tabular,
    \\plotone / \\plottwo / \\gridline become \\includegraphics, \\added / \\deleted / \\replaced
    keep the new text, \\tablenotemark becomes a superscript (and, for AGU, whose class uses
    apacite, natbib's \\citep / \\citet become \\cite / \\citeA);
  * acknowledgments, facilities and software, the appendix and the bibliography go where the
    target journal puts them, with its bibliography style;
  * macros that AASTeX defines and the target class does not (\\sun, \\nodata, and the journal
    abbreviations of ADS BibTeX entries such as \\apj or \\solphys) are given fallbacks.

Every other file of the paper (figures, figures_src, references.bib, ...) is copied unchanged.
What could not be converted, and what the author still has to write for that journal, is
returned as a list of notes and marked with TODO in the new main.tex.
"""
from __future__ import annotations

import datetime
import fnmatch
import io
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOURNAL_FILES = HERE / "journal_files"   # the journals' official files, downloaded when first needed
TEMPLATE = HERE / "template"             # what every paper folder starts with (no journal files)

AAS_FILES = {"aastex702.cls", "aastex701.cls", "aastex7.cls", "aastex631.cls", "aasjournalv7.1.bst",
             "aasjournalv7.bst", "aasjournal.bst", "orcid-ID.png", "main_twocolumn.tex"}
SKIP_DIRS = {".git", "build", "__pycache__"}
MAX_ZIP = 60 * 1024 * 1024

# download: the official zip the studio fetches by itself; page: where the author gets it by hand
# keep: the files taken from the zip (by name); build: a .ins file run with TeX to make the class
JOURNALS: dict[str, dict] = {
    "aas": {
        "name": "AAS (ApJ, ApJL, ApJS, AJ, PSJ)",
        "short": "AAS",
        "cls": "aastex7*",
        "bst": "aasjournalv7*",
        "download": "https://mirrors.ctan.org/macros/latex/contrib/aastex.zip",
        "page": "https://journals.aas.org/aastex-package-for-manuscript-preparation/",
        "keep": ["aastex7*.cls", "aasjournalv7*.bst", "orcid-ID.png"],
        "source": "AASTeX (CTAN)",
    },
    "agu": {
        "name": "AGU (Space Weather, JGR Space Physics, GRL 등)",
        "short": "AGU",
        "cls": "agujournal2025",
        "download": "https://codeload.github.com/AGU-Publications/agujournal2025-latex-template/zip/refs/heads/main",
        "page": "https://github.com/AGU-Publications/agujournal2025-latex-template",
        "keep": ["agujournal2025.cls", "tweaklist-git-moderncv-fixed.sty"],
        "source": "AGU agujournal2025 (AGU GitHub)",
        "journal": "Space Weather",
    },
    "aa": {
        "name": "A&A (Astronomy & Astrophysics)",
        "short": "A&A",
        "cls": "aa",
        "bst": "aa",
        "page": "https://www.aanda.org/for-authors/latex-issues/texnical-background-information",
        "keep": ["aa.cls", "aa.bst", "linenoaa.sty"],
        "source": "A&A LaTeX macro package (EDP Sciences)",
        "manual": "A&A 사이트는 자동 다운로드를 막아 두었어요. 안내 페이지의 'Download the LATEST version of the "
                  "A&A LaTeX macro package HERE'에서 macro-latex-aa.zip 을 받아 올려 주세요.",
    },
    "mnras": {
        "name": "MNRAS",
        "short": "MNRAS",
        "cls": "mnras",
        "bst": "mnras",
        "download": "https://mirrors.ctan.org/macros/latex/contrib/mnras.zip",
        "page": "https://ctan.org/pkg/mnras",
        "keep": ["mnras.cls", "mnras.bst"],
        "source": "mnras (CTAN)",
    },
    "elsevier": {
        "name": "Elsevier (Advances in Space Research, JASTP, Icarus 등)",
        "short": "Elsevier",
        "cls": "elsarticle",
        "bst": "elsarticle-harv",
        "download": "https://mirrors.ctan.org/macros/latex/contrib/elsarticle.zip",
        "page": "https://ctan.org/pkg/elsarticle",
        "keep": ["elsarticle.cls", "elsarticle-harv.bst", "elsarticle-num.bst", "elsarticle-num-names.bst"],
        "build": "elsarticle.ins",
        "source": "elsarticle (CTAN)",
        "journal": "Advances in Space Research",
    },
    "springer": {
        "name": "Springer Nature (Solar Physics, Space Science Reviews 등)",
        "short": "Springer",
        "cls": "sn-jnl",
        "bst": "sn-mathphys-ay",
        "download": "https://cms-resources.apps.public.k8s.springernature.io/springer-cms/rest/v1/content/18782940/data/v12",
        "page": "https://www.springernature.com/gp/authors/campaigns/latex-author-support",
        "keep": ["sn-jnl.cls", "sn-*.bst"],
        "source": "Springer Nature LaTeX template",
    },
}

# ---------------------------------------------------------------------------
# Reading LaTeX
# ---------------------------------------------------------------------------

def strip_comments(text: str) -> str:
    """Drop % comments (not \\%), keeping line breaks."""
    return re.sub(r"(?<!\\)%[^\n]*", "", text)


def group(text: str, i: int, open_: str = "{", close: str = "}") -> tuple[str, int] | None:
    """The balanced group starting at text[i] (after spaces): (inner text, index after it)."""
    while i < len(text) and text[i] in " \t\n":
        i += 1
    if i >= len(text) or text[i] != open_:
        return None
    depth, j = 0, i
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    return None


def command(text: str, name: str, start: int = 0):
    """Find \\name[opt]{arg}...: yields (start, end, opt, [args]) for each use, args as many as there are."""
    pat = re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z@])\*?")
    pos = start
    while True:
        m = pat.search(text, pos)
        if not m:
            return
        i = m.end()
        opt = None
        g = group(text, i, "[", "]")
        if g:
            opt, i = g
        args = []
        while True:
            g = group(text, i)
            if not g:
                break
            args.append(g[0])
            i = g[1]
        yield m.start(), i, opt, args
        pos = i


def replace_command(text: str, name: str, nargs: int, fn) -> str:
    """Replace each \\name[opt]{a1}..{an} by fn(opt, [a1..an]). Uses with fewer arguments are left."""
    pat = re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z@])(\*?)")
    out, pos = [], 0
    while True:
        m = pat.search(text, pos)
        if not m:
            out.append(text[pos:])
            return "".join(out)
        i = m.end()
        opt = None
        g = group(text, i, "[", "]")
        if g:
            opt, i = g
        args = []
        for _ in range(nargs):
            g = group(text, i)
            if not g:
                break
            args.append(g[0])
            i = g[1]
        out.append(text[pos:m.start()])
        if len(args) < nargs:
            out.append(m.group(0))
            pos = m.end()
            continue
        out.append(fn(opt, args))
        pos = i


def environment(text: str, name: str):
    """(start, end, inner) of the first \\begin{name}...\\end{name}, or None."""
    m = re.search(r"\\begin\{" + re.escape(name) + r"\}", text)
    if not m:
        return None
    e = text.find("\\end{" + name + "}", m.end())
    if e < 0:
        return None
    return m.start(), e + len("\\end{" + name + "}"), text[m.end():e]


def one_line(s: str) -> str:
    return " ".join(s.split())

# ---------------------------------------------------------------------------
# Parsing an AASTeX manuscript
# ---------------------------------------------------------------------------

class Paper:
    def __init__(self):
        self.preamble = ""           # the author's own preamble lines
        self.title = ""
        self.shorttitle = ""
        self.shortauthors = ""
        self.authors: list[dict] = []    # {name, orcid, affs: [str], emails: [str], corresponding}
        self.abstract = ""
        self.keywords: list[str] = []
        self.body = ""               # from after the front matter to the end, minus what is below
        self.appendix = ""
        self.acknowledgments = ""
        self.contribution = ""
        self.facilities = ""
        self.software = ""
        self.bibs: list[str] = []
        self.notes: list[str] = []
        self.used = ""               # text searched for AASTeX macros (manuscript and .bib files)
        self.new = False             # a new paper (placeholders), not a converted one
        self.cls = ""                # the class file name the paper uses
        self.bst = ""


DROP_PREAMBLE = re.compile(
    r"^\s*\\(documentclass|providecommand\s*\{?\\aasoptions|def\s*\\aasoptions|shorttitle|shortauthors|"
    r"submitjournal|received|revised|accepted|published|turnoffedit|turnoffediting|turnoffeditone|"
    r"turnofftwoauthor|AuthorCollaborationLimit|software|facilities)\b")


def parse_aas(source: str) -> Paper:
    p = Paper()
    m = re.search(r"\\documentclass\s*(\[[^\]]*\])?\s*\{([^}]*)\}", strip_comments(source))
    if not m or not m.group(2).strip().startswith("aastex"):
        raise ValueError("AASTeX 원고(\\documentclass{aastex…})만 다른 저널 양식으로 바꿀 수 있어요")
    b = source.find("\\begin{document}")
    e = source.rfind("\\end{document}")
    if b < 0 or e < 0:
        raise ValueError("main.tex에 \\begin{document} … \\end{document} 가 없어요")
    head, doc = source[:b], source[b + len("\\begin{document}"):e]

    # preamble: the author's lines after \documentclass, without the AASTeX-only ones
    lines, seen_class, skip_depth = [], False, 0
    for line in head.splitlines():
        if not seen_class:
            if re.match(r"\s*\\documentclass", line):
                seen_class = True
            continue
        if skip_depth:
            skip_depth += line.count("{") - line.count("}")
            continue
        if DROP_PREAMBLE.match(line):
            skip_depth = max(0, line.count("{") - line.count("}"))
            while lines and re.match(r"\s*%", lines[-1]):   # the comment that introduced it
                lines.pop()
            continue
        lines.append(line)
    p.preamble = "\n".join(lines).strip("\n")

    clean_head = strip_comments(head)
    clean = strip_comments(doc)
    for name in ("shorttitle", "shortauthors"):
        for _, _, _, args in command(clean_head + clean, name):
            if args:
                setattr(p, name, one_line(args[0]))

    # front matter ends at \end{abstract}, or after \keywords when it comes later
    end_front = 0
    env = environment(clean, "abstract")
    if env:
        p.abstract = env[2].strip()
        end_front = env[1]
    for s, en, _, args in command(clean, "keywords"):
        if args:
            kw = args[0]
            parts = re.split(r"\s*-{2,3}\s*|\s*;\s*", kw) if re.search(r"-{2,3}|;", kw) else kw.split(",")
            p.keywords = [one_line(re.sub(r"\(\s*\d+\s*\)", "", k)).strip(" .") for k in parts]
            p.keywords = [k for k in p.keywords if k]
            end_front = max(end_front, en)
        break
    front = clean[:end_front] if end_front else ""
    if not end_front:
        p.notes.append("초록(abstract)을 찾지 못했어요. 앞부분(제목·저자)을 직접 확인해 주세요.")
    for _, _, _, args in command(front, "title"):
        if args:
            p.title = args[0].strip()
        break

    # authors, in the order of the AASTeX commands
    tokens = []
    for name in ("author", "affiliation", "altaffiliation", "email", "correspondingauthor", "collaboration"):
        for s, en, opt, args in command(front, name):
            if args:
                tokens.append((s, name, opt, args[0]))
    tokens.sort()
    corresponding, cur = [], None
    for _, name, opt, arg in tokens:
        if name == "author":
            cur = {"name": one_line(arg), "orcid": (opt or "").strip(), "affs": [], "emails": [], "corresponding": False}
            p.authors.append(cur)
        elif name in ("affiliation", "altaffiliation") and cur is not None:
            cur["affs"].append(one_line(arg))
        elif name == "email":
            if opt and "show" in opt and corresponding:
                corresponding[-1][1].append(one_line(arg))
            elif cur is not None and one_line(arg) not in cur["emails"]:
                cur["emails"].append(one_line(arg))
        elif name == "correspondingauthor":
            corresponding.append((one_line(arg), []))
        elif name == "collaboration":
            p.notes.append("\\collaboration 은 옮기지 않았어요. 협업단 표기는 직접 넣어 주세요.")
    for cname, emails in corresponding:
        hit = next((a for a in p.authors if a["name"] == cname), None)
        if hit is None:
            hit = next((a for a in p.authors if cname.split()[-1:] == a["name"].split()[-1:]), None)
        if hit is not None:
            hit["corresponding"] = True
            for em in emails:
                if em not in hit["emails"]:
                    hit["emails"].insert(0, em)
    if p.authors and not any(a["corresponding"] for a in p.authors):
        p.authors[0]["corresponding"] = True

    # the rest of the document (original text, with comments, so the author's notes stay)
    rest = doc
    env0 = environment(doc, "abstract")
    if env0:
        rest = doc[env0[1]:]
        m2 = re.match(r"(?:\s|%[^\n]*\n)*\\keywords\s*\{", rest)
        if m2:
            g = group(rest, m2.end() - 1)
            if g:
                rest = rest[g[1]:]

    def take_env(text: str, name: str) -> tuple[str, str]:
        env_ = environment(text, name)
        if not env_:
            return text, ""
        return text[:env_[0]] + text[env_[1]:], env_[2].strip()

    rest, p.acknowledgments = take_env(rest, "acknowledgments")
    if not p.acknowledgments:
        rest, p.acknowledgments = take_env(rest, "acknowledgements")
    rest, p.contribution = take_env(rest, "contribution")
    for name in ("facilities", "facility", "software"):
        for s, en, _, args in list(command(rest, name)):
            if name == "software":
                p.software = one_line(args[0]) if args else ""
            elif args:
                p.facilities = one_line(args[0])
            rest = rest[:s] + rest[en:]
            break
    for s, en, _, args in list(command(rest, "bibliography")):
        if args:
            p.bibs = [b.strip() for b in args[0].split(",") if b.strip()]
        rest = rest[:s] + rest[en:]
        break
    rest = re.sub(r"\\bibliographystyle\s*\{[^}]*\}", "", rest)
    m = re.search(r"\\appendix\b", rest)
    if m:
        p.appendix = rest[m.end():].strip("\n")
        rest = rest[:m.start()]
    p.body = rest.strip("\n")
    if re.search(r"\\(input|include)\s*\{", p.body + p.appendix):
        p.notes.append("\\input / \\include 로 불러오는 파일은 그대로 복사만 했어요. 그 안의 AASTeX 명령은 직접 확인해 주세요.")
    return p

# ---------------------------------------------------------------------------
# AASTeX body commands -> standard LaTeX
# ---------------------------------------------------------------------------

def count_columns(spec: str) -> int:
    spec = re.sub(r"[@!<>]\{[^{}]*\}", "", spec)
    spec = re.sub(r"\{[^{}]*\}", "", spec)
    return max(1, len(re.findall(r"[lcrpmbXSD]", spec)))


def deluxetable(text: str, notes: list[str]) -> str:
    pat = re.compile(r"(\\startlongtable\s*)?\\begin\{deluxetable(\*?)\}")
    out, pos = [], 0
    while True:
        m = pat.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        star = m.group(2)
        end_tag = "\\end{deluxetable" + star + "}"
        e = text.find(end_tag, m.end())
        if e < 0:
            out.append(text[pos:])
            break
        i = m.end()
        g = group(text, i, "[", "]")
        if g:
            i = g[1]
        g = group(text, i)
        spec = g[0] if g else "l"
        i = g[1] if g else i
        inner = text[i:e]
        if m.group(1):
            notes.append("긴 표(\\startlongtable)는 한 쪽에 들어가는 table 로 바꿨어요. 쪽을 넘기면 longtable 로 바꿔 주세요.")
        cap, head, rows, after = "", "", "", []
        size = ""
        ds = inner.find("\\startdata")
        de = inner.find("\\enddata")
        pre = inner[:ds] if ds >= 0 else inner
        rows = inner[ds + len("\\startdata"):de] if ds >= 0 and de > ds else ""
        post = inner[de + len("\\enddata"):] if de >= 0 else ""
        for name in ("tablecaption",):
            for _, _, _, args in command(pre, name):
                if args:
                    cap = args[0].strip()
                break
        for _, _, _, args in command(pre, "tablehead"):
            if args:
                head = replace_command(args[0], "colhead", 1, lambda o, a: a[0])
                head = head.strip()
            break
        for _, _, _, args in command(pre, "tabletypesize"):
            if args:
                size = args[0].strip()
            break
        before_tbl = text[pos:m.start()]
        # \tabletypesize just before the table applies to it
        mm = re.search(r"\\tabletypesize\s*\{([^}]*)\}\s*$", before_tbl)
        if mm:
            size = size or mm.group(1).strip()
            before_tbl = before_tbl[:mm.start()]
        mm = re.search(r"\\tablenum\s*\{[^}]*\}", pre)
        if mm:
            notes.append("\\tablenum (표 번호 지정)은 지웠어요.")
        ncol = count_columns(spec)
        rows = re.sub(r"\\cutinhead\s*\{([^}]*)\}",
                      lambda x: "\\hline\n\\multicolumn{%d}{c}{%s} \\\\\n\\hline" % (ncol, x.group(1)), rows)
        rows = rows.strip()
        if rows and not re.search(r"(\\\\|\\hline)\s*$", rows):
            rows += " \\\\"
        for _, _, _, args in command(post, "tablecomments"):
            if args:
                after.append("\\textit{Note.} " + args[0].strip())
        for _, _, _, args in command(post, "tablenotetext"):
            if len(args) >= 2:
                after.append("$^{%s}$ %s" % (args[0].strip(), args[1].strip()))
        for _, _, _, args in command(post, "tablerefs"):
            if args:
                after.append("\\textit{References.} " + args[0].strip())
        env = "table" + star
        block = ["\\begin{%s}" % env, "\\centering"]
        if size:
            block.append(size)
        if cap:
            block.append("\\caption{%s}" % cap)
        block.append("\\begin{tabular}{%s}" % spec)
        block.append("\\hline")
        if head:
            block.append(head + (" \\\\" if not head.rstrip().endswith("\\\\") else ""))
            block.append("\\hline")
        if rows:
            block.append(rows)
        block.append("\\hline")
        block.append("\\end{tabular}")
        if after:
            block.append("\\par\\smallskip")
            block.append("\\parbox{\\linewidth}{\\footnotesize " + " \\\\\n".join(after) + "}")
        block.append("\\end{%s}" % env)
        out.append(before_tbl)
        out.append("\n".join(block))
        pos = e + len(end_tag)
    return "".join(out)


def fig_commands(text: str) -> str:
    text = replace_command(text, "plotone", 1,
                           lambda o, a: "\\includegraphics[width=\\linewidth]{%s}" % a[0].strip())
    text = replace_command(text, "plottwo", 2,
                           lambda o, a: "\\includegraphics[width=0.49\\linewidth]{%s}\\hfill"
                                        "\\includegraphics[width=0.49\\linewidth]{%s}" % (a[0].strip(), a[1].strip()))

    def fig(o, a):
        label = ("\\\\{\\small %s}" % a[2].strip()) if a[2].strip() else ""
        return ("\\begin{minipage}[t]{%s}\\centering\\includegraphics[width=\\linewidth]{%s}%s\\end{minipage}\\hfill"
                % (a[1].strip(), a[0].strip(), label))
    text = replace_command(text, "fig", 3, fig)
    text = replace_command(text, "gridline", 1, lambda o, a: "{\\centering %s\\par}\\smallskip" % a[0].strip())
    return text


def body_to_latex(text: str, notes: list[str]) -> str:
    text = deluxetable(text, notes)
    text = fig_commands(text)
    text = replace_command(text, "added", 1, lambda o, a: a[0])
    text = replace_command(text, "deleted", 1, lambda o, a: "")
    text = replace_command(text, "replaced", 2, lambda o, a: a[1])
    text = replace_command(text, "explain", 1, lambda o, a: "")
    text = replace_command(text, "tablenotemark", 1, lambda o, a: "$^{%s}$" % a[0].strip())
    text = replace_command(text, "figurenum", 1, lambda o, a: "")
    text = re.sub(r"\\(nolinenumbers|linenumbers|onecolumngrid|twocolumngrid|movetabledown\s*=\s*[^\s]+)\b", "", text)
    left = sorted(set(re.findall(r"\\(splittable|splitdeluxetable|rotate|turnpage|interactive|anchor|dataset|"
                                 r"objectname|object|ion|nodata|sun|earth|astrobj)\b", text)))
    soft = [c for c in left if c not in ("ion", "nodata", "sun", "earth")]
    if soft:
        notes.append("AASTeX 전용 명령 %s 이(가) 남아 있어요. 직접 바꿔 주세요." % ", ".join("\\" + c for c in soft))
    return text

# Fallbacks for macros AASTeX defines (only when the target class does not define them)
FALLBACKS = r"""
% AASTeX macros used by the manuscript and the ADS journal abbreviations of references.bib
\providecommand{\sun}{\odot}
\providecommand{\earth}{\oplus}
\providecommand{\nodata}{\ldots}
\providecommand{\arcdeg}{\ensuremath{^\circ}}
\providecommand{\degr}{\ensuremath{^\circ}}
\providecommand{\micron}{\ensuremath{\mu\mathrm{m}}}
\providecommand{\ion}[2]{#1~\textsc{\lowercase{#2}}}
\providecommand{\aj}{AJ}
\providecommand{\araa}{ARA\&A}
\providecommand{\apj}{ApJ}
\providecommand{\apjl}{ApJL}
\providecommand{\apjs}{ApJS}
\providecommand{\ao}{ApOpt}
\providecommand{\apss}{Ap\&SS}
\providecommand{\aap}{A\&A}
\providecommand{\aapr}{A\&A~Rv}
\providecommand{\aaps}{A\&AS}
\providecommand{\azh}{AZh}
\providecommand{\baas}{BAAS}
\providecommand{\icarus}{Icarus}
\providecommand{\jcap}{JCAP}
\providecommand{\jrasc}{JRASC}
\providecommand{\memras}{MmRAS}
\providecommand{\mnras}{MNRAS}
\providecommand{\na}{NewA}
\providecommand{\nar}{NewAR}
\providecommand{\pra}{PhRvA}
\providecommand{\prb}{PhRvB}
\providecommand{\prc}{PhRvC}
\providecommand{\prd}{PhRvD}
\providecommand{\pre}{PhRvE}
\providecommand{\prl}{PhRvL}
\providecommand{\pasa}{PASA}
\providecommand{\pasp}{PASP}
\providecommand{\pasj}{PASJ}
\providecommand{\qjras}{QJRAS}
\providecommand{\rmxaa}{RMxAA}
\providecommand{\skytel}{S\&T}
\providecommand{\solphys}{SoPh}
\providecommand{\sovast}{Soviet~Ast.}
\providecommand{\ssr}{SSRv}
\providecommand{\zap}{ZA}
\providecommand{\nat}{Nature}
\providecommand{\iaucirc}{IAU~Circ.}
\providecommand{\aplett}{Astrophys.~Lett.}
\providecommand{\apspr}{Astrophys.~Space~Phys.~Res.}
\providecommand{\bain}{BAN}
\providecommand{\fcp}{Fund.~Cosmic~Phys.}
\providecommand{\gca}{GeoCoA}
\providecommand{\grl}{Geophys.~Res.~Lett.}
\providecommand{\jcp}{JChPh}
\providecommand{\jgr}{J.~Geophys.~Res.}
\providecommand{\jqsrt}{JQSRT}
\providecommand{\memsai}{Mem.~Soc.~Astron.~Italiana}
\providecommand{\nphysa}{NuPhA}
\providecommand{\physrep}{PhR}
\providecommand{\physscr}{PhyS}
\providecommand{\planss}{Planet.~Space~Sci.}
\providecommand{\procspie}{Proc.~SPIE}
\providecommand{\actaa}{AcA}
\providecommand{\caa}{ChA\&A}
\providecommand{\cjaa}{ChJA\&A}
\providecommand{\jcp}{JChPh}
\providecommand{\maps}{M\&PS}
\providecommand{\aas}{AAS Meeting Abstracts}
\providecommand{\dps}{AAS/DPS Meeting Abstracts}
""".strip("\n")

# ---------------------------------------------------------------------------
# Writing the target journal's main.tex
# ---------------------------------------------------------------------------

def affil_numbers(authors: list[dict]) -> tuple[list[str], list[list[int]]]:
    affs: list[str] = []
    nums = []
    for a in authors:
        mine = []
        for aff in a["affs"]:
            if aff not in affs:
                affs.append(aff)
            mine.append(affs.index(aff) + 1)
        nums.append(mine)
    return affs, nums


def split_name(name: str) -> tuple[str, str]:
    parts = name.replace("~", " ").split()
    if len(parts) <= 1:
        return "", name
    return " ".join(parts[:-1]), parts[-1]


def short_authors(p: Paper) -> str:
    if not p.authors:
        return "TODO et al."
    given, sur = split_name(p.authors[0]["name"])
    initials = " ".join(w[0] + "." for w in re.split(r"[\s]+", given) if w[:1].isalpha())
    first = (initials + " " + sur).strip()
    if len(p.authors) == 1:
        return first
    if len(p.authors) == 2:
        return first + " and " + split_name(p.authors[1]["name"])[1]
    return first + " et al."


def tex_email(e: str) -> str:
    """An e-mail address as text: underscores escaped (AASTeX's \\email takes them as they are)."""
    return re.sub(r"(?<!\\)_", lambda m: "\\_", e)


def orcid_comment(a: dict) -> str:
    return ("  %% ORCID " + a["orcid"]) if a["orcid"] else ""


def fallbacks(used: str) -> str:
    """The lines of FALLBACKS whose macro appears in `used` (the manuscript and its .bib files)."""
    lines = FALLBACKS.splitlines()
    keep = [ln for ln in lines[1:] if re.search(re.escape(re.match(r"\\providecommand\{(\\[A-Za-z]+)\}", ln).group(1))
                                                 + r"(?![A-Za-z])", used)]
    seen, out = set(), []
    for ln in keep:
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return "\n".join([lines[0]] + out) if out else ""


def header(p: Paper, journal: dict, classline: str, packages: list[str], extra: str = "") -> list[str]:
    out = [
        "%% Manuscript in the %s format (LaTeX class %s)" % (journal["short"], p.cls),
        ("%% Made by the manuscript studio on " if p.new else
         "%% Converted by the manuscript studio from the AASTeX version on ") + datetime.date.today().isoformat() + ".",
        "%% Check the journal's instructions for authors before submitting; TODO marks what is left.",
        classline,
        "",
    ]
    out += packages
    if p.preamble.strip():
        out += ["", "%% From the AASTeX manuscript", p.preamble.strip()]
    if p.new:
        out += ["", "\\graphicspath{{./}{figures/}}"]
    fb = fallbacks(p.used)
    if fb:
        out += ["", fb]
    if extra:
        out += ["", extra]
    return out


def bib_names(p: Paper) -> str:
    return ",".join(p.bibs) if p.bibs else "references"


def facilities_software(p: Paper) -> list[str]:
    out = []
    if p.facilities:
        out.append("\\noindent\\textit{Facilities:} " + p.facilities + "\n")
    if p.software:
        out.append("\\noindent\\textit{Software:} " + p.software + "\n")
    return out


def render_mnras(p: Paper, j: dict) -> str:
    affs, nums = affil_numbers(p.authors)
    names = []
    for a, n in zip(p.authors, nums):
        mark = "$^{%s}$" % ",".join(map(str, n)) if n else ""
        thanks = ""
        if a["corresponding"] and a["emails"]:
            thanks = "\\thanks{E-mail: %s}" % tex_email(a["emails"][0])
        names.append(a["name"] + mark + thanks)
    if len(names) > 1:
        author_line = ",\n".join(names[:-1]) + "\nand " + names[-1]
    else:
        author_line = names[0] if names else "TODO Author"
    aff_lines = "\n".join("$^{%d}$%s\\\\" % (i + 1, aff) for i, aff in enumerate(affs))
    year = datetime.date.today().year
    # mnras.cls prints the "!" of a float position ([t!]) as text
    no_bang = lambda t: re.sub(r"(\\begin\{(?:figure|table)\*?\})\s*\[([^\]]*)\]",
                               lambda m: m.group(1) + "[" + (m.group(2).replace("!", "") or "t") + "]", t)
    p.body, p.appendix = no_bang(p.body), no_bang(p.appendix)
    out = header(p, j, "\\documentclass[fleqn,usenatbib]{%s}" % p.cls,
                 ["\\usepackage[T1]{fontenc}", "\\usepackage{graphicx}", "\\usepackage{amsmath}",
                  "\\usepackage{amssymb}", "\\usepackage{booktabs}", "\\usepackage{hyperref}"])
    short = p.shorttitle or "TODO short title"
    out += ["", "\\title[%s]{%s}" % (short, p.title or "TODO Title"), "",
            "\\author[%s]{\n%s\n\\\\\n%s\n}" % (short_authors(p), author_line, aff_lines), "",
            "\\date{Accepted XXX. Received YYY; in original form ZZZ}", "",
            "\\pubyear{%d}" % year, "", "\\begin{document}", "\\label{firstpage}",
            "\\pagerange{\\pageref{firstpage}--\\pageref{lastpage}}", "\\maketitle", "",
            "\\begin{abstract}", p.abstract or "TODO.", "\\end{abstract}", "",
            "%% TODO: MNRAS keywords must be chosen from the journal's keyword list.",
            "\\begin{keywords}", " -- ".join(p.keywords) or "TODO", "\\end{keywords}", "",
            p.body.strip(), ""]
    if p.acknowledgments:
        out += ["\\section*{Acknowledgements}", "", p.acknowledgments, ""]
    out += facilities_software(p)
    if p.contribution:
        out += ["\\section*{Author Contributions}", "", p.contribution, ""]
    out += ["\\section*{Data Availability}", "", "TODO: MNRAS requires a Data Availability statement.", "",
            "\\bibliographystyle{%s}" % p.bst, "\\bibliography{%s}" % bib_names(p), ""]
    if p.appendix.strip():
        out += ["\\appendix", "", p.appendix.strip(), ""]
    out += ["\\bsp", "\\label{lastpage}", "\\end{document}", ""]
    return "\n".join(out)


def render_elsevier(p: Paper, j: dict) -> str:
    affs, nums = affil_numbers(p.authors)
    out = header(p, j, "\\documentclass[preprint,12pt,authoryear]{%s}" % p.cls,
                 ["\\usepackage{graphicx}", "\\usepackage{amsmath}", "\\usepackage{amssymb}",
                  "\\usepackage{booktabs}", "\\usepackage{lineno}", "\\usepackage{hyperref}"])
    out += ["", "\\journal{%s}" % j["journal"], "", "\\begin{document}", "", "\\begin{frontmatter}", "",
            "\\title{%s}" % (p.title or "TODO Title"), ""]
    for a, n in zip(p.authors, nums):
        lab = "[%s]" % ",".join(map(str, n)) if n else ""
        cor = "\\corref{cor1}" if a["corresponding"] else ""
        out.append("\\author%s{%s%s}%s" % (lab, a["name"], cor, orcid_comment(a)))
        for em in a["emails"][:1]:
            out.append("\\ead{%s}" % em)
    if any(a["corresponding"] for a in p.authors):
        out.append("\\cortext[cor1]{Corresponding author}")
    out.append("")
    for i, aff in enumerate(affs):
        out.append("\\affiliation[%d]{organization={%s}}" % (i + 1, aff))
    out += ["", "\\begin{abstract}", p.abstract or "TODO.", "\\end{abstract}", "",
            "%% TODO: most Elsevier journals ask for highlights (3-5 bullet points, each at most 85 characters),",
            "%% usually uploaded as a separate file.",
            "\\begin{keyword}", " \\sep ".join(p.keywords) or "TODO", "\\end{keyword}", "",
            "\\end{frontmatter}", "", "\\linenumbers", "", p.body.strip(), ""]
    if p.acknowledgments:
        out += ["\\section*{Acknowledgements}", "", p.acknowledgments, ""]
    out += facilities_software(p)
    if p.contribution:
        out += ["\\section*{CRediT authorship contribution statement}", "", p.contribution, ""]
    out += ["\\section*{Data availability}", "", "TODO.", ""]
    if p.appendix.strip():
        out += ["\\appendix", "", p.appendix.strip(), ""]
    out += ["\\bibliographystyle{%s}" % p.bst, "\\bibliography{%s}" % bib_names(p), "",
            "\\end{document}", ""]
    return "\n".join(out)


def render_springer(p: Paper, j: dict) -> str:
    affs, nums = affil_numbers(p.authors)
    out = header(p, j, "\\documentclass[pdflatex,%s]{%s}" % (p.bst, p.cls),
                 ["\\usepackage{graphicx}", "\\usepackage{multirow}", "\\usepackage{amsmath,amssymb,amsfonts}",
                  "\\usepackage[title]{appendix}", "\\usepackage{xcolor}", "\\usepackage{booktabs}"])
    out += ["", "\\raggedbottom", "", "\\begin{document}", "",
            "\\title[%s]{%s}" % (p.shorttitle or "TODO short title", p.title or "TODO Title"), ""]
    cor_affs = set()
    for a, n in zip(p.authors, nums):
        given, sur = split_name(a["name"])
        lab = "[%s]" % ",".join(map(str, n)) if n else ""
        star = "*" if a["corresponding"] else ""
        if a["corresponding"]:
            cor_affs.update(n[:1])
        email = "\\email{%s}" % tex_email(a["emails"][0]) if a["emails"] else ""
        out.append("\\author%s%s{\\fnm{%s} \\sur{%s}}%s%s" % (star, lab, given, sur, email, orcid_comment(a)))
    out.append("")
    for i, aff in enumerate(affs):
        star = "*" if (i + 1) in cor_affs else ""
        out.append("\\affil%s[%d]{\\orgname{%s}}" % (star, i + 1, aff))
    abstract = re.sub(r"\n\s*\n", lambda m: "\n\\par\n", (p.abstract or "TODO.").strip())
    out += ["", "\\abstract{%s}" % abstract, "", "\\keywords{%s}" % (", ".join(p.keywords) or "TODO"), "",
            "\\maketitle", "", p.body.strip(), "", "\\backmatter", ""]
    if p.acknowledgments:
        out += ["\\bmhead{Acknowledgements}", "", p.acknowledgments, ""]
    out += facilities_software(p)
    out += ["\\section*{Declarations}", "",
            "%% TODO: check which declarations the journal asks for (Funding, Competing interests,",
            "%% Data availability, Code availability, Author contribution, ...).", "\\begin{itemize}",
            "\\item Funding: TODO", "\\item Competing interests: TODO", "\\item Data availability: TODO",
            "\\item Code availability: TODO",
            "\\item Author contribution: %s" % (one_line(p.contribution) if p.contribution else "TODO"),
            "\\end{itemize}", ""]
    if p.appendix.strip():
        out += ["\\begin{appendices}", "", p.appendix.strip(), "", "\\end{appendices}", ""]
    out += ["\\bibliography{%s}" % bib_names(p), "", "\\end{document}", ""]
    return "\n".join(out)


def initials(name: str) -> str:
    """'Yong-Jae Moon' -> 'Y.-J. Moon' (A&A writes authors as initials and family name)."""
    given, sur = split_name(name)
    if not given:
        return name
    parts = []
    for w in given.split():
        parts.append("-".join(x[0] + "." for x in w.split("-") if x) if w[0].isalpha() else w)
    return " ".join(parts) + " " + sur


def natbib_to_apacite(text: str) -> str:
    """natbib citations -> apacite (AGU): citep -> cite, citet -> citeA, citealt -> citeNP."""
    names = {"citep": "cite", "citet": "citeA", "cite": "citeA", "citealt": "citeNP", "citealp": "citeNP",
             "citeauthor": "citeauthor", "citeyear": "citeyearNP", "citeyearpar": "citeyear"}
    pat = re.compile(r"\\(citep|citet|citealt|citealp|citeauthor|citeyearpar|citeyear|cite)\*?(?![A-Za-z])")
    out, pos = [], 0
    for m in pat.finditer(text):
        if m.start() < pos:
            continue
        i = m.end()
        opts = []
        for _ in range(2):
            g = group(text, i, "[", "]")
            if not g:
                break
            opts.append(g[0])
            i = g[1]
        g = group(text, i)
        if not g:
            continue
        out.append(text[pos:m.start()])
        cmd = "\\" + names[m.group(1)]
        if len(opts) == 2:
            cmd += ("<%s>" % opts[0] if opts[0].strip() else "") + ("[%s]" % opts[1] if opts[1].strip() else "")
        elif len(opts) == 1 and opts[0].strip():
            cmd += "[%s]" % opts[0]
        out.append(cmd + "{" + g[0] + "}")
        pos = g[1]
    out.append(text[pos:])
    return "".join(out)


def render_aas(p: Paper, j: dict) -> str:
    out = [
        "%% Manuscript for an AAS journal (AASTeX, class " + p.cls + ")",
        "%%",
        "%% Layout:",
        "%%   main.tex            -> manuscript layout (default; used for submission)",
        "%%   main_twocolumn.tex  -> two-column preview of the same source",
        "%%",
        "%% main_twocolumn.tex defines \\aasoptions before \\input{main}; otherwise the",
        "%% manuscript options below are used.",
        "\\providecommand{\\aasoptions}{manuscript,linenumbers,amsmath}",
        "\\documentclass[\\aasoptions]{%s}" % p.cls,
        "",
        "\\usepackage{booktabs}",
        "\\usepackage{multirow}",
        "",
        "\\graphicspath{{./}{figures/}}",
        "",
        "%% Running headers",
        "\\shorttitle{%s}" % (p.shorttitle or "TODO short title"),
        "\\shortauthors{%s}" % (p.shortauthors or "TODO et al."),
        "",
        "\\begin{document}",
        "",
        "\\title{%s}" % p.title,
        "",
        "%% \\author[ORCID]{Name}: the ORCID is optional. Repeat the block for each author.",
    ]
    for a in p.authors:
        out.append("\\author%s{%s}" % ("[%s]" % a["orcid"] if a["orcid"] else "", a["name"]))
        out += ["\\affiliation{%s}" % aff for aff in a["affs"]]
        out += ["\\email{%s}" % e for e in a["emails"][:1]]
        out.append("")
    for a in p.authors:
        if a["corresponding"]:
            out += ["\\correspondingauthor{%s}" % a["name"]] + ["\\email[show]{%s}" % e for e in a["emails"][:1]]
            out.append("")
    out += ["\\begin{abstract}", p.abstract, "\\end{abstract}", "",
            "\\keywords{%s}" % " --- ".join(p.keywords), "", p.body.strip(), ""]
    out += ["\\begin{acknowledgments}", p.acknowledgments or "TODO.", "\\end{acknowledgments}", ""]
    if p.appendix.strip():
        out += ["\\appendix", "", p.appendix.strip(), ""]
    out += ["\\bibliography{%s}{}" % bib_names(p), "\\bibliographystyle{%s}" % p.bst, "", "\\end{document}", ""]
    return "\n".join(out)


def render_agu(p: Paper, j: dict) -> str:
    affs, nums = affil_numbers(p.authors)
    p.body, p.appendix = natbib_to_apacite(p.body), natbib_to_apacite(p.appendix)
    p.acknowledgments, p.software = natbib_to_apacite(p.acknowledgments), natbib_to_apacite(p.software)
    out = header(p, j, "\\documentclass[draft]{%s}" % p.cls,
                 ["\\usepackage{amsmath}", "\\usepackage{amssymb}", "\\usepackage{booktabs}"])
    out += ["", "\\begin{document}", "",
            "%% TODO: the journal (Space Weather, JGR: Space Physics, Geophysical Research Letters, ...)",
            "\\journalname{%s}" % j["journal"], "", "\\title{%s}" % p.title, ""]
    names = ["    %s\\affil{%s}" % (a["name"], ",".join(map(str, n))) if n else "    " + a["name"]
             for a, n in zip(p.authors, nums)]
    out += ["\\authors{%", ",\n".join(names), "}", ""]
    for i, aff in enumerate(affs):
        out.append("\\affiliation{%d}{%s}" % (i + 1, aff))
    out.append("")
    for a in p.authors:
        if a["corresponding"]:
            out.append("\\correspondingauthor{%s}{%s}" % (a["name"], tex_email(a["emails"][0]) if a["emails"] else "TODO"))
    out += ["", "%% Key points: three, each 140 characters or fewer, complete sentences.",
            "\\keypoints{TODO: key point 1}{TODO: key point 2}{TODO: key point 3}", "",
            "\\maketitle", "",
            "\\begin{abstract}", p.abstract,
            "  \\begin{plainlanguagesummary}", "  TODO: Plain Language Summary.", "  \\end{plainlanguagesummary}",
            "\\end{abstract}", "",
            "%% AGU index terms are chosen at submission; these are the keywords of the AASTeX version:",
            "%% " + "; ".join(p.keywords), "",
            p.body.strip(), ""]
    out += ["\\section*{Open Research}", "", "TODO: data and software availability (AGU requires this section).", ""]
    out += facilities_software(p)
    if p.contribution:
        out += ["\\section*{Author Contributions}", "", p.contribution, ""]
    if p.acknowledgments:
        out += ["\\acknowledgments", p.acknowledgments, ""]
    out += ["\\bibliography{%s}" % bib_names(p), ""]
    if p.appendix.strip():
        out += ["\\appendix", "", p.appendix.strip(), ""]
    out += ["\\end{document}", ""]
    return "\n".join(out)


def render_aa(p: Paper, j: dict) -> str:
    affs, nums = affil_numbers(p.authors)
    out = header(p, j, "\\documentclass{%s}" % p.cls,
                 ["\\usepackage{graphicx}", "\\usepackage{booktabs}", "\\usepackage{hyperref}"])
    out += ["", "\\begin{document}", "", "\\title{%s}" % p.title, "",
            "%% A&A: authors as initials and family name, separated by \\and; no ORCIDs (they are taken from",
            "%% the submission system). \\corrauth marks the corresponding author."]
    names = []
    for a, n in zip(p.authors, nums):
        inst = "\\inst{%s}" % ",".join(map(str, n)) if n else ""
        mail = ""
        if a["emails"]:
            mail = ("\\corrauth{%s}" if a["corresponding"] else "\\email{%s}") % tex_email(a["emails"][0])
        names.append(initials(a["name"]) + inst + mail)
    out += ["\\author{" + "\n        \\and ".join(names) + "}", "",
            "\\institute{" + "\n           \\and ".join(affs) + "}", "",
            "\\date{Received XXX; accepted YYY}", "",
            "%% TODO: A&A asks for a structured abstract with five arguments:",
            "%% \\abstract{context}{aims}{methods}{results}{conclusions} (context and conclusions may be empty).",
            "\\abstract{%s}" % re.sub(r"\n\s*\n", lambda m: "\n\\par\n", p.abstract.strip()), "",
            "%% TODO: A&A keywords must be chosen from the journal's keyword list.",
            "\\keywords{%s}" % " -- ".join(p.keywords), "", "\\maketitle", "", p.body.strip(), ""]
    if p.acknowledgments:
        out += ["\\begin{acknowledgements}", p.acknowledgments, "\\end{acknowledgements}", ""]
    out += facilities_software(p)
    out += ["\\bibliographystyle{%s}" % p.bst, "\\bibliography{%s}" % bib_names(p), ""]
    if p.appendix.strip():
        out += ["\\begin{appendix}", "", p.appendix.strip(), "", "\\end{appendix}", ""]
    out += ["\\end{document}", ""]
    return "\n".join(out)


RENDER = {"aas": render_aas, "agu": render_agu, "aa": render_aa, "mnras": render_mnras,
          "elsevier": render_elsevier, "springer": render_springer}

# ---------------------------------------------------------------------------
# The journals' official files: downloaded, or uploaded by the author
# ---------------------------------------------------------------------------

def journal_dir(jid: str) -> Path:
    return JOURNAL_FILES / jid


def files_of(jid: str) -> list[Path]:
    d = journal_dir(jid)
    return sorted(f for f in d.iterdir() if f.is_file() and f.name != "source.txt") if d.is_dir() else []


def pick(names: list[str], pattern: str) -> str:
    """The newest name matching `pattern` (aastex7* -> aastex702 over aastex701)."""
    hits = sorted(n for n in names if fnmatch.fnmatch(n, pattern))
    return hits[-1] if hits else ""


def class_names(jid: str) -> tuple[str, str]:
    """(class, bibliography style) file names without extension, from the journal's files."""
    j = JOURNALS[jid]
    names = [f.name for f in files_of(jid)]
    cls = pick([n[:-4] for n in names if n.endswith(".cls")], j["cls"])
    bst = pick([n[:-4] for n in names if n.endswith(".bst")], j["bst"]) if j.get("bst") else ""
    return cls, bst


def ready(jid: str) -> bool:
    return bool(class_names(jid)[0])


def install_zip(jid: str, data: bytes, origin: str = "") -> None:
    """Take the journal's files from its official zip (searched recursively, nested zips too)."""
    j = JOURNALS[jid]
    if len(data) > MAX_ZIP:
        raise ValueError("파일이 너무 커요")
    found: dict[str, bytes] = {}
    sources: dict[str, bytes] = {}            # every file, for a class made from a .ins

    def walk(blob: bytes, depth: int) -> None:
        try:
            z = zipfile.ZipFile(io.BytesIO(blob))
        except zipfile.BadZipFile:
            raise ValueError("zip 파일이 아니에요")
        for info in z.infolist():
            if info.is_dir() or info.file_size > MAX_ZIP:
                continue
            name = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if not name or name.startswith("."):
                continue
            if name.lower().endswith(".zip") and depth < 2:
                walk(z.read(info), depth + 1)
            elif any(fnmatch.fnmatch(name, k) for k in j["keep"]):
                found.setdefault(name, z.read(info))
            elif j.get("build") and name.endswith((".ins", ".dtx")):
                sources.setdefault(name, z.read(info))

    walk(data, 0)
    if j.get("build") and not any(n.endswith(".cls") for n in found) and j["build"] in sources:
        with tempfile.TemporaryDirectory() as tmp:
            for n, b in sources.items():
                (Path(tmp) / n).write_bytes(b)
            try:
                subprocess.run(["tex", "-interaction=nonstopmode", j["build"]], cwd=tmp, capture_output=True,
                               timeout=120)
            except (OSError, subprocess.SubprocessError) as e:
                raise ValueError(f"클래스 파일을 만들지 못했어요 (TeX가 필요해요): {e}") from e
            for f in Path(tmp).iterdir():
                if any(fnmatch.fnmatch(f.name, k) for k in j["keep"]):
                    found.setdefault(f.name, f.read_bytes())
    if not any(fnmatch.fnmatch(n, j["cls"] + ".cls") for n in found):
        raise ValueError("이 zip에는 %s 의 클래스 파일(%s.cls)이 없어요. 공식 템플릿 zip인지 확인해 주세요"
                         % (j["short"], j["cls"]))
    d = journal_dir(jid)
    tmp = d.with_name(d.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for n, b in found.items():
        (tmp / n).write_bytes(b)
    (tmp / "source.txt").write_text("%s\n%s\n%s\n" % (j["source"], origin or "uploaded", datetime.date.today()),
                                    encoding="utf-8")
    shutil.rmtree(d, ignore_errors=True)
    tmp.rename(d)


def fetch(jid: str) -> None:
    """Download the journal's official files, unless they are here already."""
    j = JOURNALS[jid]
    if ready(jid):
        return
    if not j.get("download"):
        raise ValueError(j.get("manual") or "이 저널의 템플릿은 직접 받아 올려 주세요")
    req = urllib.request.Request(j["download"], headers={"User-Agent": "manuscript-studio"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = r.read(MAX_ZIP + 1)
    except OSError as e:
        raise ValueError(f"{j['short']} 템플릿을 받지 못했어요 ({e}). 공식 페이지에서 zip을 받아 올려 주세요") from e
    install_zip(jid, data, j["download"])


def journal_list() -> list[dict]:
    return [{"id": k, "name": v["name"], "short": v["short"], "page": v.get("page", ""),
             "auto": bool(v.get("download")), "manual": v.get("manual", ""), "ready": ready(k)}
            for k, v in JOURNALS.items()]

# ---------------------------------------------------------------------------
# The paper folder
# ---------------------------------------------------------------------------

AGENT_RULES = {
    "tables_aas": "- Write tables in `main.tex` with AASTeX `deluxetable` / `deluxetable*`.",
    "tables": "- Write tables in `main.tex` with `table` / `table*` and `tabular` (booktabs rules are fine).",
}


def agents_md(jid: str, cls: str, bst: str) -> str:
    """The paper's AGENTS.md: the template's, filled in for the journal."""
    j = JOURNALS[jid]
    try:
        text = (TEMPLATE / "AGENTS.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    files = "`%s.cls`" % cls + (", `%s.bst`" % bst if bst else "")
    return (text.replace("{{JOURNAL}}", j["name"]).replace("{{CLASS}}", cls).replace("{{FILES}}", files)
            .replace("{{TABLES}}", AGENT_RULES["tables_aas" if jid == "aas" else "tables"])
            .replace("{{TWOCOLUMN}}", " `main_twocolumn.tex` is only a two-column preview wrapper; do not edit it."
                     if jid == "aas" else "")
            .replace("{{SUBMIT}}", "YYMMDD_AAS#####" if jid == "aas" else "YYMMDD_" + re.sub(r"\W", "", j["short"])))


def copy_paper(src: Path, dest: Path) -> None:
    def ignore(dirpath, names):
        here = Path(dirpath)
        skip = {n for n in names if n in SKIP_DIRS or n.startswith("~$")}
        if here == src:
            skip |= {n for n in names if n in AAS_FILES or n == "submit"}
        return skip
    shutil.copytree(src, dest, ignore=ignore)
    (dest / "submit").mkdir(exist_ok=True)


def finish(p: Paper, dest: Path, jid: str, notes: list[str]) -> None:
    """Write main.tex, AGENTS.md and the journal's files into the paper folder."""
    j = JOURNALS[jid]
    text = RENDER[jid](p, j)
    for f in files_of(jid):
        shutil.copy2(f, dest / f.name)
    (dest / "main.tex").write_text(text, encoding="utf-8", newline="\n")
    md = agents_md(jid, p.cls, p.bst)
    if md:
        (dest / "AGENTS.md").write_text(md, encoding="utf-8", newline="\n")
    rc = dest / ".latexmkrc"
    if jid == "aas":
        (dest / "main_twocolumn.tex").write_text(
            "%% ApJS-like two-column preview of main.tex. Edit main.tex, not this file.\n"
            "\\def\\aasoptions{twocolumn,amsmath}\n\\input{main}\n", encoding="utf-8", newline="\n")
    elif rc.is_file():
        rc.write_text(re.sub(r"\n#\s+`latexmk main_twocolumn.tex`[^\n]*", "", rc.read_text(encoding="utf-8")),
                      encoding="utf-8", newline="\n")


def start_paper(jid: str, author: str = "") -> Paper:
    """The placeholders of a new paper (the author's name first, when known)."""
    p = Paper()
    p.new = True
    p.title = "TODO: Title of the Paper"
    p.shorttitle, p.shortauthors = "TODO short title", "TODO et al."
    aff = "TODO Department, University, City, Postal Code, Country"
    p.authors = [{"name": "TODO First Author", "orcid": "", "affs": [aff], "emails": ["TODO@example.org"],
                  "corresponding": False},
                 {"name": "TODO Second Author", "orcid": "", "affs": [aff], "emails": ["TODO@example.org"],
                  "corresponding": True}]
    p.abstract, p.keywords, p.acknowledgments = "TODO.", ["TODO"], "TODO."
    p.body = "\n\n".join("\\section{%s} \\label{sec:%s}\n\nTODO." % (t, k) for t, k in (
        ("Introduction", "intro"), ("Data", "data"), ("Method", "method"), ("Results", "results"),
        ("Discussion", "discussion"), ("Summary and Conclusion", "summary")))
    p.bibs = ["references"]
    if author.strip():
        p.authors[0]["name"] = author.strip()
        p.shortauthors = short_authors(p)
    return p


def new_paper(dest: Path, jid: str, author: str = "") -> list[str]:
    """Fill a folder copied from studio/template/ with a new paper in the format of `jid`."""
    if jid not in RENDER:
        raise ValueError("지원하지 않는 저널이에요: %s" % jid)
    p = start_paper(jid, author)
    p.cls, p.bst = class_names(jid)
    if not p.cls:
        raise ValueError("%s 템플릿을 아직 받지 않았어요" % JOURNALS[jid]["short"])
    notes: list[str] = []
    finish(p, dest, jid, notes)
    return notes


def convert(src: Path, dest: Path, jid: str) -> list[str]:
    """Write the AASTeX paper `src` into the new folder `dest` in the format of journal `jid`.
    Returns notes for the author."""
    if jid not in RENDER or jid == "aas":
        raise ValueError("지원하지 않는 저널이에요: %s" % jid)
    j = JOURNALS[jid]
    source = (src / "main.tex").read_text(encoding="utf-8")
    p = parse_aas(source)
    p.cls, p.bst = class_names(jid)
    if not p.cls:
        raise ValueError("%s 템플릿을 아직 받지 않았어요" % j["short"])
    notes = list(p.notes)
    p.body = body_to_latex(p.body, notes)
    p.appendix = body_to_latex(p.appendix, notes)
    p.used = source
    for b in p.bibs or ["references"]:
        try:
            p.used += (src / (b if b.endswith(".bib") else b + ".bib")).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    if any(a["orcid"] for a in p.authors):
        notes.append("ORCID는 이 양식에 넣는 명령이 없어 저자 줄 옆 주석으로 남겼어요."
                     if jid != "aa" else "A&A는 원고에 ORCID를 넣지 않아요(투고 시스템에서 받음). ORCID는 옮기지 않았어요.")
    if jid == "agu":
        notes.append("AGU 클래스는 natbib 대신 apacite를 써서 \\citep → \\cite, \\citet → \\citeA 로 바꿨어요.")
        notes.append("AGU가 요구하는 Key Points, Plain Language Summary, Open Research 를 TODO로 넣었어요.")
        if "\\footnote" in p.body:
            notes.append("AGU 원고에는 각주를 쓰지 않아요. 본문의 \\footnote 를 본문이나 참고문헌으로 옮겨 주세요.")
    if jid == "aa":
        notes.append("A&A는 구조화된 초록(context, aims, methods, results, conclusions)을 요구해요. 초록을 나눠 주세요.")
    copy_paper(src, dest)
    finish(p, dest, jid, notes)
    return notes


# ---------------------------------------------------------------------------
# Documents that are not journal papers: a CV, and a plain document
# ---------------------------------------------------------------------------

def tex_text(s: str) -> str:
    """Plain text (a name, a title) made safe for LaTeX."""
    rep = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
           "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(rep.get(c, c) for c in s)


# The CV: the CurVe class (TeX Live, MiKTeX) with a small style of our own, one file per section.
# The layout follows the "A Customised CurVe CV" look: name header with icon fields, a shaded rule
# under each section title, dated entries.
CV_FILES = {
    "main.tex": r"""%% Curriculum vitae (CurVe class), made by the manuscript studio on @DATE@.
%% Compile main.tex. Each section is its own file; add or drop \makerubric lines below.
\documentclass[a4paper,11pt,english]{curve}
\usepackage{cv-style}
@KOTEX@
\continuedname{}

%% Photo: put photo.jpg in this folder and change \excludecomment to \includecomment.
\excludecomment{fullonly}

\leftheader{%
  {\LARGE\bfseries\sffamily @NAME@}
  \\[10pt]
  \makefield{\faMapMarker*}{TODO City, Country}
  \makefield{\faEnvelope[regular]}{\href{mailto:TODO@example.org}{\texttt{TODO@example.org}}}
  \makefield{\faOrcid}{\href{https://orcid.org/0000-0000-0000-0000}{\texttt{TODO ORCID}}}
}
\rightheader{~}
\begin{fullonly}
\photo[r]{photo.jpg}
\photoscale{0.155}
\end{fullonly}

\title{Curriculum Vitae}

\begin{document}
\makeheaders[c]

\makerubric{personal}
\makerubric{education}
\makerubric{positions}
\makerubric{publications}
\makerubric{presentations}
\makerubric{awards}

\end{document}
""",
    "cv-style.sty": r"""%% Style of the CV (CurVe class). Written for the manuscript studio; the look follows
%% LianTze Lim's "A Customised CurVe CV" template.
\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{cv-style}
\RequirePackage[T1]{fontenc}
\RequirePackage[default,defaultsans]{lato}
\RequirePackage[varqu,varl,scale=0.94]{zi4}
\renewcommand{\familydefault}{\sfdefault}
\RequirePackage{graphicx}
\RequirePackage[hyphens]{url}
\RequirePackage{babel}
\RequirePackage[fixed]{fontawesome5}
\RequirePackage[a4paper,nohead,nofoot,hmargin=2.25cm,vmargin=2cm]{geometry}
\RequirePackage{relsize}
\RequirePackage[dvipsnames,svgnames]{xcolor}
\RequirePackage{tikz}
\RequirePackage{comment}
\raggedright
\definecolor{RuleColour}{HTML}{88AC0B}
\definecolor{MarkColour}{HTML}{B6073F}

\headerscale{1}
\rubricfont{\Large\bfseries\sffamily}
\setlength{\rubricspace}{2pt}
\setlength{\rubricafterspace}{-3pt}
\def\@@rubrichead#1{%
  \begin{tikzpicture}[baseline]
  \shade[left color=RuleColour!60!white, right color=white] rectangle (\@almosttextwidth,2.5pt);
  \node[font={\@rubricfont},inner sep=0pt,text ragged,anchor=south west,text depth=.5ex,text height=1.5ex] at (1pt,2pt) {#1};
  \end{tikzpicture}%
  \vspace\rubricspace}
\keyalignment{l}
\rubricalignment{l}
\renewcommand{\arraystretch}{1.25}
\urlstyle{tt}
\prefix{\hspace*{-1ex}\color{MarkColour!80!black}\relscale{.9}\faBookmark\hspace*{1ex}}

%% \makefield{icon}{text}: one item of the header
\newcommand{\makefield}[2]{\makebox[1.5em]{\color{MarkColour!80!black}#1} #2\hspace{2em}}
\RequirePackage[colorlinks=true,allcolors=black,breaklinks=true]{hyperref}
""",
    "personal.tex": r"""%!TEX root = main.tex
\begin{rubric}{Personal Details}
\entry*[Nationality]
	TODO
\entry*[Languages]
	TODO (native), English
\end{rubric}
""",
    "education.tex": r"""%!TEX root = main.tex
\begin{rubric}{Education}
\entry*[TODO -- present]%
	\textbf{Ph.D., TODO University} --- TODO field.\par
	Advisor: TODO.
%
\entry*[TODO -- TODO]%
	\textbf{B.S., TODO University} --- TODO field.
\end{rubric}
""",
    "positions.tex": r"""%!TEX root = main.tex
\begin{rubric}{Research Experience}
\entry*[TODO -- present]%
	\textbf{TODO Position}, TODO Institution.\par
	TODO: what you worked on.
\end{rubric}
""",
    "publications.tex": r"""%!TEX root = main.tex
%% One entry per paper: title / authors (your own name underlined) / journal, year / doi
\begin{rubric}{Publications}
\entry*[TODO]%
	\textbf{TODO Title of the paper.}\par
	\underline{@NAME@}, TODO Co-author.\par
	\textit{TODO Journal}, TODO Volume, TODO Pages (TODO Year).
	\href{https://doi.org/TODO}{doi:TODO}
\end{rubric}
""",
    "presentations.tex": r"""%!TEX root = main.tex
\begin{rubric}{Presentations}
\entry*[TODO]%
	\textbf{TODO Title of the talk or poster.}\par
	TODO Meeting, City, Oral/Poster.
\end{rubric}
""",
    "awards.tex": r"""%!TEX root = main.tex
\begin{rubric}{Awards}
\entry*[TODO]%
	\textbf{TODO Award}, TODO.
\end{rubric}
""",
}

DOC_TEX = r"""%% Document made by the manuscript studio on @DATE@.
\documentclass[11pt]{article}
\usepackage[T1]{fontenc}
\usepackage[a4paper,margin=2.5cm]{geometry}
\usepackage{graphicx}
\usepackage{amsmath}
\usepackage[hidelinks]{hyperref}
\graphicspath{{./}{figures/}}

\title{@TITLE@}
\author{@NAME@}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}
TODO.

\end{document}
"""


def new_plain(dest: Path, kind: str, name: str = "", title: str = "") -> None:
    """Fill a folder copied from studio/template/ with a CV (kind "cv") or a plain document ("doc")."""
    today = datetime.date.today().isoformat()
    who = tex_text(name.strip()) or "TODO Name"
    kotex = "\\usepackage{kotex}" if re.search(r"[\uac00-\ud7a3]", name + title) else ""
    if kind == "cv":
        for fname, text in CV_FILES.items():
            text = text.replace("@DATE@", today).replace("@NAME@", who).replace("@KOTEX@", kotex)
            (dest / fname).write_text(text, encoding="utf-8", newline="\n")
        for f in ("references.bib",):
            try:
                (dest / f).unlink()
            except OSError:
                pass
        what = "a curriculum vitae (CurVe class; `main.tex` and one file per section, style in `cv-style.sty`)"
    else:
        text = DOC_TEX.replace("@DATE@", today).replace("@NAME@", who).replace("@TITLE@", tex_text(title.strip()) or "TODO Title")
        text = text.replace("\\usepackage[T1]{fontenc}", "\\usepackage[T1]{fontenc}\n" + kotex if kotex else "\\usepackage[T1]{fontenc}")
        (dest / "main.tex").write_text(text, encoding="utf-8", newline="\n")
        what = "a document (%s) in plain LaTeX (`main.tex`, article class)" % (title.strip() or "untitled")
    (dest / "AGENTS.md").write_text(
        "# Working rules\n\nThis folder holds %s. It is edited from the browser studio (http://127.0.0.1:8642/), "
        "which recompiles it whenever a file changes on disk.\n\n"
        "- Keep facts as the author gives them; do not invent dates, titles, numbers or publications. Mark what "
        "still needs checking with `TODO`.\n- After editing, check that the build has no LaTeX errors.\n" % what,
        encoding="utf-8", newline="\n")
    rc = dest / ".latexmkrc"
    if rc.is_file():
        rc.write_text(re.sub(r"\n#\s+`latexmk main_twocolumn.tex`[^\n]*", "", rc.read_text(encoding="utf-8")),
                      encoding="utf-8", newline="\n")
