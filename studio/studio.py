"""Manuscript studio: file tree + LaTeX editor and live PDF, side by side (Overleaf-like),
for every paper folder of the workspace.

    start_studio.cmd  (Windows)               # recommended: restarts itself when studio.py changes
    sh start_studio.sh  (macOS, Linux)
    python studio/studio.py                   # http://127.0.0.1:8642/
    python studio/studio.py --port 9000
    python studio/studio.py --workspace D:/other/papers

Workspace (by default the folder that holds this studio/ folder)
  <workspace>/studio/     this server, its page (viewer/) and the new-paper template (template/)
  <workspace>/<paper>/    one folder per paper; a folder is a paper when it holds main.tex (LaTeX)
                          or main.docx (Word)

The page shows one paper at a time (?paper=<folder name>). The paper menu in the top bar
switches papers, creates a new one from studio/template/, and renames the open one (its folder).

Layout of the browser UI
  left    file tree (.tex/.bib/.cls/.bst/figures, ...) and editor
  right   compiled manuscript (Manuscript / Two-column), SyncTeX-linked

Ctrl+S in the editor saves and compiles. Files changed on disk by Claude or
another editor are compiled automatically and reloaded in the editor. A paper is
compiled and watched from the first time it is opened in the page.
When this file itself changes, the server restarts so the new code is used.

The server binds to 127.0.0.1 only. Write requests are accepted only from
this page (Host/Origin checks + custom header).

Sharing (the 공유 button): while a paper is shared, the server also listens on this computer's
network address, and whoever has the share link can open that one paper from another computer
on the same network. There are two links per paper: one to edit and one to read only. When
`cloudflared` is installed, a second link goes through a Cloudflare
quick tunnel and also works from outside the network. Everyone then edits the same text live
(see "Live editing" below). A guest cannot open other papers, make or rename papers, run scripts,
or use the history.

History (the 기록 button): while a paper changes, the server commits a snapshot of its files every
minute to a git repository of its own in studio/.history/ (separate from the paper's own git
repository), so an earlier state can be brought back. While a paper is shared, the server also
logs who changed what (studio/.history/<paper>.edits.jsonl); 기록 lists that too.
Word papers (main.docx): the editor shows the text of the document, one line per paragraph, and saving
writes the changes back into the .docx (docx_text.py); formatting, pictures, equations, footnotes and
tables are kept. The PDF preview is made by Microsoft Word (Windows) or LibreOffice, whichever is there.

Requires: aiohttp. LaTeX papers: pdflatex + bibtex (or latexmk), synctex. Word papers: Word or LibreOffice
for the PDF preview (editing works without them).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import itertools
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent))
import docx_text  # noqa: E402  (next to this file)
import journals  # noqa: E402

STUDIO = Path(__file__).resolve().parent
UI = STUDIO / "viewer"
TEMPLATE = STUDIO / "template"   # copied to make a new paper
SHARES_FILE = STUDIO / ".shares.json"   # share links that are on: {paper: token} (not in git)
PROFILE_FILE = STUDIO / ".profile.json"  # the author's answers on first start: name, journal, task (not in git)
HISTORY = STUDIO / ".history"           # automatic snapshots: one git repository per paper (not in git)
SNAPSHOT_EVERY = float(os.environ.get("STUDIO_SNAPSHOT_EVERY", 60))  # seconds between automatic snapshots of a changing paper
ON_STOP: list = []                      # called when the server is closed (not when it restarts itself)
UPDATE_URL = os.environ.get("STUDIO_UPDATE_URL", "https://raw.githubusercontent.com/coffee77iruk/manuscript-studio/main/VERSION")
ON_EXIT: list = []                      # called before the server restarts itself (unsaved shared text is written)
EDIT_IDLE = 20.0                        # seconds without typing after which one person's run of edits is logged
EDIT_CLIP = 400                         # characters of removed / added text kept per logged edit
WORKSPACE = STUDIO.parent        # holds one folder per paper; --workspace changes it

# A LaTeX paper has main.tex; its two-column preview exists when main_twocolumn.tex does.
# A Word paper has main.docx (and no main.tex) and one preview.
LAYOUT_FILES = {"manuscript": "main.tex", "twocolumn": "main_twocolumn.tex"}
MAIN_FILES = ("main.tex", "main.docx")
PAPER_NAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9])?")
IDLE_AFTER = 60.0     # seconds without a page showing a paper before its watcher slows down

WATCH_SUFFIXES = {".tex", ".bib", ".cls", ".bst", ".png", ".pdf", ".jpg", ".jpeg", ".eps", ".docx"}
WATCH_SKIP = {"build", "submit", "scripts", ".git", "figures_src"}
TREE_SKIP = {".git", "build", "scripts", "__pycache__"}
TEXT_SUFFIXES = {".tex", ".bib", ".cls", ".bst", ".md", ".txt", ".py", ".csv", ".json", ".sty", ".docx"}
EDIT_SUFFIXES = {".tex", ".bib", ".md", ".txt", ".py", ".csv", ".docx"}  # a .docx is edited as its text (docx_text.py)
READ_ONLY = {"main_twocolumn.tex"}  # .cls/.bst are read-only by suffix
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
UPLOAD_DIRS = {"figures"}
UPLOAD_SUFFIXES = {".png", ".jpg", ".jpeg", ".pdf", ".eps"}
MAX_TEXT = 5 * 1024 * 1024
MAX_UPLOAD = 100 * 1024 * 1024
LOCK_PREFIX = "~$"   # Word's lock file next to an open document (~$main.docx): not a file of the paper

ERROR_RE = re.compile(r"^(?:\S+?:\d+:|!) .*")


# ---------------------------------------------------------------------------
# Paths and files
# ---------------------------------------------------------------------------

def safe_path(root: Path, rel: str) -> Path | None:
    """Map a client path (posix, relative) to a file inside the paper folder `root`, or None."""
    if not rel or "\\" in rel or "\x00" in rel:
        return None
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in {"", ".", ".."} or part.startswith(".") for part in p.parts):
        return None
    if p.parts[0] in TREE_SKIP:
        return None
    full = (root / Path(*p.parts)).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    return full


def kind_of(path: Path) -> str:
    s = path.suffix.lower()
    if s in TEXT_SUFFIXES:
        return "text"
    if s in IMAGE_SUFFIXES:
        return "image"
    if s == ".pdf":
        return "pdf"
    return "other"


def is_script(rel: str) -> bool:
    """A file the studio can run (figures_src/*.py). Guests of a shared paper may read it but not change it:
    whoever shares the paper runs these on their own computer."""
    return PurePosixPath(rel).suffix.lower() == ".py"


def editable(rel: str) -> bool:
    p = PurePosixPath(rel)
    return p.suffix.lower() in EDIT_SUFFIXES and p.name not in READ_ONLY


def digest(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


_hash_cache: dict[str, tuple[float, int, str]] = {}


def file_hash(path: Path) -> str:
    st = path.stat()
    key = str(path)
    hit = _hash_cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    h = digest(path.read_bytes())
    _hash_cache[key] = (st.st_mtime, st.st_size, h)
    return h


def walk_tree(root: Path) -> list[dict]:
    out = []

    def visit(d: Path, prefix: str) -> None:
        try:
            children = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for c in children:
            if c.name.startswith((".", LOCK_PREFIX)) or c.name in TREE_SKIP and not prefix:
                continue
            rel = f"{prefix}{c.name}"
            if c.is_dir():
                out.append({"path": rel, "type": "dir"})
                visit(c, rel + "/")
            else:
                try:
                    st = c.stat()
                except OSError:
                    continue
                out.append({"path": rel, "type": "file", "kind": kind_of(c), "editable": editable(rel),
                            "size": st.st_size, "mtime": st.st_mtime})

    visit(root, "")
    return out


def text_hashes(root: Path, tree: list[dict]) -> dict[str, str]:
    out = {}
    for e in tree:
        if e["type"] == "file" and e["kind"] == "text":
            try:
                out[e["path"]] = file_hash(root / e["path"])
            except OSError:
                pass
    return out


def is_docx(path: Path | str) -> bool:
    return str(path).lower().endswith(".docx")


def read_doc(path: Path) -> tuple[str, str]:
    """The text of an editable file as the editor shows it, and the hash of the file's bytes.
    A .docx is shown as its text (one line per paragraph); raises docx_text.DocxError when it cannot be read."""
    data = path.read_bytes()
    if is_docx(path):
        return docx_text.read_text(data), digest(data)
    return data.decode("utf-8", errors="replace"), digest(data)


DOCX_STASH: dict[str, dict] = {}   # per .docx: objects removed by earlier saves (in memory only)


def doc_bytes(path: Path, text: str) -> bytes:
    """What to write to `path` so that its text becomes `text`. A .docx keeps everything but the changed text."""
    if is_docx(path):
        try:
            current = path.read_bytes()
        except FileNotFoundError:
            return docx_text.new_document([("", line) for line in text.split("\n")])
        # objects (pictures, footnotes, tables) removed by one save come back when their token is typed in later
        return docx_text.write_text(current, text, DOCX_STASH.setdefault(str(path).lower(), {}))
    return text.encode("utf-8", errors="replace")


def write_error(path: Path, e: OSError) -> str:
    if is_docx(path) and isinstance(e, PermissionError):
        return f"{path.name} 이(가) Word에서 열려 있어 저장하지 못했어요. Word에서 닫은 뒤 다시 저장해 주세요"
    return f"저장 실패: {e}"


def main_of(root: Path) -> str | None:
    """The main file of a paper folder: main.tex, else main.docx, else None (not a paper)."""
    for name in MAIN_FILES:
        if (root / name).is_file():
            return name
    return None


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        for attempt in range(10):  # Windows: target may be briefly locked by a reader
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def source_snapshot(root: Path) -> dict[str, float]:
    """mtime of every source file of a paper (the top-level folders in WATCH_SKIP are not entered)."""
    snap: dict[str, float] = {}
    top = str(root)
    for dirpath, dirnames, filenames in os.walk(top):
        if dirpath == top:
            dirnames[:] = [d for d in dirnames if d not in WATCH_SKIP]
        for name in filenames:
            if name.startswith((".", LOCK_PREFIX)) or os.path.splitext(name)[1].lower() not in WATCH_SUFFIXES:
                continue
            full = os.path.join(dirpath, name)
            try:
                snap[os.path.relpath(full, top)] = os.stat(full).st_mtime
            except OSError:
                pass
    return snap


def tex_title(main: Path) -> str:
    """The \\title{...} of a manuscript as plain text ("" when there is none)."""
    try:
        text = main.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = re.sub(r"(?<!\\)%.*", "", text)
    m = re.search(r"\\title\s*(?:\[[^\]]*\]\s*)?\{", text)
    if not m:
        return ""
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    title = re.sub(r"\\[A-Za-z]+\*?", " ", text[m.end():i - 1])
    title = re.sub(r"[{}$]", "", title).replace("~", " ")
    return " ".join(title.split())[:200]


def tex_class(main: Path) -> str:
    """The \\documentclass of a manuscript ("aastex702", "mnras", ...; "" when there is none)."""
    try:
        with main.open(encoding="utf-8", errors="replace") as f:
            head = f.read(20000)
    except OSError:
        return ""
    m = re.search(r"^[^%\n]*\\documentclass\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", head, re.M)
    return m.group(1).strip() if m else ""


def docx_title(main: Path) -> str:
    try:
        return docx_text.title_of(main.read_bytes())
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def ui_version() -> str:
    """Changes whenever the studio's own page files change, so open tabs reload themselves."""
    stamp = [(f.name, f.stat().st_mtime_ns) for f in sorted(UI.glob("*")) if f.is_file()]
    return digest(json.dumps(stamp).encode())


def ensure_perl() -> None:
    """MiKTeX's latexmk is a Perl script. Outside Git Bash, perl is usually not on PATH,
    so borrow the one that ships with Git for Windows (appended, so nothing is shadowed)."""
    if os.name != "nt" or shutil.which("perl"):
        return
    candidates = []
    git = shutil.which("git")
    if git:
        candidates.append(Path(git).resolve().parent.parent / "usr" / "bin")
    candidates += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin",
                   Path(r"C:\Strawberry\perl\bin")]
    for d in candidates:
        if (d / "perl.exe").exists():
            os.environ["PATH"] += os.pathsep + str(d)
            return


class Builder:
    """Compiles one paper (the folder `root`) on change. Speed-ups over a plain `latexmk` call:
    - only the layout being viewed is compiled; the other one is compiled when it is opened;
    - pdflatex is called directly and the PDF is shown after the first pass; BibTeX and the
      extra passes that settle references run afterwards and stop as soon as a newer edit
      arrives (the next build starts from the current file).
    Falls back to latexmk when pdflatex or bibtex is not on PATH."""

    RERUN_RE = re.compile(r"Rerun to get|may have changed|\(rerunfilecheck\).*[Rr]erun|Please \(re\)run|Rerun LaTeX")
    MAX_EXTRA_PASSES = 3

    # Precompiled preamble ("fast mode"): everything before \begin{document} is dumped once into a
    # format file, so each compile only typesets the body. The format is rebuilt in the background
    # whenever the preamble (or the class file) changes, checked against a normal compile, and used
    # only if it is faster. Any failure falls back to the normal compile.
    FAST_DRIVER = r"""%% Generated by scripts/studio.py: dumps the preamble of JOBFILE.tex into a format.
\let\FASTbegin\begin
\def\FASTdocname{document}
\def\begin#1{\def\FASTarg{#1}\ifx\FASTarg\FASTdocname\expandafter\FASTdump\else\expandafter\FASTbegin\expandafter{\FASTarg}\fi}
\def\FASTdump{%
  \let\begin\FASTbegin
  \def\documentclass{\FASTskip}%
  \long\def\FASTskip##1\begin##2{\def\FASTarg{##2}\ifx\FASTarg\FASTdocname\expandafter\FASTgo\else\expandafter\FASTskip\fi}%
  \def\FASTgo{\begin{document}}%
  \dump}
\input{JOBFILE}
"""

    MAIN = "main.tex"
    FORMAT = "tex"

    def find_layouts(self) -> dict[str, str]:
        return {n: f for n, f in LAYOUT_FILES.items() if (self.root / f).is_file()}

    def __init__(self, root: Path) -> None:
        self.root = root
        self.id = root.name
        self.build_dir = root / "build"
        self.build_dir.mkdir(exist_ok=True)
        self.layouts = self.find_layouts()
        self.nav: dict = {"seq": 0}       # last SyncTeX jump, read by this paper's editor-only / PDF-only tabs
        self.last_seen = time.time()      # last time a page asked for this paper
        self.stopped = False              # set before the folder is renamed: both loops end
        self.last_snapshot_at = 0.0       # last automatic history snapshot
        self.unsnapped = True             # files changed since then
        self.busy = threading.Lock()      # held while a compile runs
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.last_snapshot: dict[str, float] = {}
        self.status = {n: {"state": "pending", "version": 0, "errors": [], "warnings": 0, "seconds": None,
                           "total": None, "stale": True} for n in self.layouts}
        for n in self.layouts:
            pdf = self.build_dir / f"{n}.pdf"
            if pdf.exists():
                self.status[n].update(state="ok", version=int(pdf.stat().st_mtime * 1000))
        self.active = "manuscript"
        self.fast: dict[str, dict] = {}        # layout -> {"key", "args"} of a verified format
        self.fast_failed: dict[str, str] = {}  # layout -> preamble key whose format did not work
        self.fast_busy: set[str] = set()
        ensure_perl()
        self.latexmk = shutil.which("latexmk")
        self.pdflatex = shutil.which("pdflatex")
        self.bibtex = shutil.which("bibtex")
        self.synctex = shutil.which("synctex")

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.status))

    def _set(self, name: str, **kw) -> None:
        with self.lock:
            self.status[name].update(kw)

    def request(self) -> None:
        with self.lock:
            for st in self.status.values():
                st["stale"] = True
        self.wake.set()

    def view(self, name: str) -> None:
        """Called by the page with the layout it shows; compiles that layout if it is out of date."""
        self.last_seen = time.time()
        if name not in self.layouts:
            return
        with self.lock:
            changed = name != self.active
            self.active = name
            stale = self.status[name]["stale"]
        if changed and stale:
            self.wake.set()

    # -- one build ------------------------------------------------------------
    def _bib_key(self, outdir: Path, stem: str) -> str:
        aux = outdir / f"{stem}.aux"
        lines = []
        if aux.exists():
            lines = [ln for ln in aux.read_text(encoding="utf-8", errors="replace").splitlines()
                     if ln.startswith(("\\citation", "\\bibdata", "\\bibstyle"))]
        h = hashlib.sha1("\n".join(lines).encode())
        for f in sorted(self.root.glob("*.bib")) + sorted(self.root.glob("*.bst")):
            h.update(f.name.encode())
            h.update(f.read_bytes())
        return h.hexdigest()

    def _finish(self, name: str, outdir: Path, stem: str, ok: bool, out: str, t0: float, first: bool) -> None:
        dt = round(time.time() - t0, 1)
        log = outdir / f"{stem}.log"
        log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        errors = [ln for ln in log_text.splitlines() if ERROR_RE.match(ln)][:8]
        warnings = len(re.findall(r"Warning: (?:Citation|Reference) .*? undefined", log_text))
        built = outdir / f"{stem}.pdf"
        if ok and built.exists():
            shutil.copyfile(built, self.build_dir / f"{name}.pdf")
            kw = dict(state="ok", version=int(time.time() * 1000), errors=[], warnings=warnings, total=dt)
            if first:
                kw["seconds"] = dt
            self._set(name, **kw)
        else:
            if not errors:
                errors = out.strip().splitlines()[-8:]
            self._set(name, state="error", errors=errors, warnings=warnings, seconds=dt, total=dt)

    def _run(self, cmd: list[str]) -> tuple[int, str]:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, errors="replace", creationflags=flags)
        return proc.returncode, proc.stdout + proc.stderr

    def _preamble_key(self, name: str) -> str | None:
        main = (self.root / "main.tex").read_bytes()
        i = main.find(b"\\begin{document}")
        if i < 0:
            return None
        h = hashlib.sha1(main[:i])
        if self.layouts[name] != "main.tex":
            h.update((self.root / self.layouts[name]).read_bytes())
        for f in sorted(self.root.glob("*.cls")) + sorted(self.root.glob("*.sty")):
            h.update(f.name.encode())
            h.update(f.read_bytes())
        h.update(str(self.pdflatex).encode())
        return h.hexdigest()

    @staticmethod
    def _pages(log: Path) -> int | None:
        try:
            text = re.sub(r"\r?\n", "", log.read_text(encoding="utf-8", errors="replace"))  # TeX wraps long log lines
            m = re.search(r"Output written on .*?\((\d+) pages?", text)
        except OSError:
            return None
        return int(m.group(1)) if m else None

    def _maybe_prepare_fast(self, name: str, normal_seconds: float | None) -> None:
        if self.stopped:
            return
        key = self._preamble_key(name)
        if not key or self.fast.get(name, {}).get("key") == key or self.fast_failed.get(name) == key:
            return
        with self.lock:
            if name in self.fast_busy:
                return
            self.fast_busy.add(name)
        threading.Thread(target=self._prepare_fast, args=(name, key, normal_seconds), daemon=True).start()

    def _prepare_fast(self, name: str, key: str, normal_seconds: float | None) -> None:
        src = self.layouts[name]
        stem = Path(src).stem
        outdir = self.build_dir / stem
        fdir = outdir / "fast"
        chk = fdir / "check"
        try:
            chk.mkdir(parents=True, exist_ok=True)
            rel_f, rel_c = fdir.relative_to(self.root).as_posix(), chk.relative_to(self.root).as_posix()
            (fdir / "fmtdriver.tex").write_text(self.FAST_DRIVER.replace("JOBFILE", stem), encoding="utf-8")
            fmt_name = f"{stem}_fmt"
            rc, out = self._run([self.pdflatex, "-ini", "-interaction=nonstopmode", "-halt-on-error",
                                 f"-jobname={fmt_name}", f"-output-directory={rel_f}", "&pdflatex",
                                 f"{rel_f}/fmtdriver.tex"])
            fmt = fdir / f"{fmt_name}.fmt"
            if rc != 0 or not fmt.exists():
                raise RuntimeError("format build failed: " + " ".join(out.strip().splitlines()[-2:])[:200])
            ref_pages = self._pages(outdir / f"{stem}.log")
            for ext in (".aux", ".bbl", ".out"):
                if (outdir / f"{stem}{ext}").exists():
                    shutil.copyfile(outdir / f"{stem}{ext}", chk / f"{stem}{ext}")
            common = ["-interaction=nonstopmode", "-halt-on-error", "-file-line-error", "-synctex=1",
                      f"-output-directory={rel_c}", src]

            def timed(args: list[str]) -> tuple[float, int, int | None]:
                best, rc = float("inf"), 1
                for _ in range(2):  # best of two, both ways, under the same conditions
                    t0 = time.time()
                    rc, _out = self._run([self.pdflatex, *args, *common])
                    best = min(best, time.time() - t0)
                return best, rc, self._pages(chk / f"{stem}.log")

            t_normal, _, _ = timed([])
            tried = []
            for args in ([f"-fmt={rel_f}/{fmt_name}"], [f"-fmt={fmt.resolve().as_posix()}"],
                         [f"&{rel_f}/{fmt_name}"]):
                dt, rc, pages = timed(args)
                tried.append(f"{args[0].split('=')[0][:5]} rc={rc} pages={pages}/{ref_pages} {dt:.2f}s")
                if rc == 0 and pages and pages == ref_pages:
                    if dt > 0.9 * t_normal:
                        raise RuntimeError(f"not faster ({dt:.2f}s vs {t_normal:.2f}s)")
                    self.fast[name] = {"key": key, "args": args, "seconds": round(dt, 2), "normal": round(t_normal, 2)}
                    self._set(name, fast_note=f"on: {dt:.2f}s vs {t_normal:.2f}s per pass")
                    print(f"[{time.strftime('%H:%M:%S')}] {self.id} {name}: fast mode on ({dt:.2f}s vs {t_normal:.2f}s)", flush=True)
                    return
            raise RuntimeError("format not usable: " + "; ".join(tried))
        except Exception as e:  # never break the normal compile
            self.fast_failed[name] = key
            self.fast.pop(name, None)
            self._set(name, fast_note=str(e)[:300])
            print(f"[{time.strftime('%H:%M:%S')}] {self.id} {name}: fast mode off ({e})", flush=True)
        finally:
            with self.lock:
                self.fast_busy.discard(name)

    def build(self, name: str) -> None:
        src = self.layouts[name]
        stem = Path(src).stem
        outdir = self.build_dir / stem
        outdir.mkdir(parents=True, exist_ok=True)
        rel_out = outdir.relative_to(self.root).as_posix()
        self._set(name, state="building", phase="first", stale=False)
        t0 = time.time()
        if not (self.pdflatex or self.latexmk):
            self._set(name, state="error", errors=["LaTeX(pdflatex)가 이 컴퓨터에 없어 PDF를 만들 수 없어요. "
                                                   "MiKTeX, MacTeX 또는 TeX Live를 설치한 뒤 Studio를 다시 켜 주세요."],
                      seconds=0, total=0)
            return
        if not (self.pdflatex and self.bibtex):
            rc, out = self._run([self.latexmk, "-pdf", "-interaction=nonstopmode", "-halt-on-error",
                                 "-file-line-error", "-synctex=1", f"-outdir={rel_out}", src])
            self._finish(name, outdir, stem, rc == 0, out, t0, True)
            print(f"[{time.strftime('%H:%M:%S')}] {self.id} {name}: {self.status[name]['state']} (latexmk, {self.status[name]['total']}s)", flush=True)
            return
        normal = [self.pdflatex, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                  "-synctex=1", f"-output-directory={rel_out}", src]
        fast = self.fast.get(name)
        use_fast = bool(fast) and fast["key"] == self._preamble_key(name)
        latex = [self.pdflatex, *fast["args"], *normal[1:]] if use_fast else normal
        rc, out = self._run(latex)
        if use_fast and rc != 0:  # could be the format: redo this pass the normal way
            latex, use_fast = normal, False
            rc, out = self._run(latex)
        self._set(name, fast=use_fast)
        self._finish(name, outdir, stem, rc == 0, out, t0, True)
        first = self.status[name]["seconds"]
        passes = 1
        if rc == 0:
            key_file = outdir / "studio_bib.key"
            for _ in range(self.MAX_EXTRA_PASSES):
                if self.wake.is_set():      # a newer edit: stop here, the next build redoes this
                    with self.lock:
                        self.status[name]["stale"] = True
                    break
                key = self._bib_key(outdir, stem)
                old = key_file.read_text() if key_file.exists() else ""
                bbl = outdir / f"{stem}.bbl"
                log_text = (outdir / f"{stem}.log").read_text(encoding="utf-8", errors="replace")
                need_bib = key != old or not bbl.exists()
                if need_bib:
                    brc, bout = self._run([self.bibtex, f"{rel_out}/{stem}"])
                    if brc > 1:             # 0 = ok, 1 = warnings only
                        break
                    key_file.write_text(key)
                elif not self.RERUN_RE.search(log_text):
                    break
                self._set(name, state="building", phase="refs")
                rc, out = self._run(latex)
                passes += 1
                self._finish(name, outdir, stem, rc == 0, out, t0, False)
                if rc != 0:
                    break
        st = self.status[name]
        if st["state"] == "ok" and not use_fast:
            self._maybe_prepare_fast(name, first)
        print(f"[{time.strftime('%H:%M:%S')}] {self.id} {name}: {st['state']} ({'fast, ' if use_fast else ''}first PDF {first}s, "
              f"{passes} pass{'es' if passes > 1 else ''}, {st['total']}s)", flush=True)

    def build_loop(self) -> None:
        while True:
            self.wake.wait()
            self.wake.clear()
            if self.stopped:
                return
            self.last_snapshot = source_snapshot(self.root)
            with self.lock:
                name = self.active
                stale = self.status[name]["stale"]
            if stale:
                with self.busy:
                    self.build(name)
            self.unsnapped = True

    def _snapshot(self) -> None:
        try:
            snapshot(self.root)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"[{time.strftime('%H:%M:%S')}] {self.id}: history snapshot failed ({e})", flush=True)

    def stop(self, timeout: float = 30.0) -> bool:
        """End the loops and wait until no compile of this paper is running (True when idle)."""
        self.stopped = True
        self.wake.set()  # also cuts the extra passes of a running build short
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                fast_busy = bool(self.fast_busy)
            if not fast_busy and not self.busy.locked():
                return True
            time.sleep(0.1)
        return False

    def watch_loop(self, interval: float = 0.4) -> None:
        self.last_snapshot = source_snapshot(self.root)
        self.request()
        while True:
            # A paper no page is showing is still compiled when its files change, just checked less often.
            time.sleep(interval if time.time() - self.last_seen < IDLE_AFTER else 2.0)
            if self.stopped:
                return
            if not self.root.is_dir():  # folder renamed or removed while the server runs
                continue
            if self.unsnapped and time.time() - self.last_snapshot_at > SNAPSHOT_EVERY:
                # history: at most one snapshot per interval while the paper changes, and one after the last
                # change. In a thread of its own, so a compile never waits for git.
                self.unsnapped, self.last_snapshot_at = False, time.time()
                threading.Thread(target=self._snapshot, daemon=True).start()
            if source_snapshot(self.root) != self.last_snapshot:
                time.sleep(0.25)  # let writers finish
                self.last_snapshot = source_snapshot(self.root)
                self.request()

    # -- SyncTeX ------------------------------------------------------------
    def _synctex(self, args: list[str]) -> str:
        if not self.synctex:
            return ""
        return subprocess.run([self.synctex, *args], cwd=self.root, capture_output=True, text=True,
                              errors="replace", timeout=15).stdout

    def _built_pdf(self, layout: str) -> Path:
        stem = Path(self.layouts[layout]).stem
        return self.build_dir / stem / f"{stem}.pdf"

    def forward(self, layout: str, rel: str, line: int) -> dict | None:
        out = self._synctex(["view", "-i", f"{line}:0:{(self.root / rel).as_posix()}", "-o", str(self._built_pdf(layout))])
        rec: dict[str, float] = {}
        for ln in out.splitlines():
            k, _, v = ln.partition(":")
            if k in {"Page", "x", "y", "h", "v", "W", "H"} and k not in rec:
                try:
                    rec[k] = float(v)
                except ValueError:
                    pass
        return rec if "Page" in rec else None

    def inverse(self, layout: str, page: int, x: float, y: float) -> dict | None:
        out = self._synctex(["edit", "-o", f"{page}:{x:.2f}:{y:.2f}:{self._built_pdf(layout)}"])
        info = {}
        for ln in out.splitlines():
            k, _, v = ln.partition(":")
            if k in {"Input", "Line"} and k not in info:
                info[k] = v.strip()
        if "Input" not in info:
            return None
        try:
            rel = Path(info["Input"]).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return None
        if not safe_path(self.root, rel):
            return None
        return {"file": rel, "line": int(info.get("Line", "1") or 1)}


def find_soffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for c in (r"%ProgramFiles%\LibreOffice\program\soffice.exe", r"%ProgramFiles(x86)%\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        p = Path(os.path.expandvars(c))
        if p.exists():
            return str(p)
    return None


def has_word() -> bool:
    """Is Microsoft Word installed (Windows: its COM class is registered)?"""
    if os.name != "nt":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"))
        return True
    except OSError:
        return False


# Word, driven through COM from PowerShell (no Python package needed). A Word that is already open with
# documents of the person is left open; one started here is closed again.
WORD_TO_PDF = r"""
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject Word.Application
$fresh = $w.Documents.Count -eq 0
if ($fresh) { $w.Visible = $false }
$w.DisplayAlerts = 0
try {
  $d = $w.Documents.Open($env:STUDIO_DOCX, $false, $true, $false)
  try { $d.ExportAsFixedFormat($env:STUDIO_PDF, 17) } finally { $d.Close(0) }
} finally {
  if ($fresh) { $w.Quit() }
}
"""


class DocxBuilder(Builder):
    """A Word paper: main.docx is turned into a PDF by Word (Windows) or LibreOffice, whichever is there.
    The copy in build/ is converted, so a main.docx that is open in Word is not touched."""

    MAIN = "main.docx"
    FORMAT = "docx"
    _converter: tuple[str, str | None] | None = None

    def find_layouts(self) -> dict[str, str]:
        return {"manuscript": "main.docx"}

    @classmethod
    def converter(cls) -> tuple[str, str | None]:
        if cls._converter is None:
            if has_word():
                cls._converter = ("word", shutil.which("powershell") or "powershell")
            else:
                soffice = find_soffice()
                cls._converter = ("libreoffice", soffice) if soffice else ("none", None)
        return cls._converter

    def build(self, name: str) -> None:
        outdir = self.build_dir / "main"
        outdir.mkdir(parents=True, exist_ok=True)
        self._set(name, state="building", phase="first", stale=False)
        t0 = time.time()
        kind, exe = self.converter()
        src, pdf = outdir / "main.docx", outdir / "main.pdf"
        errors: list[str] = []
        try:
            shutil.copyfile(self.root / "main.docx", src)
            if pdf.exists():
                pdf.unlink()
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            if kind == "word":
                env = dict(os.environ, STUDIO_DOCX=str(src.resolve()), STUDIO_PDF=str(pdf.resolve()))
                proc = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", WORD_TO_PDF], env=env,
                                      capture_output=True, text=True, errors="replace", timeout=180, creationflags=flags)
            elif kind == "libreoffice":
                profile = (self.build_dir / "lo_profile").resolve().as_uri()  # its own profile: works while LibreOffice is open
                proc = subprocess.run([exe, "--headless", "--norestore", f"-env:UserInstallation={profile}", "--convert-to", "pdf",
                                       "--outdir", str(outdir), str(src)], capture_output=True, text=True, errors="replace",
                                      timeout=180, creationflags=flags)
            else:
                proc = None
                errors = ["PDF 미리보기를 만들려면 Microsoft Word(Windows) 또는 LibreOffice가 필요해요. "
                          "편집과 저장은 그대로 할 수 있어요. LibreOffice: https://www.libreoffice.org/"]
            if proc is not None and (proc.returncode != 0 or not pdf.exists()):
                errors = [ln for ln in (proc.stdout + proc.stderr).strip().splitlines() if ln.strip()][-6:] or \
                         [f"{'Word' if kind == 'word' else 'LibreOffice'}가 PDF를 만들지 못했어요 (코드 {proc.returncode})"]
        except subprocess.TimeoutExpired:
            errors = ["PDF 변환이 3분 안에 끝나지 않았어요. Word나 LibreOffice에 열린 대화상자가 있는지 확인해 주세요."]
        except OSError as e:
            errors = [f"PDF 변환을 시작하지 못했어요: {e}"]
        dt = round(time.time() - t0, 1)
        if not errors and pdf.exists():
            shutil.copyfile(pdf, self.build_dir / f"{name}.pdf")
            self._set(name, state="ok", version=int(time.time() * 1000), errors=[], warnings=0, seconds=dt, total=dt)
        else:
            self._set(name, state="error", errors=errors, warnings=0, seconds=dt, total=dt)
        print(f"[{time.strftime('%H:%M:%S')}] {self.id}: {self.status[name]['state']} ({kind}, {dt}s)", flush=True)

    def forward(self, layout: str, rel: str, line: int) -> dict | None:
        return None

    def inverse(self, layout: str, page: int, x: float, y: float) -> dict | None:
        return None


DOCX_START = [("Title", "Title of the Paper"), ("", "Author One, Author Two"), ("Heading1", "Abstract"),
              ("", "Write the abstract here."), ("Heading1", "Introduction"), ("", "Write the text here.")]


class Papers:
    """The papers of the workspace: every folder next to studio/ that holds main.tex or main.docx."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.builders: dict[str, Builder] = {}
        self.titles: dict[str, tuple[float, str]] = {}
        self.renaming: set[str] = set()

    @staticmethod
    def roots() -> dict[str, Path]:
        out: dict[str, Path] = {}
        try:
            children = sorted(WORKSPACE.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return out
        for d in children:
            if d.name.startswith((".", "_")) or d == STUDIO:
                continue
            if main_of(d):
                out[d.name] = d
        return out

    def list(self) -> list[dict]:
        out = []
        for name, root in self.roots().items():
            main = root / (main_of(root) or "main.tex")
            try:
                mtime = main.stat().st_mtime
            except OSError:
                continue
            hit = self.titles.get(name)
            if not hit or hit[0] != mtime:
                hit = self.titles[name] = (mtime, docx_title(main) if is_docx(main) else tex_title(main),
                                           "" if is_docx(main) else tex_class(main))
            out.append({"id": name, "title": hit[1], "mtime": mtime, "format": "docx" if is_docx(main) else "tex",
                        "cls": hit[2]})
        return out

    def get(self, pid: str) -> Builder | None:
        """The Builder of a paper, started the first time the paper is asked for."""
        with self.lock:
            if pid in self.renaming:
                return None
            b = self.builders.get(pid)
            if b is not None:
                return b if (b.root / b.MAIN).is_file() else None
            root = self.roots().get(pid)  # looked up in the folder listing, so pid cannot point elsewhere
            if root is None:
                return None
            b = self.builders[pid] = (DocxBuilder if main_of(root) == "main.docx" else Builder)(root)
        threading.Thread(target=b.build_loop, daemon=True).start()
        threading.Thread(target=b.watch_loop, daemon=True).start()
        print(f"[{time.strftime('%H:%M:%S')}] {pid}: opened ({root})", flush=True)
        return b

    def rename(self, pid: str, name: str) -> None:
        """Rename the folder of a paper. Its compiles are stopped first, so nothing holds the folder."""
        if not PAPER_NAME_RE.fullmatch(name) or name.lower() == STUDIO.name.lower():
            raise ValueError("폴더 이름은 영문·숫자로 시작하고 끝나야 하며, 영문·숫자와 . _ - 만 쓸 수 있어요 (64자 이하)")
        root = self.roots().get(pid)
        if root is None:
            raise ValueError("이 논문 폴더를 찾을 수 없어요")
        dest = WORKSPACE / name
        if name == pid:
            return
        if dest.exists() and name.lower() != pid.lower():  # a change of letter case only is fine
            raise FileExistsError(name)
        with self.lock:
            if pid in self.renaming:
                raise ValueError("이미 이름을 바꾸는 중이에요")
            self.renaming.add(pid)
            b = self.builders.pop(pid, None)
        try:
            if b is not None and not b.stop():
                raise ValueError("컴파일이 끝나지 않아 이름을 바꾸지 못했어요. 잠시 뒤 다시 해 주세요")
            try:
                os.rename(root, dest)
            except OSError as e:
                raise ValueError(f"폴더를 다른 프로그램이 쓰고 있어 이름을 바꾸지 못했어요 ({e.strerror or e})") from e
            self.titles.pop(pid, None)
            try:  # the history follows the paper
                os.rename(HISTORY / (pid + ".git"), HISTORY / (name + ".git"))
            except OSError:
                pass
            try:
                os.rename(HISTORY / (pid + ".edits.jsonl"), HISTORY / (name + ".edits.jsonl"))
            except OSError:
                pass
        finally:
            with self.lock:
                self.renaming.discard(pid)

    @staticmethod
    def create(name: str, kind: str = "paper", journal: str = "", author: str = "", title: str = "") -> list[str]:
        """Make <workspace>/<name>/. kind "paper": a LaTeX paper in the format of `journal` (a plain article
        when no journal is given); "cv": a LaTeX CV; "doc": a plain LaTeX document; "docx": a Word file.
        Returns notes for the author."""
        if not PAPER_NAME_RE.fullmatch(name) or name.lower() == STUDIO.name.lower():
            raise ValueError("폴더 이름은 영문·숫자로 시작하고 끝나야 하며, 영문·숫자와 . _ - 만 쓸 수 있어요 (64자 이하)")
        if kind == "paper" and not journal:
            kind = "doc"
        if kind not in ("paper", "cv", "doc", "docx"):
            raise ValueError("만들 수 없는 종류예요: %s" % kind)
        if kind != "docx" and not TEMPLATE.is_dir():
            raise ValueError("새 문서 템플릿(studio/template)이 없어요")
        if kind == "paper" and journal not in journals.RENDER:
            raise ValueError("지원하지 않는 저널이에요: %s" % journal)
        if kind == "paper" and not journals.ready(journal):
            raise ValueError("이 저널의 템플릿을 아직 받지 않았어요")
        dest = WORKSPACE / name
        if dest.exists():
            raise FileExistsError(name)
        try:
            if kind == "docx":
                dest.mkdir()
                start = list(DOCX_START)
                if title.strip():
                    start[0] = ("Title", title.strip())
                if author.strip():
                    start[1] = ("", author.strip())
                (dest / "main.docx").write_bytes(docx_text.new_document(start))
            else:
                shutil.copytree(TEMPLATE, dest)
        except OSError as e:
            raise ValueError(f"폴더를 만들 수 없어요: {e}") from e
        try:
            if kind == "paper":
                return journals.new_paper(dest, journal, author)
            if kind in ("cv", "doc"):
                journals.new_plain(dest, kind, author, title)
        except (OSError, ValueError) as e:
            shutil.rmtree(dest, ignore_errors=True)
            raise ValueError(f"만들지 못했어요: {e}") from e
        return []


def read_profile() -> dict:
    try:
        data = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# History: automatic snapshots in a git repository per paper
# ---------------------------------------------------------------------------

def read_version() -> str:
    try:
        return (STUDIO.parent / "VERSION").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


VERSION = read_version()
LATEST: dict = {"version": None}   # a newer released version, once the check below has found one


def version_key(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def update_check() -> None:
    """Once a day, read the VERSION file of the published repository; the page then says when a newer one is out.
    Nothing is sent but the request itself. STUDIO_UPDATE_URL=off turns this off."""
    import urllib.request
    while UPDATE_URL.startswith("https://"):
        try:
            with urllib.request.urlopen(UPDATE_URL, timeout=8) as r:
                latest = r.read(40).decode("ascii", "replace").strip()
            LATEST["version"] = latest if re.fullmatch(r"\d+(\.\d+){1,2}", latest) and version_key(latest) > version_key(VERSION) else None
        except Exception:
            pass
        time.sleep(24 * 3600)


def find_tool(name: str, *windows_dirs: str) -> str | None:
    found = shutil.which(name)
    if found or os.name != "nt":
        return found
    for d in windows_dirs:
        exe = Path(os.path.expandvars(d)) / f"{name}.exe"
        if exe.exists():
            return str(exe)
    return None


GIT = find_tool("git", r"%ProgramFiles%\Git\cmd", r"%ProgramFiles(x86)%\Git\cmd", r"%LocalAppData%\Programs\Git\cmd")
_history_lock = threading.Lock()


def history_git(root: Path, *args: str) -> tuple[int, str]:
    """Run git on the snapshot repository of the paper in `root` (not on the paper's own repository)."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    cmd = [GIT, f"--git-dir={HISTORY / (root.name + '.git')}", f"--work-tree={root}", "-c", "user.name=Studio",
           "-c", "user.email=studio@localhost", "-c", "core.autocrlf=false", "-c", "core.quotepath=false",
           "-c", "core.safecrlf=false", "-c", "gc.auto=200", *args]
    proc = subprocess.run(cmd, cwd=STUDIO, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=120, creationflags=flags)
    return proc.returncode, proc.stdout + proc.stderr


def snapshot(root: Path, note: str = "") -> bool:
    """Commit the current files of a paper to its snapshot repository. True when something had changed."""
    if not GIT:
        return False
    with _history_lock:
        gitdir = HISTORY / (root.name + ".git")
        if not (gitdir / "HEAD").exists():
            HISTORY.mkdir(exist_ok=True)
            if history_git(root, "init", "-q")[0] != 0:
                return False
            (gitdir / "info").mkdir(exist_ok=True)
            (gitdir / "info" / "exclude").write_text("build/\n__pycache__/\n*.synctex.gz\n~$*\n", encoding="utf-8")
        exclude = gitdir / "info" / "exclude"
        try:  # repositories made by earlier versions: Word's lock files are not part of the paper either
            if "~$*" not in exclude.read_text(encoding="utf-8").split():
                with open(exclude, "a", encoding="utf-8") as fh:
                    fh.write("~$*\n")
        except OSError:
            pass
        history_git(root, "add", "-A", ".")
        if history_git(root, "diff", "--cached", "--quiet")[0] == 0:
            return False
        rc, out = history_git(root, "commit", "-q", "-m", note or "자동 저장")
        if rc != 0:
            print(f"[{time.strftime('%H:%M:%S')}] {root.name}: snapshot failed ({out.strip()[-200:]})", flush=True)
        return rc == 0


def history_list(root: Path, limit: int = 240) -> list[dict]:
    if not GIT or not (HISTORY / (root.name + ".git") / "HEAD").exists():
        return []
    rc, out = history_git(root, "log", f"-{limit}", "--format=@%H%x09%ct%x09%s", "--name-only")
    items: list[dict] = []
    for line in out.splitlines() if rc == 0 else []:
        if line.startswith("@"):
            h, ct, note = (line[1:].split("\t", 2) + ["", ""])[:3]
            items.append({"id": h, "time": int(ct or 0), "note": note, "files": []})
        elif line.strip() and items:
            items[-1]["files"].append(line.strip())
    return items


def history_restore(root: Path, commit: str) -> None:
    """Bring the files of a snapshot back. The current state is committed first, so this can be undone."""
    if not GIT or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("unknown snapshot")
    if history_git(root, "cat-file", "-e", f"{commit}^{{commit}}")[0] != 0:
        raise ValueError("unknown snapshot")
    snapshot(root, "되돌리기 전 상태")
    with _history_lock:
        rc, out = history_git(root, "checkout", commit, "--", ".")
    if rc != 0:
        raise ValueError(out.strip()[-300:] or "git checkout failed")
    snapshot(root, f"{time.strftime('%m-%d %H:%M', time.localtime(int(history_git(root, 'show', '-s', '--format=%ct', commit)[1].strip() or 0)))} 상태로 되돌림")


def process_is(pid: int, name: str) -> bool:
    """Is process `pid` running, and is it the program `name`?"""
    try:
        if os.name == "nt":
            cmd, flags = ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], subprocess.CREATE_NO_WINDOW
        else:
            cmd, flags = ["ps", "-p", str(pid), "-o", "args="], 0
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=10, creationflags=flags).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return name in out.lower()


class Tunnel:
    """A Cloudflare quick tunnel to this server, so a share link also works outside the local network.
    Needs the `cloudflared` program (on PATH, or next to studio.py). A quick tunnel gets a new address each
    time it starts, so the tunnel is left running when the server restarts itself (studio.py changed) and is
    taken over again by the new server: links that were given out keep working. It is stopped when sharing
    ends or the server is closed."""

    URL_RE = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")
    STATE = STUDIO / ".tunnel.json"   # {pid, port, host} of the running tunnel
    LOG = STUDIO / ".tunnel.log"      # its output (a file, not a pipe: it must outlive this process)

    def __init__(self, port: int) -> None:
        self.port = port
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self.host: str | None = None
        self._checked = 0.0
        self._alive = False
        try:  # a tunnel left by the server that ran before
            old = json.loads(self.STATE.read_text(encoding="utf-8"))
            pid = int(old.get("pid") or 0)
            if pid and process_is(pid, "cloudflared"):
                if old.get("port") == port and old.get("host"):
                    self.pid, self.host, self._alive, self._checked = pid, str(old["host"]), True, time.time()
                    print(f"[{time.strftime('%H:%M:%S')}] sharing: kept the tunnel https://{self.host}/", flush=True)
                else:
                    self._kill(pid)
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    @staticmethod
    def program() -> str | None:
        local = STUDIO / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
        return str(local) if local.exists() else find_tool("cloudflared", r"%ProgramFiles(x86)%\cloudflared", r"%ProgramFiles%\cloudflared")

    @staticmethod
    def _kill(pid: int) -> None:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    @property
    def alive(self) -> bool:
        if self.pid is None:
            return False
        if self.proc is not None:
            return self.proc.poll() is None
        if time.time() - self._checked > 20:  # a tunnel taken over from an earlier server: look now and then
            self._checked, self._alive = time.time(), process_is(self.pid, "cloudflared")
            if not self._alive:
                self.pid = self.host = None
        return self._alive

    @property
    def state(self) -> str:
        if self.alive:
            return "ready" if self.host else "starting"
        return "off" if self.program() else "missing"

    def _save(self) -> None:
        try:
            atomic_write(self.STATE, json.dumps({"pid": self.pid, "port": self.port, "host": self.host}).encode())
        except OSError:
            pass

    def start(self) -> None:
        exe = self.program()
        if not exe or self.alive:
            return
        self.host = None
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            with open(self.LOG, "wb") as log:
                self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                                             stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            print(f"[{time.strftime('%H:%M:%S')}] sharing: cloudflared did not start ({e})", flush=True)
            self.proc = self.pid = None
            return
        self.pid = self.proc.pid
        self._save()
        threading.Thread(target=self._find_address, args=(self.proc,), daemon=True).start()

    def _find_address(self, proc: subprocess.Popen) -> None:
        deadline = time.time() + 90
        while time.time() < deadline and proc is self.proc and proc.poll() is None:
            try:
                m = self.URL_RE.search(self.LOG.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                m = None
            if m:
                self.host = m.group(1)
                self._save()
                print(f"[{time.strftime('%H:%M:%S')}] sharing: also reachable from outside at https://{self.host}/", flush=True)
                return
            time.sleep(0.5)

    def stop(self) -> None:
        proc, pid = self.proc, self.pid
        self.proc = self.pid = self.host = None
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        elif pid:
            self._kill(pid)
        try:
            self.STATE.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Sharing and live editing
# ---------------------------------------------------------------------------
# A shared paper is edited by several pages at once. For each open file the server keeps the
# current text and a revision number. A page sends one edit at a time as a splice
# {pos, del, ins} made on revision `rev`; the server applies it only if `rev` is current and
# tells the others, otherwise it answers "nack" and the page, which by then has received the
# edits it missed, adjusts its own edit to them and sends it again. Positions count UTF-16
# code units, as the editor in the page does.

PEER_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#9c36b5", "#c2255c", "#0c8599", "#e8590c", "#5f3dc4"]


def lan_address() -> str | None:
    """This computer's address on the local network (None when there is no network)."""
    ip = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packet is sent: this only picks the outgoing interface
            ip = s.getsockname()[0]
    except OSError:
        pass
    if not ip or ip.startswith("127."):
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            return None
    return None if ip.startswith("127.") else ip


def normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def u16len(text: str) -> int:
    return len(text) if text.isascii() else len(text.encode("utf-16-le", "surrogatepass")) // 2


def splice16(text: str, pos: int, dele: int, ins: str) -> str:
    """Replace `dele` UTF-16 units at `pos` with `ins`."""
    if text.isascii():
        if pos + dele > len(text):
            raise ValueError("splice out of range")
        return text[:pos] + ins + text[pos + dele:]
    raw = text.encode("utf-16-le", "surrogatepass")
    if (pos + dele) * 2 > len(raw):
        raise ValueError("splice out of range")
    return (raw[:pos * 2] + ins.encode("utf-16-le", "surrogatepass") + raw[(pos + dele) * 2:]).decode("utf-16-le", "surrogatepass")


def cut16(text: str, a: int, b: int) -> str:
    """text[a:b] with a, b in UTF-16 units."""
    if text.isascii():
        return text[a:b]
    return text.encode("utf-16-le", "surrogatepass")[a * 2:b * 2].decode("utf-16-le", "surrogatepass")


class EditRun:
    """Consecutive edits of one person at one place of a file, merged into "this text became that text"."""

    def __init__(self, name: str, path: str, pos: int) -> None:
        self.name, self.path = name, path
        self.start = pos           # where the changed stretch begins in the current text (UTF-16 units)
        self.removed = ""          # what stood there before
        self.added = ""            # what stands there now
        self.t0 = self.t1 = time.time()

    @property
    def end(self) -> int:
        return self.start + u16len(self.added)

    def touches(self, pos: int, dele: int) -> bool:
        return pos <= self.end and pos + dele >= self.start

    def take(self, text: str, pos: int, dele: int, ins: str) -> None:
        """Merge an edit of the same person; `text` is the file just before the edit."""
        s, e = self.start, self.end
        before = cut16(text, pos, min(pos + dele, s)) if pos < s else ""                    # removed left of the stretch
        after = cut16(text, max(pos, e), pos + dele) if pos + dele > e else ""             # removed right of it
        a, b = max(pos, s) - s, max(min(pos + dele, e), max(pos, s)) - s                    # removed inside it
        self.added = splice16(self.added, a, b - a, ins)
        self.removed = before + self.removed + after
        self.start = min(s, pos)
        self.t1 = time.time()

    def shift(self, pos: int, dele: int, ins: str) -> bool:
        """Someone else edited the file. False when that edit runs into this stretch (the run then ends)."""
        if pos + dele <= self.start and not (pos == self.start and dele == 0 and self.start == self.end):
            self.start += u16len(ins) - dele
            return True
        return pos >= self.end and not (pos == self.end and dele == 0)


def diff16(old: str, new: str) -> tuple[int, int, str]:
    """The one splice that turns `old` into `new`."""
    a = len(os.path.commonprefix([old, new]))
    m = min(len(old), len(new)) - a
    b = len(os.path.commonprefix([old[::-1][:m], new[::-1][:m]]))
    return u16len(old[:a]), u16len(old[a:len(old) - b]), new[a:len(new) - b]


class Shares:
    """Which papers are shared, and the secrets of their share links: one link lets a guest edit,
    the other only read. Kept across restarts."""

    ROLES = ("edit", "view")

    def __init__(self) -> None:
        self.tokens: dict[str, dict[str, str]] = {}
        try:
            data = json.loads(SHARES_FILE.read_text(encoding="utf-8"))
            for pid, v in data.items():
                if isinstance(v, str):  # written by a version that had one (edit) link per paper
                    v = {"edit": v}
                self.tokens[str(pid)] = {r: str(v.get(r) or secrets.token_urlsafe(18)) for r in self.ROLES}
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self) -> None:
        atomic_write(SHARES_FILE, json.dumps(self.tokens, indent=1).encode())

    def role(self, pid: str, token: str) -> str | None:
        """What the holder of this secret may do with the paper: "edit", "view", or None."""
        have = self.tokens.get(pid)
        if not have or not token:
            return None
        for r in self.ROLES:
            if hmac.compare_digest(have[r].encode(), token.encode()):
                return r
        return None

    def start(self, pid: str) -> None:
        if pid not in self.tokens:
            self.tokens[pid] = {r: secrets.token_urlsafe(18) for r in self.ROLES}
            self._save()

    def stop(self, pid: str) -> None:
        if self.tokens.pop(pid, None) is not None:
            self._save()


class LiveDoc:
    """One file of a shared paper while pages have it open."""

    def __init__(self, file: Path) -> None:
        self.file = file
        text, self.disk_hash = read_doc(file)        # disk_hash: the file as this server last read or wrote it
        self.saved = normalize(text)
        self.text = self.saved
        self.rev = 0
        self.clients: set = set()
        self.conflict: str | None = None             # disk hash already reported as a conflict
        self.runs: dict[str, EditRun] = {}           # who is changing what right now, by name

    @property
    def dirty(self) -> bool:
        return self.text != self.saved


class Room:
    """The pages that have one shared paper open."""

    def __init__(self) -> None:
        self.sessions: set = set()
        self.docs: dict[str, LiveDoc] = {}
        self.lock = asyncio.Lock()                   # one message at a time, so everyone sees edits in the same order


class Session:
    def __init__(self, ws, sid: int, role: str) -> None:
        self.ws, self.id, self.role = ws, sid, role  # role: "host" (this computer), "edit" or "view" (guests)
        self.guest = role != "host"
        self.name = "Guest" if self.guest else "Host"
        self.color = PEER_COLORS[(sid - 1) % len(PEER_COLORS)]
        self.path: str | None = None
        self.pos = 0


# ---------------------------------------------------------------------------
# HTTP app
# ---------------------------------------------------------------------------

def build_app(papers: Papers, port: int) -> web.Application:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    shares = Shares()
    rooms: dict[str, Room] = {}
    lan: dict = {"ip": None, "site": None}   # the extra listener that exists while a paper is shared
    ctx: dict = {"runner": None}
    ids = itertools.count(1)
    tunnel = Tunnel(port)
    ON_STOP.append(tunnel.stop)
    GUEST_BLOCKED = {"/api/papers/rename", "/api/run-script", "/api/share", "/api/history", "/api/history/restore",
                     "/api/open-main", "/api/journals", "/api/journals/fetch",
                     "/api/journals/upload", "/api/profile"}
    PROXY_HEADERS = ("Cf-Ray", "Cf-Connecting-Ip", "X-Forwarded-For")

    def lan_host() -> str | None:
        return f"{lan['ip']}:{port}" if lan["site"] else None

    def share_info(pid: str, guest: bool = False) -> dict:
        """For the page of the host: the links of a shared paper (network and tunnel, edit and read-only)."""
        tokens = shares.tokens.get(pid)
        if guest or not tokens:
            return {"on": bool(tokens), "links": None, "tunnel": None}
        links = lambda base: {r: f"{base}/?paper={quote(pid)}&share={tokens[r]}" for r in Shares.ROLES}
        return {"on": True, "tunnel": tunnel.state,
                "links": {"lan": links(f"http://{lan_host()}") if lan["site"] else None,
                          "public": links(f"https://{tunnel.host}") if tunnel.host else None}}

    async def lan_up() -> bool:
        if lan["site"]:
            return True
        ip = lan_address()
        if not ip or ctx["runner"] is None:
            return False
        site = web.TCPSite(ctx["runner"], ip, port)
        try:
            await site.start()
        except OSError as e:
            print(f"[{time.strftime('%H:%M:%S')}] sharing: cannot listen on {ip}:{port} ({e})", flush=True)
            return False
        lan.update(ip=ip, site=site)
        print(f"[{time.strftime('%H:%M:%S')}] sharing: listening on http://{ip}:{port}/ for share links", flush=True)
        return True

    async def lan_down() -> None:
        site, lan["site"] = lan["site"], None
        if site:
            await site.stop()
            print(f"[{time.strftime('%H:%M:%S')}] sharing: off", flush=True)

    def origin_ok(origin: str | None) -> bool:
        return origin in origins or (bool(lan["site"]) and origin == f"http://{lan_host()}") or (
            bool(tunnel.host) and origin == f"https://{tunnel.host}")

    @web.middleware
    async def guard(request: web.Request, handler):
        # A page on this computer, or a guest who came through a share link on the network address.
        here = request.remote in {"127.0.0.1", "::1"}
        proxied = any(h in request.headers for h in PROXY_HEADERS)
        if here and request.host in hosts and not proxied:  # the Host check stops DNS rebinding
            guest = False
        elif lan["site"] and request.host == lan_host():
            guest = True
        elif here and tunnel.host and request.host == tunnel.host:  # came in through the tunnel
            guest = True
        else:
            raise web.HTTPForbidden()
        if guest:
            path = request.path
            if not (request.method in {"GET", "HEAD"} and (path == "/" or path.startswith("/assets/"))):
                # everything but the page itself needs the secret of the paper it asks for
                if path in GUEST_BLOCKED or (path == "/api/papers" and request.method != "GET"):
                    raise web.HTTPForbidden()
                pid = request.query.get("paper") or request.match_info.get("paper", "")
                role = shares.role(pid, request.query.get("share", ""))
                if not role or (role == "view" and request.method not in {"GET", "HEAD"}):  # a reader changes nothing
                    raise web.HTTPForbidden()
                request["guest"] = role
            else:
                request["guest"] = "page"
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("Origin")
            if origin is not None and not origin_ok(origin):
                raise web.HTTPForbidden()
            if request.headers.get("X-Paper-Editor") != "1":
                raise web.HTTPForbidden()
        resp = await handler(request)
        resp.headers.setdefault("Cache-Control", "no-store")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        return resp

    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD + 1024)
    r = app.router

    def paper(request: web.Request) -> Builder:
        """The paper a request is about: ?paper=<folder name> (or the {paper} part of the URL)."""
        b = papers.get(request.query.get("paper") or request.match_info.get("paper", ""))
        if b is None:
            raise web.HTTPNotFound(text="unknown paper")
        return b

    async def index(_):
        return web.FileResponse(UI / "index.html")

    async def list_papers(request):
        found = await asyncio.to_thread(papers.list)
        if request.get("guest"):  # a guest sees only the paper of the share link
            pid = request.query.get("paper", "")
            return web.json_response({"papers": [dict(x, shared=True) for x in found if x["id"] == pid],
                                      "guest": request["guest"]})
        return web.json_response({"papers": [dict(x, shared=x["id"] in shares.tokens) for x in found],
                                  "workspace": str(WORKSPACE)})

    async def new_paper(request):
        body = await request.json()
        name = str(body.get("name", "")).strip()
        kind = str(body.get("kind") or ("docx" if body.get("format") == "docx" else "paper"))
        prof = read_profile()
        journal = str(body.get("journal") if "journal" in body else prof.get("journal", "")) if kind == "paper" else ""
        author = str(body.get("author") or prof.get("name", ""))[:120]
        title = str(body.get("title") or "")[:200]
        try:
            notes = await asyncio.to_thread(papers.create, name, kind, journal, author, title)
        except FileExistsError:
            return web.json_response({"error": "같은 이름의 폴더가 이미 있어요"}, status=409)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        print(f"[{time.strftime('%H:%M:%S')}] {name}: created ({kind}{', ' + journal if journal else ''})", flush=True)
        return web.json_response({"id": name, "notes": notes})

    async def get_profile(request):
        return web.json_response({"profile": read_profile() or None})

    async def set_profile(request):
        body = await request.json()
        prof = {k: str(body.get(k) or "").strip()[:200] for k in ("name", "journal", "task", "other")}
        if prof["journal"] and prof["journal"] not in journals.JOURNALS:
            return web.json_response({"error": "지원하지 않는 저널이에요"}, status=400)
        prof["skipped"] = bool(body.get("skipped"))
        await asyncio.to_thread(atomic_write, PROFILE_FILE, json.dumps(prof, ensure_ascii=False, indent=1).encode())
        return web.json_response({"profile": prof})

    async def list_journals(request):
        return web.json_response({"journals": await asyncio.to_thread(journals.journal_list)})

    async def fetch_journal(request):
        body = await request.json()
        jid = str(body.get("journal", ""))
        if jid not in journals.JOURNALS:
            return web.json_response({"error": "지원하지 않는 저널이에요"}, status=400)
        try:
            await asyncio.to_thread(journals.fetch, jid)
        except ValueError as e:
            j = journals.JOURNALS[jid]
            return web.json_response({"error": str(e), "page": j.get("page", ""), "upload": True}, status=502)
        print(f"[{time.strftime('%H:%M:%S')}] journal files: {jid} downloaded", flush=True)
        return web.json_response({"ok": True})

    async def upload_journal(request):
        jid = request.query.get("journal", "")
        if jid not in journals.JOURNALS:
            return web.json_response({"error": "지원하지 않는 저널이에요"}, status=400)
        data = await request.read()
        try:
            await asyncio.to_thread(journals.install_zip, jid, data, "uploaded: " + request.query.get("name", "")[:120])
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        print(f"[{time.strftime('%H:%M:%S')}] journal files: {jid} uploaded", flush=True)
        return web.json_response({"ok": True})

    async def rename_paper(request):
        body = await request.json()
        pid, name = str(body.get("paper", "")), str(body.get("name", "")).strip()
        if pid in shares.tokens:
            return web.json_response({"error": "공유 중인 논문은 이름을 바꿀 수 없어요. 공유를 끝낸 뒤 바꿔 주세요"}, status=400)
        try:
            await asyncio.to_thread(papers.rename, pid, name)
        except FileExistsError:
            return web.json_response({"error": "같은 이름의 폴더가 이미 있어요"}, status=409)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        print(f"[{time.strftime('%H:%M:%S')}] {pid}: renamed to {name}", flush=True)
        return web.json_response({"id": name})

    async def status(request):
        b = paper(request)
        b.view(request.query.get("layout", ""))
        tree = await asyncio.to_thread(walk_tree, b.root)
        ver = digest(json.dumps([(e["path"], e.get("mtime"), e.get("size")) for e in tree]).encode())
        hashes = await asyncio.to_thread(text_hashes, b.root, tree)
        guest = bool(request.get("guest"))
        return web.json_response({"paper": b.id, "main": b.MAIN, "format": b.FORMAT, "layouts": list(b.layouts), "status": b.snapshot(),
                                  "treeVersion": ver, "hashes": hashes, "ui": ui_version(), "nav": b.nav,
                                  "guest": guest, "share": share_info(b.id, guest), "history": bool(GIT) and not guest,
                                  "version": VERSION, "latest": None if guest else LATEST["version"]})

    async def tree(request):
        entries = await asyncio.to_thread(walk_tree, paper(request).root)
        if request.get("guest"):
            for e in entries:
                if e["type"] == "file" and is_script(e["path"]):
                    e["editable"] = False
        return web.json_response({"entries": entries})

    async def get_file(request):
        rel = request.query.get("path", "")
        p = safe_path(paper(request).root, rel)
        if not p or not p.is_file() or kind_of(p) != "text":
            raise web.HTTPNotFound()
        size = p.stat().st_size
        if size > (MAX_UPLOAD if is_docx(p) else MAX_TEXT):
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_TEXT, actual_size=size)
        try:
            text, h = await asyncio.to_thread(read_doc, p)
        except docx_text.DocxError as e:
            return web.json_response({"error": str(e)}, status=422)
        return web.json_response({"path": rel, "text": text, "hash": h, "editable": editable(rel)})

    async def put_file(request):
        body = await request.json()
        rel, text, base = body.get("path", ""), body.get("text"), body.get("base")
        create = bool(body.get("create"))
        p = safe_path(paper(request).root, rel)
        if not p or not editable(rel) or not isinstance(text, str) or (request.get("guest") and is_script(rel)):
            return web.json_response({"error": "not editable"}, status=403)
        if len(text) > MAX_TEXT:
            return web.json_response({"error": "too large"}, status=413)
        if create:
            if p.exists():
                return web.json_response({"error": "exists"}, status=409)
        else:
            if not p.is_file():
                return web.json_response({"error": "missing"}, status=404)
            current = p.read_bytes()
            if base is not None and digest(current) != base:
                try:
                    disk_text, h = await asyncio.to_thread(read_doc, p)
                except docx_text.DocxError as e:
                    return web.json_response({"error": str(e)}, status=422)
                return web.json_response({"error": "changed on disk", "hash": h, "text": disk_text}, status=409)
        try:
            data = await asyncio.to_thread(doc_bytes, p, text)
        except docx_text.DocxError as e:
            return web.json_response({"error": str(e)}, status=422)
        if not create and data == current:
            return web.json_response({"hash": digest(data)})
        try:
            await asyncio.to_thread(atomic_write, p, data)
        except OSError as e:
            return web.json_response({"error": write_error(p, e)}, status=423)
        return web.json_response({"hash": digest(data)})

    async def raw(request):
        p = safe_path(paper(request).root, request.query.get("path", ""))
        if not p or not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def upload(request):
        rel = request.query.get("path", "")
        p = safe_path(paper(request).root, rel)
        pp = PurePosixPath(rel)
        if (not p or len(pp.parts) != 2 or pp.parts[0] not in UPLOAD_DIRS
                or pp.suffix.lower() not in UPLOAD_SUFFIXES):
            return web.json_response({"error": "figures/ 폴더에 png, jpg, pdf, eps만 올릴 수 있어요"}, status=400)
        if p.exists() and request.query.get("overwrite") != "1":
            return web.json_response({"error": "exists"}, status=409)
        data = await request.read()
        if not data or len(data) > MAX_UPLOAD:
            return web.json_response({"error": "bad size"}, status=413)
        await asyncio.to_thread(atomic_write, p, data)
        return web.json_response({"path": rel})

    async def run_script(request):
        """Run a figure/table script in figures_src/ (they write only to figures/ and figures_src/)."""
        body = await request.json()
        rel = str(body.get("path", ""))
        p = safe_path(paper(request).root, rel)
        if p is None or not re.fullmatch(r"figures_src/[A-Za-z0-9_\-]+\.py", rel) or not p.is_file():
            raise web.HTTPBadRequest(text="only scripts in figures_src/ can be run")
        def run():
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            t0 = time.time()
            try:
                proc = subprocess.run([sys.executable, p.name], cwd=p.parent, capture_output=True, text=True,
                                      errors="replace", timeout=900, creationflags=flags)
                rc, out = proc.returncode, (proc.stdout + proc.stderr)
            except subprocess.TimeoutExpired:
                rc, out = -1, "timed out after 900 s"
            return {"rc": rc, "seconds": round(time.time() - t0, 1), "output": out[-4000:]}
        return web.json_response(await asyncio.to_thread(run))

    async def open_main(request):
        """Open the main file of a Word paper in Word (or the program that opens .docx), on this computer."""
        b = paper(request)
        f = b.root / b.MAIN
        if b.FORMAT != "docx" or not f.is_file():
            raise web.HTTPBadRequest()
        try:
            if os.name == "nt":
                os.startfile(str(f))  # noqa: S606 (the paper's own main file, never a path from the request)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(f)])
        except OSError as e:
            return web.json_response({"error": f"열지 못했어요: {e}"}, status=500)
        return web.json_response({"ok": True})

    async def compile_(request):
        b = paper(request)
        b.last_snapshot = await asyncio.to_thread(source_snapshot, b.root)  # the watcher would otherwise rebuild the same save
        b.request()
        return web.json_response({"ok": True})

    async def pdf(request):
        b = paper(request)
        name = request.match_info["layout"]
        f = b.build_dir / f"{name}.pdf"
        if name not in b.layouts or not f.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(f, headers={"Content-Type": "application/pdf"})

    async def sync_forward(request):
        q = request.query
        b = paper(request)
        layout, rel = q.get("layout", "manuscript"), q.get("file", "main.tex")
        if layout not in b.layouts or not safe_path(b.root, rel):
            raise web.HTTPBadRequest()
        rec = await asyncio.to_thread(b.forward, layout, rel, max(1, int(q.get("line", "1"))))
        return web.json_response(rec or {"error": "no match"}, status=200 if rec else 404)

    async def sync_inverse(request):
        q = request.query
        b = paper(request)
        layout = q.get("layout", "manuscript")
        if layout not in b.layouts:
            raise web.HTTPBadRequest()
        rec = await asyncio.to_thread(b.inverse, layout, int(q.get("page", "1")),
                                      float(q.get("x", "0")), float(q.get("y", "0")))
        return web.json_response(rec or {"error": "no match"}, status=200 if rec else 404)

    # -- cross-view navigation (editor-only and PDF-only tabs of one paper, open side by side) --
    async def post_nav(request):
        b = paper(request)
        try:
            body = await request.json()
            if body.get("kind") == "pdf":
                if body.get("layout") not in b.layouts:
                    raise ValueError
                ev = {"kind": "pdf", "layout": body["layout"], "Page": int(body["Page"]),
                      **{k: float(body[k]) for k in ("h", "v", "W", "H")}}
            elif body.get("kind") == "src":
                if not safe_path(b.root, str(body.get("file", ""))):
                    raise ValueError
                ev = {"kind": "src", "file": str(body["file"]), "line": max(1, int(body["line"])),
                      **{k: str(body[k])[:80] for k in ("word", "before", "after") if isinstance(body.get(k), str)}}
            else:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest()
        b.nav = dict(ev, seq=time.time_ns())
        return web.json_response({"ok": True})


    # -- sharing and live editing ------------------------------------------------
    async def send(sess: Session, msg: dict) -> None:
        try:
            await sess.ws.send_json(msg)
        except Exception:  # the page is gone; its own handler cleans up
            pass

    async def cast(targets, msg: dict, skip: Session | None = None) -> None:
        for sess in list(targets):
            if sess is not skip:
                await send(sess, msg)

    async def cast_peers(room: Room) -> None:
        peers = [{"id": x.id, "name": x.name, "color": x.color, "role": x.role, "path": x.path, "pos": x.pos}
                 for x in sorted(room.sessions, key=lambda x: x.id)]
        for sess in list(room.sessions):
            await send(sess, {"t": "peers", "you": sess.id, "peers": peers})

    async def close_room(pid: str) -> None:
        room = rooms.pop(pid, None)
        if room:
            for sess in list(room.sessions):
                try:
                    await sess.ws.close(code=4000, message=b"sharing ended")
                except Exception:
                    pass

    def log_run(pid: str, d: LiveDoc, run: EditRun) -> None:
        """Write one finished run of edits to the paper's edit log (who changed what, where)."""
        if run.removed == run.added:
            return
        clip = lambda t: t if len(t) <= EDIT_CLIP else t[:EDIT_CLIP] + " …"
        entry = {"time": int(run.t1), "name": run.name, "path": run.path,
                 "line": cut16(d.text, 0, run.start).count("\n") + 1, "removed": clip(run.removed), "added": clip(run.added)}
        try:
            HISTORY.mkdir(exist_ok=True)
            log = HISTORY / (pid + ".edits.jsonl")
            with open(log, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if log.stat().st_size > 4 * 1024 * 1024:  # keep the newer half; the snapshots still hold every version
                lines = log.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                atomic_write(log, "".join(lines[len(lines) // 2:]).encode("utf-8", errors="replace"))
        except OSError:
            pass

    def note_edit(pid: str, d: LiveDoc, path: str, name: str, pos: int, dele: int, ins: str) -> None:
        """Called just before an edit is applied to d.text: keeps the runs of this file up to date."""
        for other, run in list(d.runs.items()):
            if other != name and not run.shift(pos, dele, ins):
                log_run(pid, d, d.runs.pop(other))
        run = d.runs.get(name)
        if run is not None and not run.touches(pos, dele):
            log_run(pid, d, d.runs.pop(name))
            run = None
        if run is None:
            run = d.runs[name] = EditRun(name, path, pos)
        run.take(d.text, pos, dele, ins)

    def close_runs(pid: str, d: LiveDoc, idle: float = 0.0, name: str | None = None) -> None:
        for who, run in list(d.runs.items()):
            if (name is None or who == name) and time.time() - run.t1 >= idle:
                log_run(pid, d, d.runs.pop(who))

    def read_edits(pid: str, limit: int = 800) -> list[dict]:
        try:
            lines = (HISTORY / (pid + ".edits.jsonl")).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        out = []
        for ln in reversed(lines[-limit:]):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def flush_rooms() -> None:
        """Before the server restarts itself: nothing typed into a shared paper may be lost."""
        for pid, room in rooms.items():
            for d in room.docs.values():
                close_runs(pid, d)
                if d.dirty:
                    try:
                        atomic_write(d.file, doc_bytes(d.file, d.text))
                    except (OSError, docx_text.DocxError):
                        pass

    ON_EXIT.append(flush_rooms)

    async def take_disk(pid: str, d: LiveDoc, path: str) -> None:
        """Make the shared text equal to the file on disk and tell every page."""
        text, h = read_doc(d.file)
        new = normalize(text)
        if new != d.text:
            pos, dele, ins = diff16(d.text, new)
            note_edit(pid, d, path, "파일 직접 수정 (Claude 등)", pos, dele, ins)
            close_runs(pid, d, name="파일 직접 수정 (Claude 등)")
            d.text = new
            d.rev += 1
            await cast(d.clients, {"t": "op", "path": path, "rev": d.rev, "pos": pos, "del": dele, "ins": ins, "by": 0})
        d.saved, d.disk_hash, d.conflict = new, h, None
        await cast(d.clients, {"t": "saved", "path": path, "rev": d.rev, "hash": d.disk_hash})

    async def live_message(b: Builder, room: Room, sess: Session, m: dict) -> None:
        t, path = m.get("t"), m.get("path")
        if t == "hello":
            sess.name = " ".join(str(m.get("name", "")).split())[:40] or sess.name
            await cast_peers(room)
            return
        if t == "cursor":
            sess.path = path if isinstance(path, str) and path in room.docs else None
            sess.pos = max(0, int(m.get("pos", 0)))
            await cast(room.sessions, {"t": "cursor", "id": sess.id, "path": sess.path, "pos": sess.pos}, skip=sess)
            return
        if not isinstance(path, str):
            return
        if t == "open":
            d = room.docs.get(path)
            if d is None:
                f = safe_path(b.root, path)
                try:
                    if not f or not editable(path) or not f.is_file() or f.stat().st_size > (MAX_UPLOAD if is_docx(f) else MAX_TEXT):
                        raise OSError("not an editable file")
                    if sess.guest and is_script(path):
                        raise OSError("guests cannot edit scripts")
                    d = room.docs[path] = await asyncio.to_thread(LiveDoc, f)
                except (OSError, docx_text.DocxError) as e:
                    await send(sess, {"t": "error", "path": path, "msg": str(e)})
                    return
            if sess.guest and is_script(path):
                await send(sess, {"t": "error", "path": path, "msg": "스크립트는 공유받은 사람이 고칠 수 없어요"})
                return
            d.clients.add(sess)
            await send(sess, {"t": "doc", "path": path, "rev": d.rev, "text": d.text, "dirty": d.dirty, "hash": d.disk_hash})
            return
        d = room.docs.get(path)
        if d is None or sess not in d.clients:
            return
        if sess.role == "view":  # a reader's page never sends edits; should one arrive, it gets the text back
            if t == "op":
                await send(sess, {"t": "doc", "path": path, "rev": d.rev, "text": d.text, "dirty": d.dirty, "hash": d.disk_hash})
            return
        if t == "op":
            if m.get("rev") != d.rev:
                await send(sess, {"t": "nack", "path": path})
                return
            try:
                pos, dele, ins = int(m["pos"]), int(m["del"]), m["ins"]
                if pos < 0 or dele < 0 or not isinstance(ins, str) or u16len(d.text) - dele + u16len(ins) > MAX_TEXT:
                    raise ValueError("bad edit")
                new = splice16(d.text, pos, dele, ins)
                note_edit(b.id, d, path, sess.name, pos, dele, ins)
                d.text = new
            except (KeyError, TypeError, ValueError):  # should not happen: give the page the text again
                await send(sess, {"t": "doc", "path": path, "rev": d.rev, "text": d.text, "dirty": d.dirty, "hash": d.disk_hash})
                return
            d.rev += 1
            await send(sess, {"t": "ack", "path": path, "rev": d.rev})
            await cast(d.clients, {"t": "op", "path": path, "rev": d.rev, "pos": pos, "del": dele, "ins": ins, "by": sess.id}, skip=sess)
        elif t == "save":
            try:
                on_disk = digest(d.file.read_bytes())
            except OSError:
                on_disk = None
            if on_disk != d.disk_hash and not m.get("force"):  # changed outside the studio since it was read
                d.conflict = on_disk
                await cast(d.clients, {"t": "conflict", "path": path})
                return
            try:
                data = await asyncio.to_thread(doc_bytes, d.file, d.text)
            except (OSError, docx_text.DocxError) as e:
                await send(sess, {"t": "error", "path": path, "msg": f"저장 실패: {e}"})
                return
            rev, before = d.rev, (d.disk_hash, d.saved)
            d.disk_hash, d.saved, d.conflict = digest(data), d.text, None  # set first: the disk check must not see our own write
            if on_disk != d.disk_hash:
                try:
                    await asyncio.to_thread(atomic_write, d.file, data)
                except OSError as e:
                    d.disk_hash, d.saved = before
                    await send(sess, {"t": "error", "path": path, "msg": write_error(d.file, e)})
                    return
            await cast(d.clients, {"t": "saved", "path": path, "rev": rev, "hash": d.disk_hash})
        elif t == "reload":
            try:
                await take_disk(b.id, d, path)
            except (OSError, docx_text.DocxError) as e:
                await send(sess, {"t": "error", "path": path, "msg": str(e)})

    async def live(request):
        """WebSocket of one page of a shared paper."""
        b = paper(request)
        if b.id not in shares.tokens:
            raise web.HTTPForbidden()
        origin = request.headers.get("Origin")  # a web page of another site must not be able to connect
        if not origin_ok(origin):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4 * MAX_TEXT)
        await ws.prepare(request)
        room = rooms.setdefault(b.id, Room())
        sess = Session(ws, next(ids), request.get("guest") or "host")
        async with room.lock:
            room.sessions.add(sess)
            await cast_peers(room)
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                try:
                    m = json.loads(msg.data)
                    if not isinstance(m, dict):
                        continue
                except ValueError:
                    continue
                async with room.lock:
                    await live_message(b, room, sess, m)
        finally:
            async with room.lock:
                room.sessions.discard(sess)
                for path, d in list(room.docs.items()):
                    d.clients.discard(sess)
                    close_runs(b.id, d, name=sess.name)
                    if d.clients:
                        continue
                    if d.dirty:  # the last page left with unsaved shared text: save it now
                        try:
                            data = await asyncio.to_thread(doc_bytes, d.file, d.text)
                            await asyncio.to_thread(atomic_write, d.file, data)
                            d.saved, d.disk_hash = d.text, digest(data)
                        except (OSError, docx_text.DocxError):
                            continue  # could not write: keep the text until someone comes back
                    del room.docs[path]
                await cast_peers(room)
        return ws

    async def share(request):
        """Turn sharing of a paper on or off (only from this computer)."""
        body = await request.json()
        b = papers.get(str(body.get("paper", "")))
        if b is None:
            raise web.HTTPNotFound()
        if body.get("on"):
            tunnel.start()
            if not await lan_up() and tunnel.state == "missing":
                return web.json_response({"error": "이 컴퓨터의 네트워크 주소로 열 수 없어요. 네트워크 연결을 확인해 주세요"}, status=503)
            shares.start(b.id)
            await asyncio.to_thread(snapshot, b.root, "공유 시작")
        else:
            shares.stop(b.id)
            await close_room(b.id)
            if not shares.tokens:
                await lan_down()
                tunnel.stop()
        return web.json_response(share_info(b.id))

    async def history(request):
        b = paper(request)
        if request.method == "POST":  # snapshot now
            made = await asyncio.to_thread(snapshot, b.root, "직접 저장")
            b.last_snapshot_at = time.time()
            return web.json_response({"made": made})
        room = rooms.get(b.id)
        for d in room.docs.values() if room else []:
            close_runs(b.id, d, idle=2.0)  # what was typed until a moment ago is listed too
        return web.json_response({"available": bool(GIT), "items": await asyncio.to_thread(history_list, b.root),
                                  "edits": await asyncio.to_thread(read_edits, b.id)})

    async def restore(request):
        b = paper(request)
        body = await request.json()
        try:
            await asyncio.to_thread(history_restore, b.root, str(body.get("id", "")))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        print(f"[{time.strftime('%H:%M:%S')}] {b.id}: restored snapshot {str(body.get('id'))[:8]}", flush=True)
        return web.json_response({"ok": True})

    async def disk_watch() -> None:
        """A file of a shared paper changed on disk (Claude, another editor): bring it into the shared text."""
        while True:
            await asyncio.sleep(0.5)
            for pid, room in list(rooms.items()):
                for path, d in list(room.docs.items()):
                    close_runs(pid, d, idle=EDIT_IDLE)
                    try:
                        h = await asyncio.to_thread(file_hash, d.file)
                    except OSError:
                        continue
                    if h == d.disk_hash:
                        continue
                    async with room.lock:
                        try:
                            if digest(d.file.read_bytes()) == d.disk_hash:
                                continue
                            if not d.dirty:
                                await take_disk(pid, d, path)
                            elif d.conflict != h:  # unsaved shared edits and a changed file: the pages ask what to keep
                                d.conflict = h
                                await cast(d.clients, {"t": "conflict", "path": path})
                        except (OSError, docx_text.DocxError):
                            pass

    async def startup() -> None:
        if shares.tokens:
            await lan_up()
            tunnel.start()
        else:
            tunnel.stop()  # nothing is shared: a tunnel left over from before has no use
        ctx["watch"] = asyncio.create_task(disk_watch())

    app["studio"] = {"ctx": ctx, "startup": startup}

    r.add_get("/", index)
    r.add_get("/api/live", live)
    r.add_post("/api/share", share)
    r.add_get("/api/history", history)
    r.add_post("/api/history", history)
    r.add_post("/api/history/restore", restore)
    r.add_get("/api/papers", list_papers)
    r.add_post("/api/papers", new_paper)
    r.add_post("/api/papers/rename", rename_paper)
    r.add_get("/api/journals", list_journals)
    r.add_post("/api/journals/fetch", fetch_journal)
    r.add_post("/api/journals/upload", upload_journal)
    r.add_get("/api/profile", get_profile)
    r.add_post("/api/profile", set_profile)
    r.add_get("/api/status", status)
    r.add_get("/api/tree", tree)
    r.add_get("/api/file", get_file)
    r.add_put("/api/file", put_file)
    r.add_get("/api/raw", raw)
    r.add_put("/api/upload", upload)
    r.add_post("/api/compile", compile_)
    r.add_post("/api/open-main", open_main)
    r.add_post("/api/run-script", run_script)
    r.add_get("/api/synctex/forward", sync_forward)
    r.add_get("/api/synctex/inverse", sync_inverse)
    r.add_post("/api/nav", post_nav)
    r.add_get("/pdf/{paper}/{layout}.pdf", pdf)
    r.add_static("/assets/", UI)

    async def quiet_resets(_app):
        # Browsers drop polling connections abruptly; Windows' proactor loop logs each one as an error.
        loop = asyncio.get_running_loop()
        def handler(lp, ctx):
            if isinstance(ctx.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
                return
            lp.default_exception_handler(ctx)
        loop.set_exception_handler(handler)
    app.on_startup.append(quiet_resets)
    return app


def bind_socket(port: int, wait: float = 0.0) -> socket.socket:
    """Bind 127.0.0.1:port. `wait` seconds of retries cover a restart, while the old process exits."""
    deadline = time.time() + wait
    while True:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":  # refuse to share the port (SO_REUSEADDR would co-bind silently)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:                # macOS/Linux: lets a restarted server take the port back at once
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return s
        except OSError:
            s.close()
            if time.time() >= deadline:
                raise
            time.sleep(0.3)


RESTART_CODE = 3  # exit code that asks scripts/start_studio.cmd to start the server again


def watch_self(interval: float = 1.0) -> None:
    """Restart when studio.py changes, so code updates (e.g. made by Claude) take effect
    without anyone restarting the server by hand. A file that does not compile is ignored."""
    me = Path(__file__).resolve()
    files = [me, me.parent / "docx_text.py", me.parent / "journals.py"]   # the server and the modules it imports
    stamp = [f.stat().st_mtime if f.exists() else 0 for f in files]
    while True:
        time.sleep(interval)
        try:
            now = [f.stat().st_mtime if f.exists() else 0 for f in files]
        except OSError:
            continue
        if now == stamp:
            continue
        time.sleep(0.5)  # let the writer finish
        stamp = [f.stat().st_mtime if f.exists() else 0 for f in files]
        try:
            for f in files:
                if f.exists():
                    compile(f.read_text(encoding="utf-8"), str(f), "exec")
        except SyntaxError as e:
            print(f"[{time.strftime('%H:%M:%S')}] {Path(e.filename or me).name} changed but does not compile ({e}); keeping the running server", flush=True)
            continue
        print(f"[{time.strftime('%H:%M:%S')}] studio changed: restarting", flush=True)
        for hook in ON_EXIT:
            try:
                hook()
            except Exception as e:
                print(f"[{time.strftime('%H:%M:%S')}] before restart: {e}", flush=True)
        if os.environ.get("STUDIO_SUPERVISED") != "1":
            flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
            subprocess.Popen([sys.executable, str(me), *sys.argv[1:], "--wait-port", "15"], cwd=STUDIO, creationflags=flags)
        os._exit(RESTART_CODE)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("STUDIO_PORT", 8642)))
    ap.add_argument("--workspace", default=os.environ.get("STUDIO_WORKSPACE"),
                    help="folder that holds the paper folders (default: the folder above studio/)")
    ap.add_argument("--wait-port", type=float, default=float(os.environ.get("STUDIO_WAIT_PORT", 0)),
                    help=argparse.SUPPRESS)  # used on restart, while the old server exits
    args = ap.parse_args()
    try:
        sock = bind_socket(args.port, args.wait_port)
    except OSError:
        sys.exit(f"Port {args.port} is already in use; pass --port <other>.")
    global WORKSPACE
    if args.workspace:
        WORKSPACE = Path(args.workspace).resolve()
    if not WORKSPACE.is_dir():
        sys.exit(f"Workspace folder not found: {WORKSPACE}")
    ensure_perl()
    if not (shutil.which("pdflatex") and shutil.which("bibtex")) and not shutil.which("latexmk"):
        print("Note: pdflatex/bibtex (or latexmk) not found on PATH: LaTeX papers cannot be compiled; "
              "Word papers (main.docx) work.", flush=True)
    kind, _exe = DocxBuilder.converter()
    print(f"Word papers: PDF preview by {dict(word='Microsoft Word', libreoffice='LibreOffice').get(kind, 'nothing (install Word or LibreOffice)')}", flush=True)
    papers = Papers()
    threading.Thread(target=watch_self, daemon=True).start()
    threading.Thread(target=update_check, daemon=True).start()
    print(f"Studio v{VERSION}: http://127.0.0.1:{args.port}/  (workspace: {WORKSPACE}; papers: "
          f"{', '.join(papers.roots()) or 'none yet'})", flush=True)
    app = build_app(papers, args.port)

    async def serve() -> None:
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        app["studio"]["ctx"]["runner"] = runner
        await web.SockSite(runner, sock).start()
        await app["studio"]["startup"]()
        await asyncio.Event().wait()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    finally:
        for hook in ON_EXIT + ON_STOP:
            try:
                hook()
            except Exception:
                pass


if __name__ == "__main__":
    main()
