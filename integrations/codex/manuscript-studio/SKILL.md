---
name: manuscript-studio
description: Open the manuscript studio, the local LaTeX/Word paper editor with a live PDF at http://127.0.0.1:8642/, starting it first when it is not running. Use when the user asks to open or start the studio (논문 Studio), or to see a paper in it.
---

# Open the manuscript studio

1. Find the studio folder (the clone of https://github.com/coffee77iruk/manuscript-studio, the folder with `start_studio.cmd`):
   - the first line of `studio_dir.txt` next to this file (written by `studio/install_codex_skill.py`), or
   - the environment variable `MANUSCRIPT_STUDIO`, or
   - the current folder or a parent of it, when one holds `studio/open_studio.py`.
   If none of these gives it, ask the user where they cloned manuscript-studio, and write that path to `studio_dir.txt` next to this file.
2. Run, from any folder:
   - Windows: `python "<studio folder>\studio\open_studio.py"`
   - macOS / Linux: `python3 "<studio folder>/studio/open_studio.py"`
   Add `--paper <folder name>` to open one paper. The script starts the studio in the background when it is not running (it keeps running after the command ends), waits until it answers, opens the page in the default browser, and prints the address. It needs to reach 127.0.0.1:8642 and to start a background process: if the sandbox blocks that, ask the user to approve running it outside the sandbox.
3. Tell the user the address it printed. If it exits with an error, tell them to run `start_studio.cmd` (Windows) or `sh start_studio.sh` in the studio folder to see the message.

Do not start a second studio, and do not edit the studio's files for this. To work on a paper, read `<studio folder>/AGENTS.md` and the paper folder's own `AGENTS.md` first.
