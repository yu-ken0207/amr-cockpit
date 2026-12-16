#!/usr/bin/env sh
# Start the simulated twin (twin.toml) and wait until its cockpit answers. AMR_COCKPIT: how to run the cockpit, if
# not as `amr-cockpit` (from a source checkout: AMR_COCKPIT="python -m amr_cockpit").
set -eu
here=$(cd "$(dirname "$0")" && pwd)
if [ -f "$here/twin.pid" ] && kill -0 "$(cat "$here/twin.pid")" 2>/dev/null; then exit 0; fi
nohup ${AMR_COCKPIT:-amr-cockpit} --config "$here/twin.toml" >"$here/twin.log" 2>&1 &
echo $! >"$here/twin.pid"
for _ in $(seq 60); do
  if curl -fs http://127.0.0.1:8974/api/robot >/dev/null 2>&1; then exit 0; fi
  sleep 0.5
done
echo "the twin did not answer in 30 s; see $here/twin.log" >&2
exit 1
