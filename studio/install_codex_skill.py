"""Install the Codex skill that opens the studio: integrations/codex/manuscript-studio.

    python studio/install_codex_skill.py [--dest FOLDER]

Copies the skill into Codex's skills folder ($CODEX_HOME/skills, by default ~/.codex/skills) and
writes this studio's folder into it (studio_dir.txt), so Codex can start the studio from any project.
Run it again after moving the studio folder. Remove the skill by deleting <skills>/manuscript-studio.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "integrations" / "codex" / "manuscript-studio"


def main() -> int:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    ap = argparse.ArgumentParser(description="Install the manuscript-studio skill for Codex")
    ap.add_argument("--dest", default=str(home / "skills"), help="Codex skills folder (default: %(default)s)")
    args = ap.parse_args()
    dest = Path(args.dest).expanduser() / SKILL.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SKILL, dest, dirs_exist_ok=True)
    (dest / "studio_dir.txt").write_text(str(ROOT) + "\n", encoding="utf-8")
    print(f"Installed: {dest}\nStudio folder: {ROOT}\nRestart Codex, then ask it to open the manuscript studio.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
