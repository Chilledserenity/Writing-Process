#!/usr/bin/env bash
# Linux/macOS equivalents of the PowerShell scripts (this is what the build agent actually ran).
#   scripts/dev.sh setup | run [--demo] [port] | test [--e2e] | backup [dest]
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
case "${1:-}" in
  setup)
    [ -d .venv ] || python3 -m venv .venv
    $PY -m pip install -q --upgrade pip && $PY -m pip install -q -r requirements.txt
    (cd frontend && npm ci && npm run build)
    $PY -m backend.app.cli check ;;
  run)
    shift; if [ "${1:-}" = "--demo" ]; then export ISRE_PROVIDER=mock ISRE_TRANSCRIBER=mock; shift; fi
    exec $PY -m backend.app.cli serve --port "${1:-8765}" ;;
  test)
    $PY -m pytest -q
    (cd frontend && npm test && npm run typecheck && { [ "${2:-}" != "--e2e" ] || npm run e2e; })
    git diff --check ;;
  backup)
    if [ -n "${2:-}" ]; then $PY -m backend.app.cli backup --dest "$2"; else $PY -m backend.app.cli backup; fi ;;
  *) echo "usage: scripts/dev.sh setup | run [--demo] [port] | test [--e2e] | backup [dest]"; exit 2 ;;
esac
