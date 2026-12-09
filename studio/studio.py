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

Sharing (the 공유 button): while a paper is shared, the server also listens on this computer's
network address, and whoever has the share link can open that one paper from another computer
on the same network. When `cloudflared` is installed, a second link goes through a Cloudflare
quick tunnel and also works from outside the network. Everyone then edits the same text live
(see "Live editing" below). A guest cannot open other papers, make or rename papers, run scripts,
or use the history.

History (the 기록 button): while a paper changes, the server commits a snapshot of its files every
few minutes to a git repository of its own in studio/.history/ (separate from the paper's own git
repository), so an earlier state can be brought back. While a paper is shared, the server also
logs who changed what (studio/.history/<paper>.edits.jsonl); 기록 lists that too.
Requires: aiohttp, pdflatex + bibtex (or latexmk), synctex.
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
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from aiohttp import web

STUDIO = Path(__file__).resolve().parent
UI = STUDIO / "viewer"
TEMPLATE = STUDIO / "template"   # copied to make a new paper
SHARES_FILE = STUDIO / ".shares.json"   # share links that are on: {paper: token} (not in git)
HISTORY = STUDIO / ".history"           # automatic snapshots: one git repository per paper (not in git)
SNAPSHOT_EVERY = 300.0                  # seconds between automatic snapshots of a paper that is changing
CHILDREN: list = []                     # helper processes (the tunnel) to stop when the server stops
UPDATE_URL = os.environ.get("STUDIO_UPDATE_URL", "https://raw.githubusercontent.com/coffee77iruk/manuscript-studio/main/VERSION")
ON_EXIT: list = []                      # called before the server restarts itself (unsaved shared text is written)
EDIT_IDLE = 20.0                        # seconds without typing after which one person's run of edits is logged
EDIT_CLIP = 400                         # characters of removed / added text kept per logged edit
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
        self.last_snapshot_at = 0.0       # last automatic history snapshot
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
            if time.time() - self.last_snapshot_at > SNAPSHOT_EVERY and not self.stopped:
                self.last_snapshot_at = time.time()
                try:
                    if snapshot(self.root):
                        print(f"[{time.strftime('%H:%M:%S')}] {self.id}: history snapshot", flush=True)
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
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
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
            (gitdir / "info" / "exclude").write_text("build/\n__pycache__/\n*.synctex.gz\n", encoding="utf-8")
        history_git(root, "add", "-A", ".")
        if history_git(root, "diff", "--cached", "--quiet")[0] == 0:
            return False
        rc, out = history_git(root, "commit", "-q", "-m", note or "자동 저장")
        if rc != 0:
            print(f"[{time.strftime('%H:%M:%S')}] {root.name}: snapshot failed ({out.strip()[-200:]})", flush=True)
        return rc == 0


def history_list(root: Path, limit: int = 80) -> list[dict]:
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


def stop_children() -> None:
    for proc in CHILDREN:
        try:
            proc.terminate()
        except OSError:
            pass


class Tunnel:
    """A Cloudflare quick tunnel to this server, so a share link also works outside the local network.
    Needs the `cloudflared` program (on PATH, or next to studio.py). The address changes on every start."""

    URL_RE = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")

    def __init__(self, port: int) -> None:
        self.port = port
        self.proc: subprocess.Popen | None = None
        self.host: str | None = None

    @staticmethod
    def program() -> str | None:
        local = STUDIO / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
        return str(local) if local.exists() else find_tool("cloudflared", r"%ProgramFiles(x86)%\cloudflared", r"%ProgramFiles%\cloudflared")

    @property
    def state(self) -> str:
        if not self.program():
            return "missing"
        if self.proc is not None and self.proc.poll() is None:
            return "ready" if self.host else "starting"
        return "off"

    def start(self) -> None:
        exe = self.program()
        if not exe or (self.proc is not None and self.proc.poll() is None):
            return
        self.host = None
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         text=True, errors="replace", creationflags=flags)
        except OSError as e:
            print(f"[{time.strftime('%H:%M:%S')}] sharing: cloudflared did not start ({e})", flush=True)
            self.proc = None
            return
        CHILDREN.append(self.proc)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            m = self.URL_RE.search(line)
            if m and proc is self.proc and not self.host:
                self.host = m.group(1)
                print(f"[{time.strftime('%H:%M:%S')}] sharing: also reachable from outside at https://{self.host}/", flush=True)
        if proc is self.proc:
            self.host = None

    def stop(self) -> None:
        proc, self.proc, self.host = self.proc, None, None
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
            if proc in CHILDREN:
                CHILDREN.remove(proc)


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
    """Which papers are shared, and the secret in each share link. Kept across restarts."""

    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}
        try:
            data = json.loads(SHARES_FILE.read_text(encoding="utf-8"))
            self.tokens = {str(k): str(v) for k, v in data.items()}
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self) -> None:
        atomic_write(SHARES_FILE, json.dumps(self.tokens, indent=1).encode())

    def check(self, pid: str, token: str) -> bool:
        have = self.tokens.get(pid)
        return bool(have and token and hmac.compare_digest(have.encode(), token.encode()))

    def start(self, pid: str) -> None:
        if pid not in self.tokens:
            self.tokens[pid] = secrets.token_urlsafe(18)
            self._save()

    def stop(self, pid: str) -> None:
        if self.tokens.pop(pid, None) is not None:
            self._save()


