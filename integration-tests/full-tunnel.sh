#!/usr/bin/env bash
# Runs the whole suite as it is installed on real machines: a client with Cloak
# and veilctl, a gateway with Relay and Umbra, and a web server. The machines
# are containers that run systemd. Their networks have no internet access.
#
# Needs Docker, a kernel with WireGuard, and checkouts of the other
# repositories next to this one, or their parent directory as the argument.
#
# The containers are privileged, because they change their own network settings.
#
# Usage: integration-tests/full-tunnel.sh [directory]
set -euo pipefail
cd "$(dirname "$0")/.."
veil=$PWD
suite=$(cd "${1:-..}" && pwd)

# Accepts the repository names and the shorter local ones.
repository() {
  local path
  for path in "$suite/Veil-$1" "$suite/$1"; do
    [[ -d $path ]] && echo "$path" && return
  done
  echo "Veil-$1 was not found in $suite" >&2
  return 1
}

lab=veil-lab
mac=02:00:00:00:01:03
work=$(mktemp -d)
clean_up() {
  local status=$?
  if ((status)); then
    for machine in gateway client; do
      echo "--- failed units and journal of $machine"
      docker exec "$lab-$machine" systemctl --failed --no-pager --no-legend 2>&1 || true
      docker exec "$lab-$machine" systemctl list-jobs --no-pager --no-legend 2>&1 || true
      docker exec "$lab-$machine" journalctl --no-pager -n 60 -u 'veil*' -u 'lab*' 2>&1 || true
    done
    docker exec "$lab-client" resolvectl status 2>&1 || true
  fi
  docker rm -f "$lab-client" "$lab-gateway" "$lab-web" "$lab-capture" >/dev/null 2>&1 || true
  docker network rm "$lab-access" "$lab-internet" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit "$status"
}
trap clean_up EXIT

