#!/bin/sh
# T-LOCAL 2: the local extractor reads a document with the network cut off.
# macOS only (sandbox-exec); CI does not run it (docs/local.md).
#
# usage: sh scripts/check_local_offline.sh <config.json> <output folder> [document id]
#
#   <config.json>     a local extractor configuration, for example docs/local_start.json
#   <output folder>   a path that does not exist; the run folder is left there
#   [document id]     a folder of data/dev (default: the first one); its clean pages are read
#
# Every connection of the command and its child processes to anything but this machine's
# loopback address is refused, name lookups included. Before the read, four controls show
# that the cut is real; one that does not come out as written ends the script:
#
#   1. outside the sandbox a TCP connection to an outside address is made;
#   2. inside the sandbox the same connection is refused by the sandbox;
#   3. inside the sandbox a child process is refused as well;
#   4. inside the sandbox a connection to the loopback address is made.
#
# The controls open a TCP connection and close it; nothing is sent. Exit code 0 only when
# the controls hold and the model read the document into an extraction: the run folder has
# this configuration's ID and statistics with at least one call. A configuration of another
# extractor is refused before anything is read.
#
# Environment:
#   OFFLINE_CHECK_ADDRESS   the outside address of controls 1 to 3, <ip>:<port>
#                           (default 1.1.1.1:443, a public name server)
set -eu
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 PYTHONUTF8=1 PYTHONIOENCODING=utf-8

fail() {
  echo "check_local_offline: FAILED: $1" >&2
  exit 1
}

if [ $# -lt 2 ] || [ $# -gt 3 ]; then
  sed -n '5,9p' "$0" >&2
  exit 2
fi
[ "$(uname -s)" = Darwin ] || { echo "check_local_offline: macOS only" >&2; exit 2; }
command -v sandbox-exec >/dev/null || fail "sandbox-exec not found"

root=$(cd "$(dirname "$0")/.." && pwd)
bin="${UV_PROJECT_ENVIRONMENT:-$root/.venv}/bin"
config=$1
out=$2
address=${OFFLINE_CHECK_ADDRESS:-1.1.1.1:443}
document=${3:-$(ls "$root/data/dev" | head -n 1)}
pages="$root/data/dev/$document/clean"

[ -x "$bin/mda" ] || fail "no $bin/mda (uv sync --locked --extra local)"
[ -f "$config" ] || fail "no configuration file $config"
[ ! -e "$out" ] || fail "$out already exists"
[ -d "$pages" ] || fail "no document $document in data/dev"

config_id=$("$bin/python" - "$config" <<'PYTHON'
import sys
from pathlib import Path

from mda.config import ConfigError, ExtractorKind, load_config

try:
    config = load_config(Path(sys.argv[1]))
except ConfigError as error:
    sys.exit(f"{error}")
if config.extractor is not ExtractorKind.LOCAL:
    sys.exit(f"extractor is {config.extractor.value}, not local")
print(config.config_id)
PYTHON
) || fail "not a local extractor configuration: $config"

work=$(mktemp -d "${TMPDIR:-/tmp}/mda-offline.XXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT TERM

# Refusing network-outbound also refuses unix sockets, so the system's name service
# (mDNSResponder) cannot be asked to look a name up outside the sandbox.
cat >"$work/profile.sb" <<'PROFILE'
(version 1)
(allow default)
(deny network-outbound)
(allow network-outbound (remote ip "localhost:*"))
PROFILE

# Prints "connected", "refused by the sandbox" (EPERM) or what else happened.
cat >"$work/connect.py" <<'PYTHON'
import socket
import subprocess
import sys

mode, address = sys.argv[1:]
if mode == "child":
    sys.exit(subprocess.call([sys.executable, "-I", __file__, "direct", address]))
if mode == "loopback":
    server = socket.create_server(("127.0.0.1", 0))
    target = server.getsockname()
else:
    host, _, port = address.rpartition(":")
    target = (host, int(port))
try:
    socket.create_connection(target, timeout=10).close()
except PermissionError:
    print("refused by the sandbox")
except OSError as error:
    print(f"no connection: {error}")
else:
    print("connected")
PYTHON

inside() { sandbox-exec -f "$work/profile.sb" "$@"; }

control() {
  echo "control: $1: $3"
  [ "$3" = "$2" ] || fail "control: $1: expected \"$2\""
}

control "outside the sandbox, outside address" "connected" \
  "$("$bin/python" -I "$work/connect.py" direct "$address")"
control "inside, outside address" "refused by the sandbox" \
  "$(inside "$bin/python" -I "$work/connect.py" direct "$address")"
control "inside, outside address from a child process" "refused by the sandbox" \
  "$(inside "$bin/python" -I "$work/connect.py" child "$address")"
control "inside, loopback" "connected" \
  "$(inside "$bin/python" -I "$work/connect.py" loopback "$address")"

mkdir -p "$work/batch/$document"
cp "$pages"/p*.png "$work/batch/$document/"
echo "reading $document inside the sandbox"
inside "$bin/mda" extract-batch "$work/batch" --config "$config" --out "$out" ||
  fail "mda extract-batch ended with an error"

"$bin/python" - "$out" "$config_id" <<'PYTHON' || fail "the local model did not read the document into an extraction"
import sys
from pathlib import Path

from mdcontract.layout import load_run_dir

run = load_run_dir(Path(sys.argv[1]))
for doc in run.docs:
    said = "extraction" if doc.failure is None else f"{doc.failure.kind.value}: {doc.failure.detail}"
    print(f"{doc.doc}: {said}; stats: {doc.extract_stats}")
print(f"extractor {run.run.config['extractor']}, config_id {run.run.config_id}")
if run.run.config_id != sys.argv[2]:
    sys.exit(f"the run folder is not of the given configuration {sys.argv[2]}")
read = [d for d in run.docs if d.extraction is not None]
called = [d for d in read if d.extract_stats is not None and d.extract_stats.calls >= 1]
sys.exit(0 if len(run.docs) == 1 and called else 1)
PYTHON

echo "check_local_offline: OK"
