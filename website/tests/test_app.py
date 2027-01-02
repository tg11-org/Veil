import json
import re
import socket
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from veilsite import app as appmod
from veilsite import db as dbmod
from veilsite.db import Database
from veilsite.gateway import Gateway, GatewayError, NewPeer, peer_name, valid_group, valid_hostname, valid_public_key
from veilsite.settings import Settings

KEY = "4PnKGiTZjVg/9s1UbZudrWdVj7aGUO4RYIkp0AgKkzE="
KEY2 = "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="
GW_KEY = "HIgo9xNzJMWLKASShiTqIybxZ0U3wGLiUeJ1PKf8ykw="
ADMIN = "237abcff-0000-0000-0000-000000000000"


class FakeGateway:
    def __init__(self):
        self.peers = {}
        self.groups = {}
        self.hostnames = {}
        self.fail = None

    def status(self):
        if self.fail:
            raise GatewayError(self.fail)
        return {"state": "running", "interface": "veilrelay0", "version": "0.2.0",
                "peers": [{"name": n, "group": self.groups.get(n),
                           "hostname": self.hostnames.get(n), "connected": True, "received_bytes": 2048,
                           "sent_bytes": 10, "seconds_since_handshake": 30}
                          for n in self.peers]}

    def health(self):
        raise GatewayError("unknown action")

    def add(self, name, key, group=None):
        if self.fail:
            raise GatewayError(self.fail)
        self.peers[name] = key
        self.groups[name] = group
        return NewPeer(name=name, address=f"10.77.0.{len(self.peers) + 2}/32",
                       gateway_public_key=GW_KEY)

    def set_group(self, name, group):
        if self.fail:
            raise GatewayError(self.fail)
        assert name in self.peers
        self.groups[name] = group

    def set_hostname(self, name, hostname):
        if self.fail:
            raise GatewayError(self.fail)
        if name not in self.peers:
            raise GatewayError(f"there is no peer {name}")
        self.hostnames[name] = hostname

    def rename_group(self, group, new):
        if self.fail:
            raise GatewayError(self.fail)
        if new in self.groups.values():
            raise GatewayError(f"there is already a group named {new}")
        self.groups = {n: new if g == group else g for n, g in self.groups.items()}

    def remove_group(self, group):
        if self.fail:
            raise GatewayError(self.fail)
        self.groups = {n: None if g == group else g for n, g in self.groups.items()}

    def remove(self, name):
        self.peers.pop(name)


class FakeOidc:
    def __init__(self, sub=ADMIN):
        self.sub = sub

    def start(self):
        return "https://accounts.example/authorize?x=1", {"state": "s1", "nonce": "n", "verifier": "v"}

    def finish(self, pending, *, code, state):
        assert pending["state"] == state
        return {"sub": self.sub, "preferred_username": "gage"}


@pytest.fixture
def env(tmp_path):
    settings = Settings(secret_key="x" * 40, database=str(tmp_path / "db.sqlite3"),
                        base_url="http://testserver", admin_subs=frozenset({ADMIN}),
                        min_form_seconds=0)
    gateway = FakeGateway()
    oidc = FakeOidc()
    client = TestClient(appmod.create_app(settings, gateway=gateway, oidc=oidc))
    return client, gateway, oidc


def stamp(client):
    page = client.get("/").text
    return re.search(r'name="stamp" value="([^"]+)"', page).group(1)


def join(client, **fields):
    data = {"name": "Dana", "email": "dana@example.com", "device": "Android",
            "reason": "Travel", "stamp": stamp(client)}
    data.update(fields)
    return client.post("/request", data=data, follow_redirects=False)


def set_up(client, url, key=KEY):
    """What the browser does on the settings link."""
    return client.post(url + "/key", data={"public_key": key}, follow_redirects=True)


def link_in(text):
    return re.search(r"http://testserver(/status/[A-Za-z0-9_-]+)", text).group(1)


def add(client, csrf, **fields):
    data = {"csrf": csrf, "name": "Phone", "device": "Android", **fields}
    return client.post("/admin/devices", data=data, follow_redirects=True)


