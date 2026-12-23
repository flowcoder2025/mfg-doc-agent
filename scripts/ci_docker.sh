#!/bin/sh
# Run scripts/ci.sh inside a clean Linux container (ubuntu:24.04), as a local
# equivalent of the GitHub Actions workflow.
#
# The container has no Chromium: the browser tests are left out (CI_SKIP_BROWSER=1) and
# the log says how many. They run where scripts/ci.sh runs without it (docs/CI.md).
#
# The source goes into the container as a tar stream on standard input. No host
# folder is mounted.
#
# Usage:
#   scripts/ci_docker.sh              the committed tree (git archive HEAD)
#   scripts/ci_docker.sh --worktree   the working tree, including uncommitted
#                                     and untracked files that git does not ignore
#
# The first line of the output names the source: mode, HEAD commit and the
# number of uncommitted changes, so a pasted log shows what was tested.
#
# Environment:
#   CI_DOCKER_IMAGE   base image (default ubuntu:24.04)
set -eu

# A failure while building the tar must fail the run, not feed the container a
# partial stream: use pipefail (bash, zsh, recent dash), or bash if this shell
# lacks it.
if (set -o pipefail) 2>/dev/null; then
  set -o pipefail
elif command -v bash >/dev/null 2>&1; then
  exec bash "$0" "$@"
else
  echo "ci_docker.sh needs a shell with pipefail" >&2
  exit 2
fi

export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 PYTHONUTF8=1 PYTHONIOENCODING=utf-8
# macOS tar would otherwise add AppleDouble (._*) entries for extended
# attributes; --no-xattrs (below) also keeps them out of the pax headers.
export COPYFILE_DISABLE=1

UV_VERSION=0.10.8
IMAGE="${CI_DOCKER_IMAGE:-ubuntu:24.04}"

mode=head
case "${1-}" in
  "") ;;
  --worktree) mode=worktree ;;
  -h | --help)
    sed -n '2,21p' "$0"
    exit 0
    ;;
  *)
    echo "usage: $0 [--worktree]" >&2
    exit 2
    ;;
esac

cd "$(git rev-parse --show-toplevel)"

head_sha=$(git rev-parse HEAD)
changes=$(git status --porcelain --untracked-files=all | wc -l | tr -d ' ')
echo "ci_docker: mode=$mode head=$head_sha uncommitted_changes=$changes image=$IMAGE"

source_tar() {
  if [ "$mode" = head ]; then
    git archive --format=tar HEAD
  else
    # Tracked and untracked-but-not-ignored files that exist on disk, NUL
    # separated so any file name survives.
    git ls-files -z -co --exclude-standard |
      python3 -c '
import os, sys
names = [n for n in sys.stdin.buffer.read().split(b"\0") if n]
sys.stdout.buffer.write(b"".join(n + b"\0" for n in names if os.path.lexists(n)))
' |
      tar --no-xattrs --null -T - -cf -
  fi
}

inner_script=$(cat <<EOF
set -e
mkdir /src
tar -x -C /src
if [ -n "\$(find /src -name '._*' -print -quit)" ]; then
  echo "AppleDouble files found in the source tar" >&2
  exit 1
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq curl ca-certificates python3.12 python3.12-venv git >/dev/null 2>&1
curl -LsSf https://astral.sh/uv/${UV_VERSION}/install.sh | sh >/dev/null 2>&1
export PATH="\$HOME/.local/bin:\$PATH"
uv --version
cd /src
CI_SKIP_BROWSER=1 sh scripts/ci.sh
EOF
)

source_tar | docker run --rm -i "$IMAGE" sh -c "$inner_script"
