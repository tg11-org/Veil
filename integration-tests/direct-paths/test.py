#!/usr/bin/env python3
"""Tests direct paths in network namespaces, with the real veilrelay and the
agent of veil-direct. Its Windows parts are tested in direct/tests/windows.

Run it only through test.sh. The container has no network. This builds one:

  home1 (router): pc, laptop, printer      home2 (router): phone, stranger
  mobile (router that picks a new port for each destination): tablet
  internet: connects the three routers and the gateway

pc, laptop, phone and tablet are in one group, and stranger is in another. A
packet through the gateway arrives with a TTL of 63, and a direct one with 64.
"""

import pathlib
import re
import subprocess
import sys
import time
import unittest

WORK = pathlib.Path("/work")
CONFIG = WORK / "relay.toml"
GATEWAY = "192.0.2.2"
ROUTERS = {"home1": "198.51.100", "home2": "203.0.113", "mobile": "198.18.5"}
DEVICES = {  # name: (router, tunnel number, group)
    "pc": ("home1", 2, "home"), "laptop": ("home1", 3, "home"),
    "phone": ("home2", 4, "home"), "stranger": ("home2", 5, "other"),
    "tablet": ("mobile", 6, "home"),
}


def sh(*args, check=True, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, timeout=30, **kwargs)
    if check and result.returncode:
        raise RuntimeError(f"{args} failed:\n{result.stdout}{result.stderr}")
    return result.stdout


def ns(name, *args, **kwargs):
    return sh("nsenter", f"--net=/run/netns/{name}", *args, **kwargs)


def nft(name, rules):
    ns(name, "nft", "-f", "-", input=rules)


def wait_for(condition, what, seconds=25):
    started = time.monotonic()
    while time.monotonic() < started + seconds:
        if condition():
            return time.monotonic() - started
        time.sleep(0.1)
    for name in ("pc", "phone"):  # The only two that the longer tests use.
        log = WORK / f"{name}.log"
        print(f"--- {name}\n{log.read_text() if log.exists() else ''}"
              + ns(name, "sh", "-c", "for i in endpoints allowed-ips transfer latest-handshakes; "
                   "do wg show wg0 $i; done", check=False), file=sys.stderr)
    raise AssertionError(f"timed out: {what}")


def add_namespace(name, forward=False):
    sh("ip", "netns", "add", name)
    sh("ip", "-n", name, "link", "set", "lo", "up")
    ns(name, "sysctl", "-qw", "net.ipv6.conf.all.disable_ipv6=0",
       "net.ipv6.conf.default.disable_ipv6=0", f"net.ipv4.ip_forward={int(forward)}")


def cable(left, left_if, left_address, right, right_if, right_address):
    sh("ip", "link", "add", left_if, "netns", left, "type", "veth",
       "peer", "name", right_if, "netns", right)
    for name, interface, address in ((left, left_if, left_address), (right, right_if, right_address)):
        if address:
            sh("ip", "-n", name, "address", "add", address, "dev", interface)
        sh("ip", "-n", name, "link", "set", interface, "up")


