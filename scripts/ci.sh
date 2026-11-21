#!/bin/sh
# The single source of truth for CI. Every CI runner (GitHub Actions, the local
# Docker equivalent in scripts/ci_docker.sh, a developer shell) runs this file.
#
# Every step runs even when an earlier one fails, so one failure does not hide
# another. The script exits non-zero if any step failed.
set -u

if locale -a 2>/dev/null | grep -qi '^en_US\.utf-\{0,1\}8$'; then
  export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
else
  export LANG=C.UTF-8 LC_ALL=C.UTF-8
fi
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8

cd "$(dirname "$0")/.." || exit 2

failed=""

step() {
  name="$1"
  shift
  echo "==> $name: $*"
  if "$@"; then
    echo "<== $name: ok"
  else
    status=$?
    echo "<== $name: FAILED (exit $status)"
    failed="$failed $name"
  fi
}

step sync uv sync --locked
step ruff-check uv run --locked ruff check .
step ruff-format uv run --locked ruff format --check .
step mypy uv run --locked mypy
step pytest uv run --locked pytest
step licenses uv run --locked python scripts/check_licenses.py

if [ -n "$failed" ]; then
  echo "CI FAILED:$failed"
  exit 1
fi
echo "CI OK"