step() { echo "== $*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
client() { docker exec -i "$lab-client" "$@"; }
gateway() { docker exec -i "$lab-gateway" "$@"; }
# retry WHAT COMMAND...: for things that need a moment to happen.
retry() {
  local what=$1
  shift
  for _ in $(seq 60); do
    "$@" >/dev/null 2>&1 && return
    sleep 0.5
  done
  fail "timed out: $what"
}
booted() { [[ $("$1" systemctl is-system-running 2>/dev/null) == running ]]; }
# The address that the web server sees.
seen_as() { client curl -sS --max-time 5 "http://$1/" 2>/dev/null; }
connected() { client veilctl --json status | grep -q '"state":"connected"'; }

step "build the programs and the machines"
for name in Cloak Relay Umbra; do
  path=$(repository "$name")
  docker build -q -f integration-tests/build.Dockerfile --output "$work/bin" "$path" >/dev/null
  mkdir -p "$work/units" "$work/config"
  cp "$path"/packaging/systemd/* "$work/units/"
  mkdir -p "$work/tmpfiles"
  if [[ -d $path/packaging/tmpfiles ]]; then cp "$path"/packaging/tmpfiles/* "$work/tmpfiles/"; fi
done
docker build -q -f integration-tests/build.Dockerfile --output "$work/bin" "$veil" >/dev/null
cp integration-tests/lab/* "$work/"
cp examples/full-tunnel.toml "$work/config/"
for base in ubuntu:22.04 ubuntu:24.04; do
  docker build -q -f "$work/Dockerfile" --build-arg "BASE=$base" -t "veil-lab:${base#*:}" "$work" >/dev/null
done

step "start the machines"
docker network create --internal --ipv6 --opt "com.docker.network.bridge.name=$lab" \
  --subnet 198.18.1.0/24 --subnet 2001:db8:1::/64 "$lab-access" >/dev/null
docker network create --internal --ipv6 \
  --subnet 198.18.2.0/24 --subnet 2001:db8:2::/64 "$lab-internet" >/dev/null
machine() { # machine NAME IMAGE ROUTE4 ROUTE6 OPTIONS...
  local name=$1 image=$2 via4=$3 via6=$4
  shift 4
  docker create --name "$lab-$name" --hostname "$name" --privileged --cgroupns private \
    --tmpfs /run --tmpfs /run/lock --sysctl net.ipv6.conf.all.disable_ipv6=0 \
    -e "VIA4=$via4" -e "VIA6=$via6" "$@" "veil-lab:$image" >/dev/null
}
docker run -d --name "$lab-web" --network "$lab-internet" \
  --ip 198.18.2.80 --ip6 2001:db8:2::80 --entrypoint python3 veil-lab:24.04 /web.py >/dev/null
machine gateway 22.04 198.18.2.80 2001:db8:2::80 --network "$lab-access" \
  --ip 198.18.1.2 --ip6 2001:db8:1::2
docker network connect --ip 198.18.2.2 --ip6 2001:db8:2::2 "$lab-internet" "$lab-gateway"
machine client 24.04 198.18.1.2 2001:db8:1::2 --network "$lab-access" \
  --ip 198.18.1.3 --ip6 2001:db8:1::3 --mac-address "$mac"
docker start "$lab-gateway" "$lab-client" >/dev/null
retry "the gateway starts" booted gateway
retry "the client starts" booted client

step "set up the gateway; Umbra starts before the tunnel exists"
gateway tee /etc/veil-umbra/umbra.toml >/dev/null <<'END'
schema_version = 1
[listen]
dns = ["127.0.0.1:53", "10.77.0.1:53", "[fd77::1]:53"]
allow_from = ["10.77.0.0/24", "fd77::/64"]
[[record]]
name = "host.home.arpa"
type = "A"
value = "198.18.2.80"
[device_names]
file = "/run/veil-names/devices.json"
END
gateway systemctl enable -q --now veil-umbra veil-umbra-names.path
gateway tee /etc/veilrelay/relay.toml >/dev/null <<'END'
schema_version = 1
[interface]
addresses = ["10.77.0.1/24", "fd77::1/64"]
public_endpoint = "198.18.1.2:51820"
private_key_file = "/etc/veilrelay/private.key"
[names]
file = "/run/veil-names/devices.json"
END
gateway veilrelay genkey
gateway veilrelay doctor
gateway systemctl enable -q --now veilrelay

step "add the client with its public key only"
key=$(client veil-cloak genkey /etc/veil-cloak/private.key | sed -n 's/^public key: //p')
gateway veilrelay peer add laptop --public-key "$key" | client tee /etc/veil-cloak/cloak.toml >/dev/null
client sed -i 's/^endpoint = .*/endpoint = "198.18.1.2:51820"/' /full-tunnel.toml
client veilctl config import /full-tunnel.toml
client veilctl profile select full-tunnel

step "the gateway's own firewall has to allow the tunnel"
internet=$(gateway ip -o -4 address show to 198.18.2.0/24 | awk '{print $2}')
gateway ufw --force enable >/dev/null
gateway ufw status verbose | grep -q "deny (incoming), allow (outgoing), deny (routed)" ||
  fail "ufw is not as strict as expected"
gateway ufw allow 51820/udp >/dev/null
client veilctl connect
[[ -z $(seen_as 198.18.2.80) ]] || fail "ufw should have stopped this"
gateway ufw allow in on veilrelay0 to any port 53 >/dev/null
gateway ufw route allow in on veilrelay0 out on "$internet" >/dev/null
[[ $(seen_as 198.18.2.80) == 198.18.2.2 ]] || fail "the documented ufw rules are not enough"
client veilctl disconnect

step "connect"
before=$(client cat /etc/resolv.conf)
client veilctl connect
client veilctl status
client veilctl doctor
[[ $(seen_as 198.18.2.80) == 198.18.2.2 ]] || fail "IPv4 does not use the gateway"
[[ $(seen_as '[2001:db8:2::80]') == 2001:db8:2::2 ]] || fail "IPv6 does not use the gateway"
[[ $(client getent ahostsv4 host.home.arpa) == 198.18.2.80* ]] || fail "Umbra does not answer"
[[ $(seen_as host.home.arpa) == 198.18.2.2 ]] || fail "a name does not work"
client veilctl dns leak-test
gateway veilctl relay status

step "find another device of the same group by name"
other=TrMvSoP4jYQlY6RIzBgbssQqY3vxI2Pi+y71lOWWXX0=
finds() { [[ $(client getent ahostsv4 "$1" | awk 'NR == 1 {print $1}') == "$2" ]]; }
gateway veilrelay peer add phone --public-key "$other" --group home >/dev/null
gateway veilrelay peer hostname phone phone
sleep 3
finds phone.veil 10.77.0.3 && fail "a device without a group sees names"
gateway veilrelay peer group laptop home
retry "the name works" finds phone.veil 10.77.0.3
# Changes in quick succession, of which none may be lost.
for name in a b c d mobile; do gateway veilrelay peer hostname phone "$name" >/dev/null; done
retry "the new name works" finds mobile.veil 10.77.0.3
finds host.home.arpa 198.18.2.80 || fail "other names stopped working"
[[ $(gateway stat -c '%U:%G %a' /run/veil-names/devices.json) == "root:veil-umbra 640" ]] ||
  fail "other users can read the names"

step "disconnect"
client veilctl disconnect
[[ $(client cat /etc/resolv.conf) == "$before" ]] || fail "DNS was not restored"
client resolvectl dns | grep -q 10.77.0.1 && fail "the tunnel's DNS server is still set"
client nft list ruleset | grep -q veil && fail "firewall rules are left"

step "refuse a weaker configuration than the profile"
client sed -i 's/^kill_switch = true/kill_switch = false/' /etc/veil-cloak/cloak.toml
client veilctl connect && fail "connected without the kill switch"
client sed -i 's/^kill_switch = false/kill_switch = true/' /etc/veil-cloak/cloak.toml

# From here on, a program on the client sends packets all the time. Everything
# that the client sends is captured, except WireGuard packets to the gateway.
# This happens on the bridge between the machines. Docker's own firewall drops
# some packets there, so the gateway would not see every leak.
capture() {
  docker rm -f "$lab-capture" >/dev/null 2>&1 || true
  docker run -d --name "$lab-capture" --network host --cap-add NET_ADMIN --cap-add NET_RAW \
    --entrypoint tcpdump veil-lab:24.04 -i "$lab" -nn -t -l --immediate-mode \
    "ether src $mac and (ip or ip6) and not (dst host 198.18.1.2 and udp dst port 51820)" >/dev/null
  retry "the capture starts" sh -c "docker logs $lab-capture 2>&1 | grep -q 'listening on'"
}
# Neighbor discovery and multicast group reports stay on the local link.
leaks() {
  [[ $(docker inspect -f '{{.State.Running}}' "$lab-capture") == true ]] || echo "the capture stopped"
  docker logs "$lab-capture" 2>/dev/null |
    grep -vE 'ICMP6, (neighbor|router|multicast)|HBH ICMP6, multicast' || true
}
step "the capture would show a leak"
client systemctl start lab-chatter
capture
sleep 1
found=$(leaks)
for address in 198.18.2.80 2001:db8:2::80; do
  for port in 53 4433; do
    [[ $found == *"> $address.$port: "* ]] || fail "packets to $address.$port were not captured"
  done
done
client systemctl enable -q lab-chatter veil-cloak
client systemctl start veil-cloak
retry "the service connects" connected

step "restart both machines, and watch for leaks"
capture
docker restart -t 20 "$lab-client" >/dev/null
retry "the client starts" booted client
client systemctl is-active lab-chatter veil-cloak
retry "the client connects after a restart" connected
[[ $(seen_as 198.18.2.80) == 198.18.2.2 ]] || fail "no connection after a restart"
[[ $(client getent ahostsv4 host.home.arpa) == 198.18.2.80* ]] || fail "no DNS after a restart"
[[ -z $(leaks) ]] || fail "leaked while the client restarted: $(leaks | sort | uniq -c | head)"

docker restart -t 20 "$lab-gateway" >/dev/null
retry "the gateway starts" booted gateway
works() { [[ $(seen_as host.home.arpa) == 198.18.2.2 ]]; }
retry "the client finds the restarted gateway" works
gateway systemctl is-active veilrelay veil-umbra
retry "device names work after a restart" finds mobile.veil 10.77.0.3
[[ -z $(leaks) ]] || fail "leaked while the gateway restarted: $(leaks | sort | uniq -c | head)"

step "speed and memory"
client sh -c 'curl -s -o /dev/null -w "%{speed_download}\n" http://198.18.2.80/large' |
  awk '{printf "  one TCP download through the tunnel: %.0f Mbit/s\n", $1 * 8 / 1e6}'
gateway sh -c 'ps -o rss= -C unbound' | awk '{printf "  Umbra uses %.1f MiB; Relay and Cloak have no process\n", $1 / 1024}'
client pgrep -a veil && fail "Cloak left a process"

step "stopping the service restores the network"
client systemctl disable -q --now veil-cloak
client veilctl status | grep -q "tunnel: disconnected" || fail "still connected"
[[ $(client cat /etc/resolv.conf) == "$before" ]] || fail "DNS was not restored"
dns_is_reset() { client resolvectl dns && ! client resolvectl dns | grep -q 10.77.0.1; }
retry "systemd-resolved forgets the tunnel" dns_is_reset
gateway systemctl disable -q --now veilrelay
gateway nft list ruleset | grep -q veil && fail "firewall rules are left"

echo "all checks passed"