def build():
    WORK.mkdir()
    add_namespace("internet", forward=True)
    add_namespace("gateway")
    cable("gateway", "eth0", f"{GATEWAY}/24", "internet", "gateway", "192.0.2.1/24")
    sh("ip", "-n", "gateway", "route", "add", "default", "via", "192.0.2.1")
    for number, (router, network) in enumerate(ROUTERS.items(), 1):
        add_namespace(router, forward=True)
        cable(router, "wan", f"{network}.2/24", "internet", router, f"{network}.1/24")
        sh("ip", "-n", router, "route", "add", "default", "via", f"{network}.1")
        sh("ip", "-n", router, "link", "add", "lan", "type", "bridge")
        sh("ip", "-n", router, "address", "add", f"192.168.{number}.1/24", "dev", "lan")
        sh("ip", "-n", router, "link", "set", "lan", "up")
        # Like a home router: nothing comes in that nobody inside asked for.
        nft(router, f"""table inet router {{
          chain input {{ type filter hook input priority filter; policy accept;
            iifname "wan" ct state new drop
          }}
          chain forward {{ type filter hook forward priority filter; policy accept;
            iifname "wan" ct state new drop
          }}
          chain nat {{ type nat hook postrouting priority srcnat; policy accept;
            oifname "wan" masquerade {"random,fully-random" if router == "mobile" else ""}
          }}
        }}""")

    def plug(name, router, host):
        number = list(ROUTERS).index(router) + 1
        add_namespace(name)
        cable(name, "eth0", f"192.168.{number}.{host}/24", router, name, None)
        sh("ip", "-n", router, "link", "set", name, "master", "lan")
        sh("ip", "-n", name, "route", "add", "default", "via", f"192.168.{number}.1")

    plug("printer", "home1", 50)
    public = {}
    for name in ("gateway", *DEVICES):
        key = sh("wg", "genkey")
        (WORK / f"{name}.key").write_text(key)
        (WORK / f"{name}.key").chmod(0o600)
        public[name] = sh("wg", "pubkey", input=key).strip()

    CONFIG.write_text(f"""schema_version = 1
[interface]
addresses = ["10.77.0.1/24", "fd77::1/64"]
public_endpoint = "{GATEWAY}:51820"
private_key_file = "/work/gateway.key"
[direct]
enabled = true
""")
    for name, (router, number, group) in DEVICES.items():
        relay("peer", "add", name, "--public-key", public[name], "--group", group)
    relay("up")
    for name, (router, number, _) in DEVICES.items():
        plug(name, router, 8 + number)
        # The same as wg-quick with a full tunnel.
        ns(name, "sysctl", "-qw", "net.ipv4.conf.all.src_valid_mark=1")
        sh("ip", "-n", name, "link", "add", "wg0", "type", "wireguard")
        ns(name, "wg", "set", "wg0", "private-key", f"/work/{name}.key", "fwmark", "51820",
           "listen-port", str(40000 + number), "peer", public["gateway"],
           "endpoint", f"{GATEWAY}:51820", "allowed-ips", "0.0.0.0/0,::/0")
        for address in (f"10.77.0.{number}/32", f"fd77::{number}/128"):
            sh("ip", "-n", name, "address", "add", address, "dev", "wg0")
        sh("ip", "-n", name, "link", "set", "wg0", "mtu", "1420", "up")
        for family in ("-4", "-6"):
            sh("ip", "-n", name, family, "route", "add", "default", "dev", "wg0", "table", "51820")
            sh("ip", "-n", name, family, "rule", "add", "not", "fwmark", "51820", "table", "51820")
            sh("ip", "-n", name, family, "rule", "add", "table", "main", "suppress_prefixlength", "0")
    for name in DEVICES:
        wait_for(lambda: ttl(name, "10.77.0.1"), f"{name} to connect")
    return public


def relay(*args):
    return ns("gateway", "veilrelay", "-c", str(CONFIG), *args)


def address(name, v6=False):
    return f"{'fd77::' if v6 else '10.77.0.'}{DEVICES[name][1]}"


def ttl(source, target):
    found = re.search(r"ttl=(\d+)", ns(source, "ping", "-c1", "-W1", target, check=False))
    return found and int(found[1])


def direct(one, other):
    return ttl(one, address(other)) == 64 and ttl(other, address(one)) == 64


def relayed(one, other):
    return ttl(one, address(other)) == 63 and ttl(other, address(one)) == 63


def block(*routes):
    """Stops UDP between routers, in the given directions. The gateway stays reachable."""
    rules = "".join(f"ip saddr {ROUTERS[a]}.0/24 ip daddr {ROUTERS[b]}.0/24 drop\n" for a, b in routes)
    nft("internet", f"""table ip broken
      delete table ip broken
      table ip broken {{ chain forward {{ type filter hook forward priority filter; policy accept;
        {rules}
      }}
      }}""")


class Pings:
    """Ten pings per second, to find how long a device was unreachable."""

    def __init__(self, test, source, target):
        self.process = subprocess.Popen(
            ["nsenter", f"--net=/run/netns/{source}", "ping", "-i0.1", "-W1", "-n", address(target)],
            stdout=subprocess.PIPE, text=True)
        test.addCleanup(self.process.kill)

    def longest_gap(self):
        self.process.send_signal(2)
        output = self.process.communicate(timeout=10)[0]
        got = [int(n) for n in re.findall(r"icmp_seq=(\d+) ttl", output)]
        sent = int(re.search(r"(\d+) packets transmitted", output)[1])
        points = [0, *got, sent]
        return max(b - a - 1 for a, b in zip(points, points[1:])) / 10


