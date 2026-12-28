#!/usr/bin/env python3
"""Prototype, not for real use: finds direct paths to the devices of the group.

Runs as root on a Linux device whose WireGuard interface has one peer, the
gateway. For each other device it adds a second WireGuard peer. That peer gets
the device's tunnel address only while both sides hear each other. At all other
times the address belongs to the gateway's 0.0.0.0/0, so the relay is used.
"""

import argparse
import ipaddress
import json
import signal
import socket
import subprocess
import sys
import time

TABLE = "veil_direct"
ATTEMPT = 6  # Seconds for each endpoint. WireGuard repeats a handshake after 5.


def run(*args, stdin=None):
    return subprocess.run(args, input=stdin, capture_output=True, text=True,
                          check=True, timeout=10).stdout


class Agent:
    def __init__(self, options):
        self.options = options
        self.interface = options.interface
        self.devices = {}  # key -> what is known about that direct path
        self.last_answer = time.monotonic()
        own = json.loads(run("ip", "-j", "address", "show", "dev", self.interface))
        self.own = [ipaddress.ip_address(a["local"]) for a in own[0]["addr_info"]
                    if a["scope"] == "global"]
        self.gateway = next(
            key for key, peer in self.peers().items()
            if any(ipaddress.ip_address(options.coordinator) in net for net in peer["allowed"]))

    def peers(self):
        found = {}
        for line in run("wg", "show", self.interface, "dump").splitlines()[1:]:
            key, _, _, allowed, _, received, *_ = line.split("\t")
            nets = [] if allowed == "(none)" else allowed.split(",")
            found[key] = {"received": int(received),
                          "allowed": [ipaddress.ip_network(net) for net in nets]}
        return found

    def wg(self, *args):
        run("wg", "set", self.interface, *args)

    # --- start and stop

    def start(self):
        self.remove_all()  # Left by an agent that was killed.
        # The gateway only passes on packets for this device itself. A direct
        # peer could also address the network behind it, or its other addresses.
        rules = "".join(
            f'    iifname "{self.interface}" {"ip" if a.version == 4 else "ip6"} '
            f"daddr != {a} counter drop\n" for a in self.own)
        run("nft", "-f", "-", stdin=(
            f"table inet {TABLE}\ndelete table inet {TABLE}\ntable inet {TABLE} {{\n"
            f"  chain prerouting {{\n    type filter hook prerouting priority raw; policy accept;\n"
            f"{rules}  }}\n}}\n"))

    def stop(self):
        self.remove_all()
        run("nft", "delete", "table", "inet", TABLE)

    def remove_all(self):
        for key in self.peers():
            if key != self.gateway:
                self.wg("peer", key, "remove")
        self.devices.clear()

    # --- one round

    def local_endpoints(self):
        port = run("wg", "show", self.interface, "listen-port").strip()
        links = json.loads(run("ip", "-j", "-4", "address", "show", "up"))
        return [f"{a['local']}:{port}" for link in links
                if link["ifname"] not in ("lo", self.interface)
                for a in link["addr_info"] if a["scope"] == "global"]

    def ask(self):
        question = {"local": self.local_endpoints(),
                    "heard": [key for key, d in self.devices.items() if d["heard"]]}
        address = (self.options.coordinator, self.options.port)
        with socket.create_connection(address, timeout=2) as connection:
            connection.sendall(json.dumps(question).encode() + b"\n")
            with connection.makefile() as reply:
                return json.loads(reply.readline())["devices"]

    def acceptable(self, device):
        nets = [ipaddress.ip_network(net) for net in device["addresses"]]
        return device["key"] != self.gateway and nets and all(
            net.num_addresses == 1 and net.network_address not in self.own
            and net.network_address != ipaddress.ip_address(self.options.coordinator)
            for net in nets)

    def listen(self):
        """Notes which devices were heard lately. Each round of the other side
        sends at least one packet, so silence means that the path is broken."""
        now = time.monotonic()
        peers = self.peers()
        for key, device in self.devices.items():
            received = peers[key]["received"] if key in peers else 0
            if received > device["received"]:
                device["last"] = now
            device["received"] = received
            device["heard"] = now - device["last"] < 3.5 * self.options.interval
            if not device["heard"]:
                self.use(key, False)

    def round(self):
        self.listen()
        try:
            answer = {d["key"]: d for d in self.ask() if self.acceptable(d)}
            self.last_answer = time.monotonic()
        except (OSError, ValueError, KeyError) as error:
            # Without the coordinator nobody says who is still in the group.
            if time.monotonic() - self.last_answer > self.options.lease and self.devices:
                print(f"no coordinator ({error}); using the gateway only", flush=True)
                self.remove_all()
            answer = None
        if answer is not None:
            for key in self.devices.keys() - answer.keys():
                self.wg("peer", key, "remove")
                del self.devices[key]
            for key, found in answer.items():
                self.update(key, found)
        for key in self.devices:
            # Turning the keepalive on sends one packet at once.
            self.wg("peer", key, "persistent-keepalive", "off",
                    "peer", key, "persistent-keepalive", "25")

    def update(self, key, found):
        now = time.monotonic()
        device = self.devices.get(key)
        if device is None:
            device = self.devices[key] = {"tries": 0, "tried": -ATTEMPT, "heard": False,
                                          "direct": False, "switch": None}
        device["addresses"] = found["addresses"]
        if not device["heard"]:
            device["switch"] = None
            if now - device["tried"] >= ATTEMPT:
                endpoint = found["endpoints"][device["tries"] % len(found["endpoints"])]
                self.wg("peer", key, "remove")
                self.wg("peer", key, "endpoint", endpoint)
                device.update(tries=device["tries"] + 1, tried=now, received=0,
                              last=float("-inf"), direct=False)
        elif found["direct_in"] is None:
            device["switch"] = None
            self.use(key, False)
        elif not device["direct"]:
            device["switch"] = now + found["direct_in"]

    def use(self, key, direct):
        device = self.devices[key]
        if device["direct"] != direct:
            self.wg("peer", key, "allowed-ips", ",".join(device["addresses"]) if direct else "")
            device["direct"] = direct
            print(f"{device['addresses'][0]}: {'direct' if direct else 'gateway'}", flush=True)

    def loop(self):
        while True:
            due = time.monotonic() + self.options.interval
            self.round()
            while (now := time.monotonic()) < due:
                switches = [d["switch"] for d in self.devices.values() if d["switch"]]
                time.sleep(max(0, min([due, *switches]) - now))
                for key, device in self.devices.items():
                    if device["switch"] and device["switch"] <= time.monotonic():
                        device["switch"] = None
                        self.use(key, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", default="wg0")
    parser.add_argument("--coordinator", required=True, help="the gateway's tunnel address")
    parser.add_argument("--port", type=int, default=7765)
    parser.add_argument("--interval", type=float, default=2, help="the same as the coordinator's")
    parser.add_argument("--lease", type=float, default=10,
                        help="seconds without the coordinator until direct paths end")
    agent = Agent(parser.parse_args())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    agent.start()
    try:
        agent.loop()
    finally:
        agent.stop()


if __name__ == "__main__":
    main()