class LiveDoc:
    """One file of a shared paper while pages have it open."""

    def __init__(self, file: Path) -> None:
        self.file = file
        data = file.read_bytes()
        self.disk_hash = digest(data)                # the file as this server last read or wrote it
        self.saved = normalize(data.decode("utf-8", errors="replace"))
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
    def __init__(self, ws, sid: int, guest: bool) -> None:
        self.ws, self.id, self.guest = ws, sid, guest
        self.name = "Guest" if guest else "Host"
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
    GUEST_BLOCKED = {"/api/papers/rename", "/api/run-script", "/api/share", "/api/history", "/api/history/restore"}
    PROXY_HEADERS = ("Cf-Ray", "Cf-Connecting-Ip", "X-Forwarded-For")

    def lan_host() -> str | None:
        return f"{lan['ip']}:{port}" if lan["site"] else None

    def share_url(pid: str) -> str | None:
        token = shares.tokens.get(pid)
        return f"http://{lan_host()}/?paper={quote(pid)}&share={token}" if token and lan["site"] else None

    def share_info(pid: str, guest: bool = False) -> dict:
        token = shares.tokens.get(pid)
        if guest or not token:
            return {"on": bool(token), "url": None, "public": None, "tunnel": None}
        public = f"https://{tunnel.host}/?paper={quote(pid)}&share={token}" if tunnel.host else None
        return {"on": True, "url": share_url(pid), "public": public, "tunnel": tunnel.state}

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
                if not shares.check(pid, request.query.get("share", "")):
                    raise web.HTTPForbidden()
            request["guest"] = True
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
            return web.json_response({"papers": [dict(x, shared=True) for x in found if x["id"] == pid], "guest": True})
        return web.json_response({"papers": [dict(x, shared=x["id"] in shares.tokens) for x in found],
                                  "workspace": str(WORKSPACE)})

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
        return web.json_response({"paper": b.id, "layouts": list(b.layouts), "status": b.snapshot(),
                                  "treeVersion": ver, "hashes": hashes, "ui": ui_version(), "nav": b.nav,
                                  "guest": guest, "share": share_info(b.id, guest), "history": bool(GIT) and not guest,
                                  "version": VERSION, "latest": None if guest else LATEST["version"]})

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
        peers = [{"id": x.id, "name": x.name, "color": x.color, "guest": x.guest, "path": x.path, "pos": x.pos}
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
            with open(HISTORY / (pid + ".edits.jsonl"), "a", encoding="utf-8", errors="replace") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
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

    def read_edits(pid: str, limit: int = 300) -> list[dict]:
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
                        atomic_write(d.file, d.text.encode("utf-8", errors="replace"))
                    except OSError:
                        pass

    ON_EXIT.append(flush_rooms)

    async def take_disk(pid: str, d: LiveDoc, path: str) -> None:
        """Make the shared text equal to the file on disk and tell every page."""
        data = d.file.read_bytes()
        new = normalize(data.decode("utf-8", errors="replace"))
        if new != d.text:
            pos, dele, ins = diff16(d.text, new)
            note_edit(pid, d, path, "파일 직접 수정 (Claude 등)", pos, dele, ins)
            close_runs(pid, d, name="파일 직접 수정 (Claude 등)")
            d.text = new
            d.rev += 1
            await cast(d.clients, {"t": "op", "path": path, "rev": d.rev, "pos": pos, "del": dele, "ins": ins, "by": 0})
        d.saved, d.disk_hash, d.conflict = new, digest(data), None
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
                    if not f or not editable(path) or not f.is_file() or f.stat().st_size > MAX_TEXT:
                        raise OSError("not an editable file")
                    d = room.docs[path] = LiveDoc(f)
                except OSError as e:
                    await send(sess, {"t": "error", "path": path, "msg": str(e)})
                    return
            d.clients.add(sess)
            await send(sess, {"t": "doc", "path": path, "rev": d.rev, "text": d.text, "dirty": d.dirty, "hash": d.disk_hash})
            return
        d = room.docs.get(path)
        if d is None or sess not in d.clients:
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
            data = d.text.encode("utf-8", errors="replace")
            try:
                on_disk = digest(d.file.read_bytes())
            except OSError:
                on_disk = None
            if on_disk != d.disk_hash and not m.get("force"):  # changed outside the studio since it was read
                d.conflict = on_disk
                await cast(d.clients, {"t": "conflict", "path": path})
                return
            rev, before = d.rev, (d.disk_hash, d.saved)
            d.disk_hash, d.saved, d.conflict = digest(data), d.text, None  # set first: the disk check must not see our own write
            if on_disk != d.disk_hash:
                try:
                    await asyncio.to_thread(atomic_write, d.file, data)
                except OSError as e:
                    d.disk_hash, d.saved = before
                    await send(sess, {"t": "error", "path": path, "msg": f"저장 실패: {e}"})
                    return
            await cast(d.clients, {"t": "saved", "path": path, "rev": rev, "hash": d.disk_hash})
        elif t == "reload":
            try:
                await take_disk(b.id, d, path)
            except OSError as e:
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
        sess = Session(ws, next(ids), bool(request.get("guest")))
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
                    if not d.clients and not d.dirty:  # unsaved text stays until someone comes back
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
                        except OSError:
                            pass

    async def startup() -> None:
        if shares.tokens:
            await lan_up()
            tunnel.start()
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
        for hook in ON_EXIT:
            try:
                hook()
            except Exception as e:
                print(f"[{time.strftime('%H:%M:%S')}] before restart: {e}", flush=True)
        stop_children()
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
        stop_children()


if __name__ == "__main__":
    main()