class DirectTest(unittest.TestCase):
    public = {}

    def setUp(self):
        if not self.public:  # Building it takes most of the time.
            started = time.monotonic()
            self.public.update(build())
            print(f"built the network in {time.monotonic() - started:.0f} s", file=sys.stderr)
        self.running = {}
        self.addCleanup(self.clean_up)
        self.start_coordinator()

    def clean_up(self):
        ended = [name for name, process in self.running.items() if process.poll() is not None]
        for name in list(self.running):
            self.end(name)
        for name in DEVICES:
            for key in self.peers(name):  # Left by agents that were killed.
                ns(name, "wg", "set", "wg0", "peer", key, "remove")
        block()
        relay("peer", "group", "phone", "home")
        for name in ended:
            print(f"--- {name} ended:\n{(WORK / f'{name}.log').read_text()}", file=sys.stderr)
        self.assertEqual(ended, [], "programs that ended by themselves")

    def spawn(self, name, *args):
        with open(WORK / f"{name}.log", "a") as log:
            self.running[name] = subprocess.Popen(
                ["nsenter", f"--net=/run/netns/{name}", *args], stdout=log, stderr=log)

    def start_coordinator(self):
        self.spawn("gateway", "veilrelay", "-c", CONFIG, "direct", "--interval", "1")

    def agents(self, *names):
        for name in names:
            router, number, _ = DEVICES[name]
            home = f"192.168.{list(ROUTERS).index(router) + 1}.{8 + number}:{40000 + number}"
            self.spawn(name, "test_agent", "wg", "wg0", "10.77.0.1", address(name), home,
                       "10.77.0.1:7765", WORK / f"{name}.json")

    def end(self, name, kill=False):
        process = self.running.pop(name)
        process.kill() if kill else process.terminate()
        process.wait(10)

    def peers(self, name):
        """The direct peers of a device: key -> (endpoint, allowed addresses)."""
        lines = ns(name, "wg", "show", "wg0", "dump").splitlines()[1:]
        fields = (line.split("\t") for line in lines)
        return {f[0]: (f[2], f[3]) for f in fields if f[0] != self.public["gateway"]}


class Paths(DirectTest):
    def test_different_homes(self):
        self.assertTrue(relayed("pc", "phone"))
        self.agents("pc", "phone")
        seconds = wait_for(lambda: direct("pc", "phone"), "a direct path between two homes")
        print(f"direct after {seconds:.1f} s", file=sys.stderr)
        self.assertEqual(self.peers("pc")[self.public["phone"]][0], "203.0.113.2:40004")
        self.assertTrue(ns("pc", "ping", "-c1", "-W1", address("phone", v6=True)))
        # Everything else still uses the gateway.
        self.assertEqual(ttl("pc", "10.77.0.1"), 64)


class SameHome(DirectTest):
    def test_same_home(self):
        self.agents("pc", "laptop")
        wait_for(lambda: direct("pc", "laptop"), "a direct path at home")
        self.assertEqual(self.peers("pc")[self.public["laptop"]][0], "192.168.1.11:40003")


class NoPath(DirectTest):
    def test_difficult_router_uses_the_gateway(self):
        self.agents("pc", "tablet")
        pings = Pings(self, "pc", "tablet")
        time.sleep(20)
        self.assertIn(self.public["tablet"], self.peers("pc"), "it has to try")
        self.assertTrue(relayed("pc", "tablet"))
        self.assertLess(pings.longest_gap(), 0.3, "trying must not disturb the relay")

    def test_device_without_an_agent_uses_the_gateway(self):
        self.agents("laptop")
        time.sleep(5)
        self.assertTrue(relayed("laptop", "phone"))
        self.assertEqual(self.peers("phone"), {})
        self.assertNotIn(self.public["phone"], self.peers("laptop"), "nobody learns where it is")


