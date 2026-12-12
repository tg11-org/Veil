#!/usr/bin/env bash
# Runs inside the test container. See umbra.sh.
set -euo pipefail

expect() { # expect STATUS COMMAND...
  local want=$1 got=0
  shift
  "$@" >/tmp/output 2>&1 || got=$?
  if [[ $got != "$want" ]]; then
    echo "FAIL: '$*' returned $got instead of $want"
    cat /tmp/output
    exit 1
  fi
  echo "ok: $*"
}

cat >/tmp/umbra.toml <<'END'
schema_version = 1
[listen]
dns = ["127.0.0.1:53"]
[[record]]
name = "host.home.arpa"
type = "A"
value = "10.0.0.5"
END
export VEIL_UMBRA_CONFIG=/tmp/umbra.toml

expect 0 veilctl init
expect 1 veilctl doctor
expect 1 veilctl dns status

veil-umbra run &
for _ in $(seq 50); do veil-umbra status >/dev/null 2>&1 && break; sleep 0.1; done

expect 0 veilctl dns status
expect 0 veilctl doctor
expect 0 veilctl dns resolve host.home.arpa
grep -q 10.0.0.5 /tmp/output
expect 0 veilctl dns flush
expect 0 veilctl dns flush host.home.arpa
# There is no network here, so resolving public names must fail.
expect 1 veilctl dns test
expect 1 veilctl connect # this profile is dns-only
expect 69 veilctl relay test
expect 0 veilctl --json version
grep -q '"umbra":{"version":"' /tmp/output

# doctor must notice settings that differ from the profile.
printf '[logging]\nqueries = true\n' >>/tmp/umbra.toml
expect 1 veilctl doctor
grep -q 'query_logging is true' /tmp/output
echo "all checks passed"
