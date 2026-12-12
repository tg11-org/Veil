# Does what Docker does not do for a network without internet access.
set -eu
# Docker can swap eth0 and eth1 when a container restarts. Firewall rules name
# the interface, so every network gets a fixed name, as on a real server.
fix() { # fix NAME IPV4-PREFIX IPV6-PREFIX
  old=$(ip -o -4 address show to "$2.0/24" | awk '{print $2}')
  [ -n "$old" ] || return 0
  ip link set "$old" down
  ip link set "$old" name "$1"
  ip link set "$1" up
  # Linux removes the IPv6 address when an interface goes down.
  host=$(ip -o -4 address show "$1" | awk '{split($4, a, /[.\/]/); print a[4]}')
  ip address replace "$3::$host/64" dev "$1" nodad
}
fix access0 198.18.1 2001:db8:1
fix internet0 198.18.2 2001:db8:2
ip route replace default via "$VIA4"
ip -6 route replace default via "$VIA6"