class Groups(DirectTest):
    def test_only_the_same_group(self):
        self.agents("pc", "phone", "stranger")
        wait_for(lambda: direct("pc", "phone"), "a direct path")
        for name in ("pc", "phone"):
            self.assertIsNone(ttl("stranger", address(name)))
            self.assertIsNone(ttl(name, address("stranger")))
            self.assertNotIn(self.public["stranger"], self.peers(name))
        self.assertEqual(self.peers("stranger"), {})

        # A device that leaves the group, and does not cooperate: its agent is
        # gone, and it keeps its side of the direct path.
        self.end("phone", kill=True)
        self.assertIn(self.public["pc"], self.peers("phone"))
        relay("peer", "group", "phone", "--none")
        seconds = wait_for(lambda: self.public["phone"] not in self.peers("pc"), "the end", 5)
        print(f"access ended after {seconds:.1f} s", file=sys.stderr)
        for _ in range(3):
            self.assertIsNone(ttl("phone", address("pc")))
            self.assertIsNone(ttl("pc", address("phone")))


class Broken(DirectTest):
    def test_falls_back_and_recovers(self):
        self.agents("pc", "phone")
        pings = Pings(self, "pc", "phone")
        wait_for(lambda: direct("pc", "phone"), "a direct path")
        gap = pings.longest_gap()
        print(f"switch to direct: {gap} s lost", file=sys.stderr)
        self.assertLessEqual(gap, 0.5)
        both = (("home1", "home2"), ("home2", "home1"))
        for what, routes in (("both ways", both), ("one way", both[:1])):
            pings = Pings(self, "pc", "phone")
            block(*routes)
            wait_for(lambda: relayed("pc", "phone"), f"the gateway, broken {what}")
            gap = pings.longest_gap()
            print(f"broken {what}: {gap} s without a connection", file=sys.stderr)
            self.assertLess(gap, 8)
            block()
            wait_for(lambda: direct("pc", "phone"), "the direct path to return")


class Failures(DirectTest):
    def test_programs_that_stop(self):
        self.agents("pc", "phone")
        wait_for(lambda: direct("pc", "phone"), "a direct path")
        self.end("gateway")
        # Longer than the lease, because nobody can say who is in the group.
        wait_for(lambda: relayed("pc", "phone"), "the gateway without a coordinator", 25)
        self.assertEqual((self.peers("pc"), self.peers("phone")), ({}, {}))
        self.start_coordinator()
        wait_for(lambda: direct("pc", "phone"), "the direct path to return")

        self.end("phone", kill=True)
        time.sleep(6)
        # A known limit: phone still sends directly, and pc no longer accepts it.
        self.assertFalse(direct("pc", "phone") or relayed("pc", "phone"))
        self.agents("phone")
        wait_for(lambda: direct("pc", "phone"), "a restarted agent")


class Restarts(DirectTest):
    def test_restarts_on_the_server_are_not_noticed(self):
        self.agents("pc", "phone")
        wait_for(lambda: direct("pc", "phone"), "a direct path")
        for what in ("coordinator", "gateway"):
            pings = Pings(self, "pc", "phone")
            self.end("gateway")
            if what == "gateway":
                relay("down")
                relay("up")
            self.start_coordinator()
            time.sleep(12)  # Longer than a device keeps its path without an answer.
            gap = pings.longest_gap()
            print(f"restart of the {what}: {gap} s lost", file=sys.stderr)
            self.assertLess(gap, 0.5)
            self.assertTrue(direct("pc", "phone"))

    def test_idle_devices_are_reachable_after_a_restart(self):
        relay("down")
        relay("up")
        # No agents, and neither device has sent anything since.
        seconds = wait_for(lambda: relayed("pc", "phone"), "both devices", 10)
        print(f"reachable {seconds:.1f} s after a restart", file=sys.stderr)


class Moves(DirectTest):
    def test_another_network(self):
        self.agents("pc", "phone")
        wait_for(lambda: direct("pc", "phone"), "a direct path")
        pings = Pings(self, "pc", "phone")
        for command in (("address", "del", "192.168.1.10/24", "dev", "eth0"),
                        ("address", "add", "192.168.1.77/24", "dev", "eth0"),
                        ("route", "replace", "default", "via", "192.168.1.1")):
            sh("ip", "-n", "pc", *command)
        # Forgets the old source address. Only wireguard-go needs this.
        ns("pc", "wg", "set", "wg0", "listen-port", "40002")
        wait_for(lambda: direct("pc", "phone"), "the direct path to return", 40)
        gap = pings.longest_gap()
        print(f"another address: {gap} s lost", file=sys.stderr)
        self.assertLess(gap, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
