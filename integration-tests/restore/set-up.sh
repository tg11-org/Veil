#!/bin/bash
# Turns the installed programs into a gateway with made-up devices, by the steps
# of the deployment guides. $1 is the server's address. The devices' public keys
# are in /lab-keys.json.
set -euo pipefail
umask 022
key() { python3 -c 'import json, sys; print(json.load(open("/lab-keys.json"))[sys.argv[1]])' "$1"; }

cat >/etc/veil-umbra/umbra.toml <<'END'
schema_version = 1
[listen]
dns = ["127.0.0.1:53", "10.77.0.1:53"]
allow_from = ["10.77.0.0/24"]
[[record]]
name = "host.home.arpa"
type = "A"
value = "198.18.3.80"
[device_names]
file = "/run/veil-names/devices.json"
END
cat >/etc/veilrelay/relay.toml <<END
schema_version = 1
[interface]
addresses = ["10.77.0.1/24"]
public_endpoint = "$1:51820"
private_key_file = "/etc/veilrelay/private.key"
[egress]
interface = "eth0"
[services]
tcp = [53, 22]
[names]
file = "/run/veil-names/devices.json"
[direct]
enabled = true
END
chmod 0600 /etc/veilrelay/relay.toml
veilrelay genkey
{
  echo "VEILSITE_SECRET_KEY=$(head -c 32 /dev/urandom | sha256sum | cut -c 1-64)"
  echo "VEILSITE_ADMIN_SUBS=00000000-made-up-admin"
  echo "VEILSITE_DATABASE=/var/lib/veilsite/veilsite.sqlite3"
  echo "VEILSITE_OIDC_CLIENT_SECRET=made-up"
  echo "VEILSITE_PUBLIC_ENDPOINT=relay0.test:51820"
} >/etc/veilsite/env
chgrp veilsite /etc/veilsite/env
chmod 0640 /etc/veilsite/env

ufw allow 51820/udp
ufw allow in on veilrelay0 to any port 53
ufw allow in on veilrelay0 to any port 7765 proto tcp
ufw allow in on veilrelay0 from 10.77.0.3 to any port 22 proto tcp
ufw route allow in on veilrelay0 out on eth0
sed -i '/^# End required lines/a # Veil: only what Relay approved may pass between clients\n-A ufw-before-forward -i veilrelay0 -o veilrelay0 -m mark --mark 0x1000/0x1000 -j ACCEPT\n-A ufw-before-forward -i veilrelay0 -o veilrelay0 -j DROP' /etc/ufw/before.rules
ufw --force enable

systemctl enable --now veil-umbra veil-umbra-names.path veilrelay veilrelay-direct \
  veilsite-gateway.socket veilsite veil-backup.timer

veilrelay peer add iphone --public-key "$(key iphone)" --group home
veilrelay peer add pc --public-key "$(key pc)" --group home
veilrelay peer hostname iphone phone
