#!/usr/bin/env python3
"""Prototype, not for real use: tells the devices of a group where the others are.

Runs on the gateway next to Relay. It listens only on the tunnel address, so
WireGuard has already proven who asks: the source address belongs to one key.
Groups come from relay.toml, read again for every question.

Only devices that ask are told about each other. A device that does not run the
agent, such as a phone with the WireGuard app, is never mentioned to anyone.
"""

import argparse
import ipaddress
import json
import socketserver
import subprocess
import threading
import time
import tomllib

MAX_QUESTION = 16384
MAX_LOCAL = 4


def usable_local(text, tunnel_networks):
    """Whether this can be a device's place in a home network. Without this
    check, a device could make the others send packets to any address."""
    try:
        host, port = text.rsplit(":", 1)
        host = ipaddress.IPv4Address(host)
        return (any(host in ipaddress.ip_network(net) for net in
                    ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
                and not any(host in net for net in tunnel_networks if net.version == 4)
                and 0 < int(port) < 65536)
    except (AttributeError, ValueError):
        return False


class Coordinator:
    def __init__(self, options):
        self.options = options
        self.reports = {}  # key -> {"time", "local", "heard"}
        self.pairs = {}  # {key, key} -> when both switch to the direct path
        self.lock = threading.Lock()

    def endpoints(self):
        """Where the gateway receives each client from, if it is connected."""
        dump = subprocess.run(["wg", "show", self.options.interface, "dump"],
                              capture_output=True, text=True, check=True, timeout=5).stdout
        found = {}
        for line in dump.splitlines()[1:]:
            key, _, endpoint, _, handshake, *_ = line.split("\t")
            if endpoint != "(none)" and time.time() - int(handshake) < 180:
                found[key] = endpoint
        return found

    def answer(self, source, question):
        with open(self.options.config, "rb") as file:
            config = tomllib.load(file)
        networks = [ipaddress.ip_interface(address).network
                    for address in config["interface"]["addresses"]]
        peers = config.get("peer", [])
        source = ipaddress.ip_address(source)
        me = next((peer for peer in peers if any(
            source in ipaddress.ip_network(net) for net in peer["allowed_ips"])), None)
        if me is None or not me.get("group"):
            return {"devices": []}

        local = [text for text in question.get("local", [])[:MAX_LOCAL]
                 if usable_local(text, networks)]
        now = time.monotonic()
        endpoints = self.endpoints()
        devices = []
        with self.lock:
            self.reports[me["public_key"]] = {
                "time": now, "local": local, "heard": set(question.get("heard", []))}
            for other in peers:
                key = other["public_key"]
                report = self.reports.get(key)
                if (other is me or other.get("group") != me["group"] or key not in endpoints
                        or me["public_key"] not in endpoints
                        or report is None or now - report["time"] > 4 * self.options.interval):
                    self.pairs.pop(frozenset((key, me["public_key"])), None)
                    continue
                public = endpoints[key]
                # Two devices behind the same router. Many routers do not pass
                # packets from the inside to their own public address.
                same_place = (public.rsplit(":", 1)[0]
                              == endpoints[me["public_key"]].rsplit(":", 1)[0])
                devices.append({
                    "key": key,
                    "addresses": other["allowed_ips"],
                    "endpoints": [*(report["local"] if same_place else []), public],
                    "direct_in": self.direct_in(me["public_key"], key, now),
                })
        return {"devices": devices}

    def direct_in(self, one, other, now):
        """Seconds until both use the direct path, or None. WireGuard drops
        packets that arrive on a path which the receiver does not use for that
        address, so both have to switch at the same moment."""
        pair = frozenset((one, other))
        if other in self.reports[one]["heard"] and one in self.reports[other]["heard"]:
            switch = self.pairs.setdefault(pair, now + 2 * self.options.interval)
            return max(0, switch - now)
        self.pairs.pop(pair, None)
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/etc/veilrelay/relay.toml")
    parser.add_argument("--interface", default="veilrelay0")
    parser.add_argument("--listen", required=True, help="the gateway's tunnel address")
    parser.add_argument("--port", type=int, default=7765)
    parser.add_argument("--interval", type=float, default=2)
    options = parser.parse_args()
    coordinator = Coordinator(options)

    class Handler(socketserver.StreamRequestHandler):
        timeout = 5

        def handle(self):
            try:
                question = json.loads(self.rfile.readline(MAX_QUESTION))
                reply = coordinator.answer(self.client_address[0], question)
                self.wfile.write(json.dumps(reply).encode() + b"\n")
            except Exception as error:  # No answer makes the devices use the gateway.
                print(f"no answer: {type(error).__name__}: {error}", flush=True)

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    Server((options.listen, options.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
