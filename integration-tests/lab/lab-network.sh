# Does what Docker does not do for a network without internet access.
set -eu
access=$(ip -o address show to 198.18.1.0/24 | awk '{print $2}')
ip link set "$access" down
ip link set "$access" name access0
ip link set access0 up
# Linux removes the IPv6 address when an interface goes down.
address=$(ip -o -4 address show access0 | awk '{split($4, a, /[.\/]/); print a[4]}')
ip address replace "2001:db8:1::$address/64" dev access0 nodad
ip route replace default via "$VIA4"
ip -6 route replace default via "$VIA6"
