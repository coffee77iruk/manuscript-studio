"""Start the manuscript studio when it is not running, and open its page.

    python studio/open_studio.py [--paper NAME] [--quiet]

Used by the Claude Code plugin and the Codex skill in integrations/, and fine to run by hand.
The studio is started the same way as by start_studio_hidden.vbs (Windows) or start_studio.sh
(macOS, Linux): in the background, without a window, so it keeps running after this script ends.
With --quiet the page is not opened (the caller shows it, for example in the Claude app's browser).
Prints the page's address. Exit code 0 when the studio answers, 1 when it did not start.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent   # the folder with start_studio.*
BASE = "http://127.0.0.1:8642/"


def running() -> bool:
    try:
        with urllib.request.urlopen(BASE + "api/papers", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def start() -> None:
    log = open(ROOT / "studio" / ".open_studio.log", "ab")
    if os.name == "nt":
        vbs = ROOT / "start_studio_hidden.vbs"
        subprocess.Popen(["wscript.exe", "//nologo", str(vbs), "/quiet"], cwd=ROOT, stdout=log, stderr=log,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        subprocess.Popen(["sh", str(ROOT / "start_studio.sh")], cwd=ROOT, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, start_new_session=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Start the manuscript studio and open its page")
    ap.add_argument("--paper", default="", help="paper folder to open")
    ap.add_argument("--quiet", action="store_true", help="do not open the page")
    args = ap.parse_args()
    url = BASE + ("?paper=" + urllib.parse.quote(args.paper) if args.paper else "")
    if not running():
        start()
        for _ in range(90):   # the first start can take a while (Python imports, TeX check)
            time.sleep(0.5)
            if running():
                break
        else:
            print("The studio did not start. Run start_studio.cmd (Windows) or start_studio.sh in "
                  f"{ROOT} to see the error.", file=sys.stderr)
            return 1
    if not args.quiet:
        webbrowser.open(url)
    print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
