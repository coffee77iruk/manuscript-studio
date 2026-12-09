#!/bin/sh
# Manuscript studio for every paper folder next to this file: http://127.0.0.1:8642/
# The server restarts itself when studio/studio.py changes (exit code 3).
cd "$(dirname "$0")" || exit 1
PY=$(command -v python3 || command -v python) || { echo "Python 3 was not found."; exit 1; }
export STUDIO_SUPERVISED=1
while :; do
  "$PY" studio/studio.py --wait-port 15 "$@"
  rc=$?
  [ "$rc" -eq 3 ] || break
done
echo "Studio stopped (exit code $rc)."
