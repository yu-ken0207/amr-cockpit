#!/usr/bin/env sh
# Stop the simulated twin up.sh started.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
if [ -f "$here/twin.pid" ]; then
  kill "$(cat "$here/twin.pid")" 2>/dev/null || true
  rm -f "$here/twin.pid"
fi