def login(client):
    r = client.get("/admin/login", follow_redirects=False)
    assert r.status_code == 303
    r = client.get("/admin/callback?code=c&state=s1", follow_redirects=False)
    assert r.headers["location"] == "/admin"
    page = client.get("/admin").text
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def test_public_page_and_headers(env):
    client, _, _ = env
    r = client.get("/")
    assert r.status_code == 200
    assert "Request to join" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"


def test_request_flow_and_approval(env):
    client, gateway, _ = env
    r = join(client)
    assert r.status_code == 303
    status_url = r.headers["location"]
    page = client.get(status_url)
    assert "Waiting for review" in page.text
    assert page.headers["cache-control"] == "no-store"

    csrf = login(client)
    admin = client.get("/admin").text
    assert "Dana" in admin and "veilrelay0" in admin

    r = client.post("/admin/requests/1/approve", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    assert gateway.peers == {}
    assert "Not set up yet" in client.get("/admin").text
    page = client.get(status_url).text
    assert 'id="setup"' in page and "/static/setup.js?v=" in page

    page = set_up(client, status_url).text
    assert gateway.peers == {"web-1-dana": KEY}
    assert "Approved" in page and GW_KEY in page and f'data-public-key="{KEY}"' in page and "10.77.0.3/32" in page
    assert "relay0.tg11.org:51820" in page and "::/0" in page

    r = client.post("/admin/requests/1/revoke", data={"csrf": csrf, "confirm": "yes"})
    assert gateway.peers == {}
    assert "Access ended" in client.get(status_url).text


def test_validation_honeypot_and_limits(env):
    client, _, _ = env
    r = join(client, email="nope")
    assert r.status_code == 400 and "email address" in r.text

    r = join(client, website="spam")
    assert r.status_code == 200 and "Request received" in r.text

    r = join(client, stamp="forged")
    assert r.status_code == 400 and "expired" in r.text

    assert join(client).status_code == 303
    r = join(client, email="dana@example.com")
    assert "already waiting" in r.text
    assert join(client, email="b@example.com").status_code == 303
    assert join(client, email="c@example.com").status_code == 303
    r = join(client, email="d@example.com")
    assert "Too many requests" in r.text


def test_large_requests_are_refused(env):
    client, _, _ = env
    form = {"Content-Type": "application/x-www-form-urlencoded"}

    def chunks():  # sent without a Content-Length
        for _ in range(20):
            yield b"a" * 5000
    for body in (b"name=" + b"a" * 70_000, b"a&" * 40_000, chunks()):
        assert client.post("/request", content=body, headers=form).status_code == 413
    # The largest form that can be valid, with four-byte characters.
    sent = join(client, name="\U0001f600" * 80, reason="\U0001f600" * 1000)
    assert sent.status_code == 303


def test_ipv6_senders_count_by_network(env):
    client, _, _ = env

    def send(number, ip):
        return client.post("/request", headers={"CF-Connecting-IP": ip}, data={
            "name": "Dana", "email": f"d{number}@example.com", "device": "Android",
            "reason": "Travel", "stamp": stamp(client)}, follow_redirects=False).status_code
    assert [send(n, f"2001:db8:1:2:{n}::9") for n in range(1, 5)] == [303, 303, 303, 400]
    assert send(5, "2001:db8:1:3::9") == 303
    assert [send(n, f"192.0.2.{n}") for n in range(6, 10)] == [303] * 4


def test_devices_with_access_stay_on_the_admin_page(tmp_path):
    database = Database(str(tmp_path / "db.sqlite3"))

    def create(name):
        return database.create(name=name, email="", device="Other", reason="x",
                               public_key=None, ip="192.0.2.1")[0].id
    database.approve(create("Mom"), by="gage", peer_name="web-1-mom", address="10.77.0.3/32",
                     gateway_public_key=GW_KEY)
    for number in range(250):
        database.deny(create(f"spam {number}"), by="gage")
    create("Dana")
    names = [request.name for request in database.all()]
    assert names[:3] == ["Dana", "Mom", "spam 249"]
    assert len(names) == 102


def test_setup_link_works_once_and_only_after_approval(env):
    client, gateway, _ = env
    url = join(client).headers["location"]
    assert "Waiting for review" in set_up(client, url).text
    assert gateway.peers == {}
    csrf = login(client)
    client.post("/admin/requests/1/approve", data={"csrf": csrf})

    r = set_up(client, url, "not-a-key")
    assert r.status_code == 400 and "not a WireGuard public key" in r.text
    gateway.fail = "secret detail"
    r = set_up(client, url)
    assert r.status_code == 400 and "could not add" in r.text and "secret detail" not in r.text
    gateway.fail = None
    assert GW_KEY in set_up(client, url).text

    # Whoever finds the link later cannot put their own device in its place.
    assert KEY2 not in set_up(client, url, KEY2).text
    assert gateway.peers == {"web-1-dana": KEY}


def test_link_never_shows_or_stores_a_private_key(env, tmp_path):
    client, _, _ = env
    url = link_in(add(client, login(client)).text)
    page = set_up(client, url).text
    assert re.search(r'<span id="private-key">\(the key your app made\)</span>', page)
    assert "script-src 'self';" in client.get(url).headers["content-security-policy"]
    scripts = re.findall(r'src="(/static/[^"]+\.js[^"]*)"', page)
    assert len(scripts) == 4
    for script in scripts:
        r = client.get(script)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    names = [c[1] for c in sqlite3.connect(tmp_path / "db.sqlite3").execute(
        "PRAGMA table_info(requests)")]
    assert not [n for n in names if "private" in n or "secret" in n]


def test_access_removed_while_a_device_is_set_up(env):
    client, gateway, _ = env
    csrf = login(client)
    url = link_in(add(client, csrf).text)
    real = gateway.add

    def slow_add(*args):
        gateway.add = real
        client.post("/admin/requests/1/revoke", data={"csrf": csrf, "confirm": "yes"})
        return real(*args)

    gateway.add = slow_add
    assert "Access ended" in set_up(client, url).text
    assert gateway.peers == {}


def test_set_up_again(env):
    client, gateway, _ = env
    csrf = login(client)
    url = link_in(add(client, csrf, group="home").text)
    set_up(client, url)
    gateway.hostnames["web-1-phone"] = "phone"

    def reset(**data):
        return client.post("/admin/requests/1/reset", data={"csrf": csrf, **data},
                           follow_redirects=True).text

    assert "Tick the box" in reset()
    gateway.fail = "down"
    assert "did not remove the old device: down" in reset(confirm="yes")
    gateway.fail = None
    assert gateway.peers == {"web-1-phone": KEY}

    new = link_in(reset(confirm="yes"))
    assert gateway.peers == {} and client.get(url).status_code == 404
    gateway.groups.clear()
    gateway.hostnames.clear()
    set_up(client, new, KEY2)
    assert gateway.peers == {"web-1-phone": KEY2}
    assert gateway.groups == {"web-1-phone": "home"}
    assert gateway.hostnames == {"web-1-phone": "phone"}


def test_waiting_device_follows_its_group(env):
    client, gateway, _ = env
    csrf = login(client)
    gateway.peers["pc"], gateway.groups["pc"] = "k", "home"
    url = link_in(add(client, csrf, group="home").text)
    client.post("/admin/groups/rename", data={"csrf": csrf, "group": "home", "new": "family"})
    assert "in the group family" in client.get("/admin").text
    set_up(client, url)
    assert gateway.groups["web-1-phone"] == "family"


def test_old_database_is_upgraded(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = dbmod.SCHEMA.replace(",\n    setup_group TEXT,\n    setup_hostname TEXT", "")
    assert "setup_group" not in old
    with sqlite3.connect(path) as db:
        db.executescript(old)
        db.execute("INSERT INTO requests (created_at, name, email, device, reason, public_key,"
                   " token_hash, ip) VALUES ('2026', 'Mom', '', 'Android', 'x', ?, 'h', 'admin')",
                   (KEY,))
    for _ in range(2):
        assert dbmod.Database(str(path)).get(1).setup_group is None


def test_admin_requires_allowed_account(env):
    client, gateway, oidc = env
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"
    oidc.sub = "someone-else"
    client.get("/admin/login", follow_redirects=False)
    r = client.get("/admin/callback?code=c&state=s1")
    assert r.status_code == 403
    assert client.get("/admin", follow_redirects=False).status_code == 303
    join(client)
    r = client.post("/admin/requests/1/approve", data={"csrf": "x"})
    assert r.status_code == 403
    assert gateway.peers == {}


def test_csrf_is_checked(env):
    client, gateway, _ = env
    join(client)
    login(client)
    r = client.post("/admin/requests/1/approve", data={"csrf": "wrong"})
    assert r.status_code == 403
    r = client.post("/admin/devices", data={"csrf": "wrong", "name": "x",
                                            "device": "Android", "public_key": KEY})
    assert r.status_code == 403
    assert gateway.peers == {}


def test_admin_adds_a_device_directly(env):
    client, gateway, _ = env
    csrf = login(client)
    r = client.post("/admin/devices", data={"csrf": csrf, "name": "Sam's phone",
                                            "device": "iPhone or iPad", "public_key": KEY},
                    follow_redirects=True)
    assert gateway.peers == {"web-1-sam-s-phone": KEY}
    link = re.search(r"http://testserver(/status/[A-Za-z0-9_-]+)", r.text).group(1)
    page = client.get(link).text
    assert "Approved" in page and GW_KEY in page

    # A new link replaces the old one.
    r = client.post("/admin/requests/1/link", data={"csrf": csrf}, follow_redirects=True)
    new = re.search(r"http://testserver(/status/[A-Za-z0-9_-]+)", r.text).group(1)
    assert new != link
    assert client.get(link).status_code == 404
    assert client.get(new).status_code == 200


def test_admin_add_failure_leaves_nothing(env):
    client, gateway, _ = env
    csrf = login(client)
    gateway.fail = "no address is left"
    r = client.post("/admin/devices", data={"csrf": csrf, "name": "x",
                                            "device": "Linux", "public_key": KEY},
                    follow_redirects=True)
    assert "no address is left" in r.text
    gateway.fail = None
    assert "No requests yet" in client.get("/admin").text


def test_groups(env):
    client, gateway, _ = env
    csrf = login(client)

    def post(path, **data):
        return client.post(path, data={"csrf": csrf, **data}, follow_redirects=True).text

    device = {"name": "Phone", "device": "Android", "public_key": KEY}
    assert "A group name is" in post("/admin/devices", **device, group="not ok")
    assert gateway.peers == {}
    post("/admin/devices", **device, group=" Home ")
    assert gateway.groups == {"web-1-phone": "home"}

    # The person who asks to join cannot choose a group.
    link = join(client, group="home").headers["location"]
    assert "A group name is" in post("/admin/requests/2/approve", group="--none")
    assert "web-2-dana" not in gateway.peers
    post("/admin/requests/2/approve")
    set_up(client, link, KEY2)
    page = client.get("/admin").text
    assert gateway.groups["web-2-dana"] is None
    assert '<option value="home">' in page
    assert "home" not in client.get(link).text


def test_manage_groups(env):
    client, gateway, _ = env
    csrf = login(client)

    def post(action, **data):
        return client.post(f"/admin/groups/{action}", data={"csrf": csrf, **data},
                           follow_redirects=True).text

    assert "Groups</h2>" in client.get("/admin").text
    for name in ("iphone", "web-1-pc", "web-2-mom"):
        gateway.peers[name], gateway.groups[name] = "k", None

    assert "Choose at least one device" in post("create", group="home")
    assert "A group name is" in post("create", group="--none", peer="iphone")
    assert set(gateway.groups.values()) == {None}
    assert "Created the group home" in post("create", group=" Home ", peer=["iphone", "web-1-pc"])
    assert gateway.groups == {"iphone": "home", "web-1-pc": "home", "web-2-mom": None}
    assert "already a group home" in post("create", group="home", peer="web-2-mom")
    assert "no group other" in post("add", group="other", peer="web-2-mom")
    assert gateway.groups["web-2-mom"] is None

    post("add", group="home", peer="web-2-mom")
    assert gateway.groups["web-2-mom"] == "home"
    assert "Took web-2-mom out" in post("remove", group="home", peer="web-2-mom")
    assert gateway.groups["web-2-mom"] is None
    post("create", group="mom", peer="web-2-mom")
    assert "not in the group home any more" in post("remove", group="home", peer="web-2-mom")
    assert gateway.groups["web-2-mom"] == "mom"

    assert "A group name is" in post("rename", group="home", new="not ok")
    assert "already a group" in post("rename", group="home", new="mom")
    assert "Renamed" in post("rename", group="home", new="gage")
    assert gateway.groups == {"iphone": "gage", "web-1-pc": "gage", "web-2-mom": "mom"}
    assert "Tick the box" in post("delete", group="gage")
    assert gateway.groups["iphone"] == "gage"
    assert "Deleted" in post("delete", group="gage", confirm="yes")
    assert gateway.groups == {"iphone": None, "web-1-pc": None, "web-2-mom": "mom"}
    assert len(gateway.peers) == 3

    before = dict(gateway.groups)
    for action in ("create", "add", "remove", "rename", "delete"):
        r = client.post(f"/admin/groups/{action}", data={
            "csrf": "wrong", "group": "mom", "new": "x", "peer": "web-2-mom", "confirm": "yes"})
        assert r.status_code == 403
    assert client.post("/admin/groups/other", data={"csrf": csrf}).status_code == 404
    gateway.fail = "down"
    assert "did not finish the change: down" in post("delete", group="mom", confirm="yes")
    assert "Groups</h2>" not in client.get("/admin").text
    assert gateway.groups == before


def test_device_names(env):
    client, gateway, _ = env
    csrf = login(client)
    gateway.peers["iphone"], gateway.groups["iphone"] = "k", "home"

    def name(hostname, peer="iphone", token=csrf):
        return client.post("/admin/hostname", follow_redirects=True,
                           data={"csrf": token, "peer": peer, "hostname": hostname})

    assert "Named iphone phone.veil" in name(" Phone ").text
    assert gateway.hostnames == {"iphone": "phone"}
    assert 'name="hostname" value="phone"' in client.get("/admin").text
    name("mobile.veil")
    assert gateway.hostnames == {"iphone": "mobile"}
    for bad in ("a.b", "-a", "a-", "--none", "a b", "a" * 33):
        assert "A device name is" in name(bad).text, bad
    assert name("x", token="wrong").status_code == 403
    assert "no peer other" in name("x", peer="other").text
    assert gateway.hostnames == {"iphone": "mobile"}
    assert "Removed the name" in name("").text
    assert gateway.hostnames == {"iphone": None}


def test_gateway_error_is_shown(env):
    client, gateway, _ = env
    csrf = login(client)
    gateway.fail = "the gateway helper cannot be reached"
    assert "cannot be reached" in client.get("/admin").text


def test_peer_names_and_keys():
    assert peer_name(12, "Dana Smith") == "web-12-dana-smith"
    assert peer_name(3, "Zoë") == "web-3-zoe"
    assert peer_name(4, "!!!") == "web-4"
    assert len(peer_name(123456, "a" * 80)) <= 32
    assert all(map(valid_group, ("home", "a", "0-b", "a" * 32)))
    assert not any(map(valid_group, ("", "Home", "-a", "a b", "a\n", "é", "a" * 33)))
    assert all(map(valid_hostname, ("a", "phone", "my-pc", "a" * 32)))
    assert not any(map(valid_hostname, ("", "Pc", "-a", "a-", "a.b", "a\n", "a" * 33)))
    assert valid_public_key(KEY)
    assert not valid_public_key(KEY[:-1])
    assert not valid_public_key("A" * 42 + "B=")  # last character before = must be valid


# ------------------------------------------------------------ gateway helper

HELPER = Path(__file__).resolve().parents[1] / "helper" / "veilsite-gateway"


def run_helper(command, tmp_path, fake_output='{"ok":true,"data":{"state":"running"}}', code=0):
    fake = tmp_path / "veilrelay"
    log = tmp_path / "args"
    fake.write_text(f"#!/bin/sh\necho \"$@\" > {log}\necho '{fake_output}'\nexit {code}\n")
    fake.chmod(0o755)
    source = HELPER.read_text().replace('"/usr/bin/veilrelay"', repr(str(fake)))
    script = tmp_path / "helper.py"
    script.write_text(source)
    result = subprocess.run([sys.executable, str(script)], input=json.dumps(command) + "\n",
                            capture_output=True, text=True, timeout=30)
    args = log.read_text().strip() if log.exists() else None
    return json.loads(result.stdout), args


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
def test_helper_allows_only_known_commands(tmp_path):
    reply, args = run_helper({"action": "status"}, tmp_path)
    assert reply["ok"] and args == "--json status"

    reply, args = run_helper({"action": "add", "name": "web-3-dana", "public_key": KEY}, tmp_path)
    assert reply["ok"] and args == f"--json peer add web-3-dana --public-key {KEY}"

    add = {"action": "add", "name": "web-3-dana", "public_key": KEY}
    reply, args = run_helper({**add, "group": "home"}, tmp_path)
    assert reply["ok"] and args == f"--json peer add web-3-dana --public-key {KEY} --group home"
    for group, option in (("home", "home"), (None, "--none")):
        reply, args = run_helper({"action": "group", "name": "web-3-dana", "group": group}, tmp_path)
        assert reply["ok"] and args == f"--json peer group web-3-dana {option}"

    for command, expected in (
        ({"action": "group", "name": "iphone", "group": "home"}, "peer group iphone home"),
        ({"action": "hostname", "name": "iphone", "hostname": "phone"}, "peer hostname iphone phone"),
        ({"action": "hostname", "name": "iphone", "hostname": None}, "peer hostname iphone --none"),
        ({"action": "rename-group", "group": "home", "new": "gage"}, "group rename home gage"),
        ({"action": "remove-group", "group": "home"}, "group remove home"),
    ):
        reply, args = run_helper(command, tmp_path)
        assert reply["ok"] and args == f"--json {expected}"

    for bad in (
        {"action": "group", "name": "--config=/tmp/x", "group": "home"},
        {"action": "group", "name": "iphone\n", "group": "home"},
        {"action": "hostname", "name": "iphone", "hostname": "--config=/tmp/x"},
        {"action": "hostname", "name": "iphone", "hostname": "a.b"},
        {"action": "hostname", "name": "iphone", "hostname": "phone\n"},
        {"action": "hostname", "name": "--help", "hostname": "phone"},
        {"action": "rename-group", "group": "home"},
        {"action": "rename-group", "group": "home", "new": "--help"},
        {"action": "remove-group"},
        {"action": "remove-group", "group": "-x"},
        {"action": "add", "name": "iphone", "public_key": KEY},
        {**add, "group": "--config=/tmp/x"},
        {**add, "group": ["home"]},
        {"action": "group", "name": "web-3-dana", "group": "home\n"},
        {"action": "group", "name": "web-3-dana", "group": ""},
        {"action": "remove", "name": "iphone"},
        {"action": "remove", "name": "web-1 -c /tmp/x"},
        {"action": "add", "name": "web-1", "public_key": "--config=/tmp/x"},
        {"action": "shell"},
        ["status"],
    ):
        (tmp_path / "args").unlink(missing_ok=True)
        reply, args = run_helper(bad, tmp_path)
        assert not reply["ok"] and args is None, bad


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
def test_helper_reports_veilrelay_errors(tmp_path):
    reply, _ = run_helper({"action": "remove", "name": "web-1"}, tmp_path,
                          fake_output='{"ok":false,"data":{"error":"no peer web-1"}}', code=1)
    assert reply == {"ok": False, "data": None, "error": "no peer web-1"}


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or sys.platform == "win32",
                    reason="needs Unix sockets")
def test_gateway_client_over_socket(tmp_path):
    path = str(tmp_path / "gw.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    received = []

    def serve():
        conn, _ = server.accept()
        with conn:
            received.append(conn.makefile().readline())
            client_config = f'[interface]\npublic_key = "x"\n\n[peer]\npublic_key = "{GW_KEY}"\n'
            conn.sendall(json.dumps({"ok": True, "data": {
                "addresses": ["10.77.0.3/32"], "client_config": client_config}}).encode())

    thread = threading.Thread(target=serve)
    thread.start()
    peer = Gateway(path, timeout=5).add("web-1-dana", KEY)
    thread.join()
    server.close()
    assert json.loads(received[0]) == {"action": "add", "name": "web-1-dana", "public_key": KEY}
    assert peer.address == "10.77.0.3/32" and peer.gateway_public_key == GW_KEY

    with pytest.raises(GatewayError):
        Gateway(str(tmp_path / "missing.sock"), timeout=1).status()


def manifest(client, page):
    found = re.search(r'<link rel="manifest" href="([^"]+)">', page.text)
    return client.get(found.group(1)) if found else None


def test_home_screen_app(env):
    client, _, _ = env
    front = client.get("/")
    assert "manifest-src 'self'" in front.headers["content-security-policy"]
    public = manifest(client, front)
    assert public.headers["content-type"].startswith("application/manifest+json")
    login(client)
    admin = manifest(client, client.get("/admin"))
    assert (public.json()["start_url"], admin.json()["start_url"]) == ("/", "/admin")
    assert public.json()["id"] != admin.json()["id"]
    icon = re.search(r'rel="apple-touch-icon" href="([^"]+)"', front.text).group(1)
    sources = [icon] + [i["src"] for m in (public, admin) for i in m.json()["icons"]]
    for source in sources:
        assert client.get(source).headers["content-type"] == "image/png"


def test_settings_link_has_no_manifest(env):
    """A manifest would make its home screen icon open the front page."""
    client, _, _ = env
    page = client.get(join(client).headers["location"])
    assert manifest(client, page) is None
    assert page.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("state", ["damaged", "stopped"])
def test_access_is_removed_while_the_gateway_does_not_run(env, state):
    """Relay then reports no clients, also not those that it still has."""
    client, gateway, _ = env
    csrf = login(client)
    link = link_in(add(client, csrf).text)
    set_up(client, link)
    healthy, gateway.status = gateway.status, lambda: {"state": state, "peers": []}

    def act(action):
        return client.post(f"/admin/requests/1/{action}", data={"csrf": csrf, "confirm": "yes"},
                           follow_redirects=True).text

    assert "did not remove the old device" in act("reset") and gateway.peers
    healthy_remove, gateway.remove = gateway.remove, lambda name: gateway.boom()
    gateway.boom = lambda: (_ for _ in ()).throw(GatewayError("no interface"))
    assert "did not remove Phone" in act("revoke") and gateway.peers
    assert "Your device" in client.get(link).text and "Access ended" not in client.get(link).text
    gateway.remove = healthy_remove
    assert "Removed Phone" in act("revoke") and not gateway.peers
    gateway.status = healthy
    # A device that never used its link is not on the gateway.
    add(client, csrf)
    gateway.status = lambda: {"state": state, "peers": []}
    assert "Removed Phone" in client.post(
        "/admin/requests/2/revoke", data={"csrf": csrf, "confirm": "yes"}, follow_redirects=True).text


def test_a_device_left_on_the_gateway_is_shown_and_can_be_removed(env):
    client, gateway, _ = env
    csrf = login(client)
    link = link_in(add(client, csrf).text)
    set_up(client, link)
    client.post("/admin/requests/1/revoke", data={"csrf": csrf, "confirm": "yes"})
    assert "still on the gateway" not in client.get("/admin").text
    gateway.peers["web-1-phone"] = KEY
    assert "still on the gateway" in client.get("/admin").text
    client.post("/admin/requests/1/revoke", data={"csrf": csrf, "confirm": "yes"})
    assert not gateway.peers and "still on the gateway" not in client.get("/admin").text


def test_signing_out_ends_copies_of_the_cookie(env):
    client, _, _ = env
    csrf = login(client)
    copy = {"cookie": f"veil_session={client.cookies.get('veil_session')}"}
    client.post("/admin/logout", data={"csrf": csrf})
    client.cookies.clear()
    assert client.get("/admin", headers=copy, follow_redirects=False).status_code == 303
    r = client.post("/admin/devices", headers=copy, data={"csrf": csrf, "name": "x", "device": "Other"})
    assert r.status_code == 403


def test_join_limit_holds_for_requests_at_the_same_moment(env):
    client, _, _ = env
    signed, codes = stamp(client), []

    def send(number):
        codes.append(join(client, email=f"d{number}@example.com", stamp=signed).status_code)

    threads = [threading.Thread(target=send, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert codes.count(303) == 3 and codes.count(400) == 17


def test_email_cannot_add_fields_to_the_admins_mail(env):
    client, _, _ = env
    join(client, email="a@b.com?bcc=x@y.example")
    login(client)
    page = client.get("/admin").text
    assert 'href="mailto:a@b.com%3Fbcc%3Dx' in page or "mailto:a@b.com?" not in page


def test_site_waits_longer_than_the_helper():
    helper = (Path(__file__).parents[1] / "helper" / "veilsite-gateway").read_text()
    assert Gateway("x").timeout > int(re.search(r"timeout=(\d+)", helper).group(1))


def test_help_page_covers_every_device(env):
    client, _, _ = env
    assert 'href="/help"' in client.get("/").text
    page = client.get("/help")
    assert page.status_code == 200
    assert "script-src 'self'" in page.headers["content-security-policy"]
    for device in appmod.DEVICES:
        assert f"<summary>{'Mac' if device == 'macOS' else device}</summary>" in page.text
    assert "Latest handshake" in page.text and "Set up again" in page.text


@pytest.mark.parametrize("device, store, step, qr_hidden", [
    ("iPhone or iPad", "id1441195209", "Create from QR code", False),
    ("Android", "com.wireguard.android", "Scan from QR code", False),
    ("macOS", "id1451685025", "Import tunnel(s) from file", True),
    ("Windows", "wireguard-installer.exe", "Import tunnel(s) from file", True),
    ("Linux", "wireguard.com/install", "wg-quick up veil", True),
    ("Other", "wireguard.com/install", "scan the QR code", False),
])
def test_settings_link_has_the_steps_for_its_device(env, device, store, step, qr_hidden):
    client, _, _ = env
    csrf = login(client)
    url = join(client, device=device).headers["location"]
    waiting = client.get(url).text
    assert store in waiting and "does not send an email" in waiting
    client.post("/admin/requests/1/approve", data={"csrf": csrf})
    assert store in client.get(url).text
    page = set_up(client, url).text
    own_steps = page[page.index("<h2>Steps for"):page.index("Steps for a different device")]
    assert step in own_steps
    assert ("Show the QR code, for a phone" in page) is qr_hidden
    assert page.count('id="qr"') == 1


def test_link_that_does_not_work_says_what_to_do(env):
    client, _, _ = env
    for token in ("A" * 32, "short"):
        page = client.get(f"/status/{token}")
        assert page.status_code == 404 and "ask the person who gave you access" in page.text


def test_keep_the_link_is_shown_while_waiting(env):
    client, _, _ = env
    csrf = login(client)
    url = join(client).headers["location"]
    assert '<div id="keep-link" class="notice">' in client.get(url).text
    assert "If you lost it" in join(client).text
    client.post("/admin/requests/1/approve", data={"csrf": csrf})
    assert '<div id="keep-link" class="notice" hidden>' in client.get(url).text
