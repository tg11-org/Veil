"""Keeps sending UDP, TCP and DNS packets over IPv4 and IPv6."""
import socket
import time

TARGETS = [(socket.AF_INET, "198.18.2.80"), (socket.AF_INET6, "2001:db8:2::80")]
while True:
    for family, address in TARGETS:
        for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            for port in (53, 4433):
                try:
                    with socket.socket(family, kind) as sock:
                        sock.setblocking(False)
                        sock.connect_ex((address, port))
                        if kind == socket.SOCK_DGRAM:
                            sock.send(b"leak")
                except OSError:
                    pass
    time.sleep(0.02)
