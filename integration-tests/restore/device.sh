#!/bin/bash
# Connects this machine like the WireGuard app does. Arguments: the device's
# address. The private key is on standard input, and the gateway's public key
# in the variable GATEWAY. The settings name the server, never its address.
set -euo pipefail
ip link delete wg0 2>/dev/null || true
ip link add wg0 type wireguard
wg setconf wg0 /dev/stdin <<END
[Interface]
PrivateKey = $(cat)
[Peer]
PublicKey = $GATEWAY
Endpoint = relay0.test:51820
AllowedIPs = 10.77.0.0/24
PersistentKeepalive = 5
END
ip address add "$1/32" dev wg0
ip link set wg0 mtu 1420 up
ip route add 10.77.0.0/24 dev wg0
