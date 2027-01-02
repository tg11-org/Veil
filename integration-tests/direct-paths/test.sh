#!/usr/bin/env bash
# Tests direct paths in containers without network access. Needs Docker, a
# kernel with WireGuard, and a checkout of Veil-Relay next to this repository.
#
# Usage: test.sh [Veil-Relay directory] [test classes...]
set -euo pipefail
cd "$(dirname "$0")"
relay=${1:-../../../Veil-Relay}
shift || true
docker build --quiet --file Dockerfile --build-context "relay=$relay" \
  --tag veil-direct-test ../.. >/dev/null
# Privileged, to create network namespaces. The host's network is not touched.
run() { docker run --rm --privileged --network none veil-direct-test "$@" 2>&1; }
if (($#)); then
  run "$@"
  exit
fi
# Three networks at a time. The kernel creates network namespaces one after
# another, so more containers wait for each other and take longer.
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
running=()
for part in "Paths SameHome NoPath" "Groups Broken" "Failures Restarts Moves"; do
  # shellcheck disable=SC2086
  run $part >"$logs/${#running[@]}" &
  running+=($!)
done
status=0
for number in "${!running[@]}"; do
  wait "${running[number]}" || status=1
  cat "$logs/$number"
done
exit "$status"
