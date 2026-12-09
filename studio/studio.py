"""Manuscript studio: file tree + LaTeX editor and live PDF, side by side (Overleaf-like),
for every paper folder of the workspace.

    start_studio.cmd  (Windows)               # recommended: restarts itself when studio.py changes
    sh start_studio.sh  (macOS, Linux)
    python studio/studio.py                   # http://127.0.0.1:8642/
    python studio/studio.py --port 9000
    python studio/studio.py --workspace D:/other/papers

Workspace (by default the folder that holds this studio/ folder)
  <workspace>/studio/     this server, its page (viewer/) and the new-paper template (template/)
  <workspace>/<paper>/    one folder per paper; a folder is a paper when it holds main.tex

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
Requires: aiohttp, pdflatex + bibtex (or latexmk), synctex.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath

from aiohttp import web

STUDIO = Path(__file__).resolve().parent
UI = STUDIO / "viewer"
TEMPLATE = STUDIO / "template"   # copied to make a new paper
WORKSPACE = STUDIO.parent        # holds one folder per paper; --workspace changes it

# A paper always has main.tex; the two-column preview exists when main_twocolumn.tex does.
LAYOUT_FILES = {"manuscript": "main.tex", "twocolumn": "main_twocolumn.tex"}
PAPER_NAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9])?")
IDLE_AFTER = 60.0     # seconds without a page showing a paper before its watcher slows down

WATCH_SUFFIXES = {".tex", ".bib", ".cls", ".bst", ".png", ".pdf", ".jpg", ".jpeg", ".eps"}
WATCH_SKIP = {"build", "submit", "scripts", ".git", "figures_src"}
TREE_SKIP = {".git", "build", "scripts", "__pycache__"}
TEXT_SUFFIXES = {".tex", ".bib", ".cls", ".bst", ".md", ".txt", ".py", ".csv", ".json", ".sty"}
EDIT_SUFFIXES = {".tex", ".bib", ".md", ".txt", ".py", ".csv"}
READ_ONLY = {"main_twocolumn.tex"}  # .cls/.bst are read-only by suffix
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
UPLOAD_DIRS = {"figures"}
UPLOAD_SUFFIXES = {".png", ".jpg", ".jpeg", ".pdf", ".eps"}
MAX_TEXT = 5 * 1024 * 1024
MAX_UPLOAD = 100 * 1024 * 1024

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
            if c.name.startswith(".") or c.name in TREE_SKIP and not prefix:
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
            if name.startswith(".") or os.path.splitext(name)[1].lower() not in WATCH_SUFFIXES:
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

    def __init__(self, root: Path) -> None:
        self.root = root
        self.id = root.name
        self.build_dir = root / "build"
        self.build_dir.mkdir(exist_ok=True)
        self.layouts = {n: f for n, f in LAYOUT_FILES.items() if (root / f).is_file()}
        self.nav: dict = {"seq": 0}       # last SyncTeX jump, read by this paper's editor-only / PDF-only tabs
        self.last_seen = time.time()      # last time a page asked for this paper
        self.stopped = False              # set before the folder is renamed: both loops end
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



class Papers:
    """The papers of the workspace: every folder next to studio/ that holds main.tex."""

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
            if (d / "main.tex").is_file():
                out[d.name] = d
        return out

    def list(self) -> list[dict]:
        out = []
        for name, root in self.roots().items():
            main = root / "main.tex"
            try:
                mtime = main.stat().st_mtime
            except OSError:
                continue
            hit = self.titles.get(name)
            if not hit or hit[0] != mtime:
                hit = self.titles[name] = (mtime, tex_title(main))
            out.append({"id": name, "title": hit[1], "mtime": mtime})
        return out

    def get(self, pid: str) -> Builder | None:
        """The Builder of a paper, started the first time the paper is asked for."""
        with self.lock:
            if pid in self.renaming:
                return None
            b = self.builders.get(pid)
            if b is not None:
                return b if (b.root / "main.tex").is_file() else None
            root = self.roots().get(pid)  # looked up in the folder listing, so pid cannot point elsewhere
            if root is None:
                return None
            b = self.builders[pid] = Builder(root)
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
        finally:
            with self.lock:
                self.renaming.discard(pid)

    @staticmethod
    def create(name: str) -> None:
        """Make <workspace>/<name>/ from studio/template/."""
        if not PAPER_NAME_RE.fullmatch(name) or name.lower() == STUDIO.name.lower():
            raise ValueError("폴더 이름은 영문·숫자로 시작하고 끝나야 하며, 영문·숫자와 . _ - 만 쓸 수 있어요 (64자 이하)")
        if not (TEMPLATE / "main.tex").is_file():
            raise ValueError("새 논문 템플릿(studio/template)이 없어요")
        dest = WORKSPACE / name
        if dest.exists():
            raise FileExistsError(name)
        try:
            shutil.copytree(TEMPLATE, dest)
        except OSError as e:
            raise ValueError(f"폴더를 만들 수 없어요: {e}") from e


# ---------------------------------------------------------------------------
# HTTP app
# ---------------------------------------------------------------------------

def build_app(papers: Papers, port: int) -> web.Application:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    @web.middleware
    async def guard(request: web.Request, handler):
        if request.host not in hosts:  # DNS-rebinding protection
            raise web.HTTPForbidden()
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("Origin")
            if origin is not None and origin not in origins:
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

    async def list_papers(_):
        return web.json_response({"papers": await asyncio.to_thread(papers.list), "workspace": str(WORKSPACE)})

    async def new_paper(request):
        body = await request.json()
        name = str(body.get("name", "")).strip()
        try:
            await asyncio.to_thread(papers.create, name)
        except FileExistsError:
            return web.json_response({"error": "같은 이름의 폴더가 이미 있어요"}, status=409)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        print(f"[{time.strftime('%H:%M:%S')}] {name}: created from the template", flush=True)
        return web.json_response({"id": name})

    async def rename_paper(request):
        body = await request.json()
        pid, name = str(body.get("paper", "")), str(body.get("name", "")).strip()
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
        return web.json_response({"paper": b.id, "layouts": list(b.layouts), "status": b.snapshot(),
                                  "treeVersion": ver, "hashes": hashes, "ui": ui_version(), "nav": b.nav})

    async def tree(request):
        return web.json_response({"entries": await asyncio.to_thread(walk_tree, paper(request).root)})

    async def get_file(request):
        rel = request.query.get("path", "")
        p = safe_path(paper(request).root, rel)
        if not p or not p.is_file() or kind_of(p) != "text":
            raise web.HTTPNotFound()
        data = p.read_bytes()
        if len(data) > MAX_TEXT:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_TEXT, actual_size=len(data))
        return web.json_response({"path": rel, "text": data.decode("utf-8", errors="replace"),
                                  "hash": digest(data), "editable": editable(rel)})

    async def put_file(request):
        body = await request.json()
        rel, text, base = body.get("path", ""), body.get("text"), body.get("base")
        create = bool(body.get("create"))
        p = safe_path(paper(request).root, rel)
        if not p or not editable(rel) or not isinstance(text, str):
            return web.json_response({"error": "not editable"}, status=403)
        data = text.encode("utf-8")
        if len(data) > MAX_TEXT:
            return web.json_response({"error": "too large"}, status=413)
        if create:
            if p.exists():
                return web.json_response({"error": "exists"}, status=409)
        else:
            if not p.is_file():
                return web.json_response({"error": "missing"}, status=404)
            current = p.read_bytes()
            if base is not None and digest(current) != base:
                return web.json_response({"error": "changed on disk", "hash": digest(current),
                                          "text": current.decode("utf-8", errors="replace")}, status=409)
            if current == data:
                return web.json_response({"hash": digest(data)})
        await asyncio.to_thread(atomic_write, p, data)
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
                ev = {"kind": "src", "file": str(body["file"]), "line": max(1, int(body["line"]))}
            else:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest()
        b.nav = dict(ev, seq=time.time_ns())
        return web.json_response({"ok": True})

    r.add_get("/", index)
    r.add_get("/api/papers", list_papers)
    r.add_post("/api/papers", new_paper)
    r.add_post("/api/papers/rename", rename_paper)
    r.add_get("/api/status", status)
    r.add_get("/api/tree", tree)
    r.add_get("/api/file", get_file)
    r.add_put("/api/file", put_file)
    r.add_get("/api/raw", raw)
    r.add_put("/api/upload", upload)
    r.add_post("/api/compile", compile_)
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
    stamp = me.stat().st_mtime
    while True:
        time.sleep(interval)
        try:
            now = me.stat().st_mtime
        except OSError:
            continue
        if now == stamp:
            continue
        time.sleep(0.5)  # let the writer finish
        stamp = me.stat().st_mtime
        try:
            compile(me.read_text(encoding="utf-8"), str(me), "exec")
        except SyntaxError as e:
            print(f"[{time.strftime('%H:%M:%S')}] studio.py changed but does not compile ({e}); keeping the running server", flush=True)
            continue
        print(f"[{time.strftime('%H:%M:%S')}] studio.py changed: restarting", flush=True)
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
        sys.exit("pdflatex/bibtex (or latexmk) not found on PATH")
    papers = Papers()
    threading.Thread(target=watch_self, daemon=True).start()
    print(f"Studio: http://127.0.0.1:{args.port}/  (workspace: {WORKSPACE}; papers: "
          f"{', '.join(papers.roots()) or 'none yet'})", flush=True)
    web.run_app(build_app(papers, args.port), sock=sock, print=None, access_log=None)


if __name__ == "__main__":
    main()
