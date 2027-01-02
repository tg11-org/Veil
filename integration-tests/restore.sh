#!/usr/bin/env bash
# Practises losing the gateway: fills a server with made-up devices, backs it up
# with veil-backup, throws it away, restores the backup on a new server with
# another address, system and network card, and checks that the devices connect
# again without any change on them.
#
# Needs Docker, and checkouts of the other repositories next to this one, or
# their parent directory as the argument. Without WireGuard in the kernel it
# uses wireguard-go. The containers are privileged, because they change their
# own network settings.
#
# Usage: integration-tests/restore.sh [directory]
set -euo pipefail
cd "$(dirname "$0")/.."
veil=$PWD
suite=$(cd "${1:-..}" && pwd)
lab=veil-restore
work=$(mktemp -d)

clean_up() {
  local status=$?
  if ((status)); then
    for machine in old new; do
      echo "--- journal of $machine"
      docker exec "$lab-$machine" journalctl --no-pager -n 40 -u 'veil*' -u 'wireguard*' 2>&1 || true
    done
  fi
  docker rm -f "$lab-old" "$lab-new" "$lab-iphone" "$lab-pc" >/dev/null 2>&1 || true
  docker network rm "$lab" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit "$status"
}
trap clean_up EXIT

step() { echo "== $*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
on() { docker exec -i "$lab-$1" "${@:2}"; }
retry() { # retry WHAT COMMAND...
  local what=$1
  shift
  for _ in $(seq 40); do
    "$@" >/dev/null 2>&1 && return
    sleep 0.5
  done
  fail "timed out: $what"
}
booted() { [[ $(on "$1" systemctl is-system-running 2>/dev/null) == running ]]; }
machine() { # machine NAME IMAGE NETWORK-OPTIONS
  docker run -d --name "$lab-$1" --hostname "$1" --network "name=$lab,$3" --privileged \
    --cgroupns private --tmpfs /run --tmpfs /run/lock "veil-restore:$2" >/dev/null
}

step "build the programs and the machines"
mkdir -p "$work"/{bin,units,tmpfiles,backup,lab,website}
for name in Relay Umbra; do
  path=$suite/Veil-$name
  [[ -d $path ]] || fail "Veil-$name was not found in $suite"
  docker build -q -f integration-tests/build.Dockerfile --output "$work/bin" "$path" >/dev/null
  cp "$path"/packaging/systemd/* "$work/units/"
  if [[ -d $path/packaging/tmpfiles ]]; then cp "$path"/packaging/tmpfiles/* "$work/tmpfiles/"; fi
done
cp website/deploy/systemd/* deploy/backup/*.service deploy/backup/*.timer "$work/units/"
cp deploy/backup/veil-* "$work/backup/"
cp integration-tests/restore/* "$work/lab/"
cp -r website/veilsite website/helper website/requirements.txt "$work/website/"
builds=()
for base in 22.04 24.04; do
  docker build -q -f "$work/lab/Dockerfile" --build-arg "BASE=ubuntu:$base" \
    --build-arg "EXTRA_USERS=${base%.*}" -t "veil-restore:$base" "$work" >/dev/null &
  builds+=($!)
done
for build in "${builds[@]}"; do wait "$build"; done

step "start the old server and two devices"
docker network create --subnet 198.18.3.0/24 "$lab" >/dev/null
# The devices know the server only by this name, like relay0.tg11.org.
machine old 22.04 ip=198.18.3.2,alias=relay0.test
machine iphone 24.04 ip=198.18.3.21
machine pc 24.04 ip=198.18.3.22
for name in old iphone pc; do retry "$name starts" booted "$name"; done

step "set up the old server"
declare -A private
public=()
for device in iphone pc dana removed; do
  private[$device]=$(on old wg genkey)
  public+=("\"$device\": \"$(on old wg pubkey <<<"${private[$device]}")\"")
done
(IFS=,; echo "{${public[*]}}") | on old tee /lab-keys.json >/dev/null
on old /lab/set-up.sh 198.18.3.2 >"$work/log" 2>&1 || { cat "$work/log"; fail "the set-up"; }
site_up() { on "$1" curl -sf http://127.0.0.1:8796/healthz; }
retry "the website starts" site_up old
on old bash -c 'set -a; . /etc/veilsite/env; exec setpriv --reuid veilsite --regid veilsite \
  --clear-groups /lab/fill.py' >"$work/kept"

connect() { # connect DEVICE ADDRESS: turns the tunnel of a device off and on
  docker exec -i -e GATEWAY="$gateway" "$lab-$1" /lab/device.sh "$2" <<<"${private[$1]}"
}
devices_work() {
  on pc ping -c 1 -W 2 10.77.0.2 >/dev/null &&
    [[ $(on pc dig +short +time=2 +tries=1 @10.77.0.1 phone.veil) == 10.77.0.2 ]] &&
    [[ $(on pc dig +short +time=2 +tries=1 @10.77.0.1 host.home.arpa) == 198.18.3.80 ]]
}
look() { on "$1" /lab/look.py <"$work/kept"; }
firewall() { on "$1" ufw status | sed 's/\b\(eth0\|ens3\)\b/CARD/; s/  */ /g' | grep veilrelay0; }

gateway=$(on old sh -c 'wg pubkey </etc/veilrelay/private.key')
connect iphone 10.77.0.2
connect pc 10.77.0.3
retry "the devices reach each other" devices_work
look old >"$work/before"
firewall old >"$work/firewall-before"
# Comparing two empty answers would prove nothing.
for word in running iphone web-1-dana tablet Undecided '"admin is signed in": 200'; do
  grep -q "$word" "$work/before" || fail "the old server does not show $word"
done

step "back it up, and lose the server"
on old systemctl start veil-backup.service
name=$(on old sh -c 'basename "$(ls /var/backups/veil/veil-*.tar.gz)"')
on old cat "/var/backups/veil/$name" >"$work/$name"
docker rm -f "$lab-old" >/dev/null

step "restore it on a new server"
machine new 24.04 \
  ip=198.18.3.12,alias=relay0.test,driver-opt=com.docker.network.endpoint.ifname=ens3
retry "the new server starts" booted new
on new test ! -e /etc/veilrelay/private.key || fail "the new server is not clean"
on new tee "/root/$name" <"$work/$name" >/dev/null
head -c 2000 "$work/$name" | on new tee /root/damaged.tar.gz >/dev/null
on new veil-restore 198.18.3.12 /root/damaged.tar.gz && fail "restored a damaged file"
on new test ! -e /etc/veilrelay/private.key || fail "a damaged file left something behind"
on new veil-restore 198.18.3.12 "/root/$name"
on new veil-restore 198.18.3.12 "/root/$name" && fail "replaced a gateway"
on new ufw --force enable >/dev/null

check() {
  retry "the website starts" site_up new
  look new >"$work/after"
  diff "$work/before" "$work/after" || fail "something is missing or changed"
  firewall new >"$work/firewall-after"
  diff "$work/firewall-before" "$work/firewall-after" || fail "the firewall rules differ"
  connect iphone 10.77.0.2
  connect pc 10.77.0.3
  retry "the devices work with the new server" devices_work
}
step "everything is back, and the devices connect with their old settings"
check
[[ $(on pc wg show wg0 endpoints) == *198.18.3.12:51820 ]] || fail "not the new server"
[[ $(on new stat -c '%a %U:%G' /etc/veilrelay/private.key /etc/veilsite/env \
  /var/lib/veilsite/veilsite.sqlite3 | tr '\n' ' ') == \
  "600 root:root 640 root:veilsite 640 veilsite:veilsite " ]] || fail "wrong rights on a secret"

step "the firewall still keeps groups apart"
on new veilrelay peer group pc --none >/dev/null
on pc ping -c 1 -W 1 10.77.0.2 >/dev/null && fail "devices without a common group reach each other"
on new veilrelay peer group pc home >/dev/null

step "the new server survives a restart and makes its own backup"
docker restart -t 10 "$lab-new" >/dev/null
retry "the new server starts again" booted new
check
on new systemctl is-active -q veil-backup.timer veilrelay-direct veil-umbra-names.path
on new systemctl start veil-backup.service
on new sh -c 'tar -xOzf /var/backups/veil/veil-*.tar.gz etc/veilrelay/private.key |
  cmp - /etc/veilrelay/private.key'

echo "all checks passed"
