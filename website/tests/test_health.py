import json
import os
import re
import subprocess
import sys
import time

import pytest

from test_app import HELPER, env, login  # noqa: F401 (env is a fixture)
from veilsite.gateway import GatewayError
from veilsite.health import BACKUP_MAX_AGE, OK, PROBLEM, UNKNOWN, assess, devices

RUNNING = {"state": "running", "peers": []}


def unit(active="active", boot=True):
    return {"installed": True, "active": active, "starts_at_boot": boot, "active_seconds": 7200}


def server(**units):
    return {
        "units": {"veilrelay.service": unit(), "veil-umbra.service": unit(),
                  "veil-backup.service": unit("inactive", False), "veil-backup.timer": unit(),
                  "veil-umbra-names.path": unit(), "veilrelay-direct.service": unit(),
                  **{name.replace("_", "-").replace("--", "."): u for name, u in units.items()}},
        "dns": {"state": "running", "answers": True},
        "backup": {"count": 3, "age_seconds": 3600},
    }


def titles(health, level):
    return [check.title for check in health.checks if check.level == level]


def test_all_fine():
    health = assess(RUNNING, server())
    assert health.level == OK and health.summary == "Veil is working"
    assert health.gateway_seconds == 7200


@pytest.mark.parametrize("status, change, title", [
    ({"state": "stopped"}, {}, "The gateway is stopped"),
    ({"state": "damaged"}, {}, "The gateway is not running properly"),
    (RUNNING, {"dns": {"state": "unavailable", "answers": None}}, "The name service is not running"),
    (RUNNING, {"dns": {"state": "running", "answers": False}}, "The name service runs, but does not"),
    (RUNNING, {"backup": {"count": 0, "age_seconds": None}}, "There is no server backup"),
    (RUNNING, {"backup": {"count": 1, "age_seconds": BACKUP_MAX_AGE + 1}}, "The last good server"),
    (RUNNING, server(veil_backup__service=unit("failed")), "The latest try to make a backup"),
    (RUNNING, server(veil_backup__timer=unit("inactive")), "The daily backup is turned off"),
    (RUNNING, server(veil_umbra_names__path=unit("failed")), "Changes to device names"),
    (RUNNING, server(veilrelay_direct__service=unit("failed")), "Direct connections"),
    (RUNNING, server(veilrelay__service=unit(boot=False)), "Veil would not fully come back"),
])
def test_each_problem_comes_first(status, change, title):
    health = assess(status, {**server(), **change})
    assert health.level == PROBLEM and health.summary == "1 problem with Veil"
    assert health.checks[0].title.startswith(title)


def test_what_cannot_be_checked_is_unknown():
    health = assess(None, {})
    assert health.level == UNKNOWN and "4 things could not be checked" in health.summary
    assert not titles(health, OK) and health.gateway_seconds is None
    refused = assess(RUNNING, {**server(), "dns": {"state": "running", "answers": None}})
    assert titles(refused, UNKNOWN) == ["The name service runs, but could not be tested"]


def test_parts_that_are_off_on_purpose_are_no_problem():
    off = unit("inactive", False)
    assert assess(RUNNING, server(veilrelay_direct__service=off,
                                  veil_umbra_names__path=off)).level == OK


def test_devices_are_sorted_by_last_contact():
    peers = [{"name": n, "seconds_since_handshake": s} for n, s in (("a", None), ("b", 90), ("c", 5))]
    assert [p["name"] for p in devices({"state": "running", "peers": peers})] == ["c", "b", "a"]
    assert devices({"state": "stopped", "peers": []}) is None and devices(None) is None


def test_health_page(env):  # noqa: F811
    client, gateway, _ = env
    gateway.health = server
    assert client.get("/admin/health", follow_redirects=False).headers["location"] == "/admin/login"
    login(client)
    gateway.peers["iphone"] = "k"
    page = client.get("/admin/health")
    assert "<h1>Veil is working</h1>" in page.text and "Last one: 1 hour ago." in page.text
    assert "iphone" in page.text and "2.1 KB" in page.text
    assert page.headers["cache-control"] == "no-store"
    assert "Veil is working" in client.get("/admin").text

    gateway.fail = "the gateway helper cannot be reached"
    assert "The gateway could not be checked" in client.get("/admin/health").text


def test_site_works_with_an_older_helper(env):  # noqa: F811
    client, gateway, _ = env

    def unsupported():
        raise GatewayError("unknown action")

    gateway.health = unsupported
    login(client)
    assert "No problems found, but 3 things could not be checked" in client.get("/admin").text


def test_device_without_access_is_a_problem():
    health = assess(RUNNING, server(), left_behind=2)
    assert titles(health, PROBLEM) == ["The gateway still accepts 2 devices that should have no access"]


SHOW = """Id=veilrelay.service
LoadState=loaded
ActiveState=active
UnitFileState=enabled
ActiveEnterTimestampMonotonic=1000000

Id=veil-backup.service
LoadState=loaded
ActiveState=failed
UnitFileState=static
ActiveEnterTimestampMonotonic=0

Id=veilrelay-direct.service
LoadState=not-found
ActiveState=inactive
UnitFileState=
ActiveEnterTimestampMonotonic=0
"""


def helper_health(tmp_path, *, umbra_status="running", answer="NOERROR", backups=(7200, 60)):
    """Runs the real helper against fake programs."""
    folder = tmp_path / "backups"
    if backups is not None:
        folder.mkdir()
        for number, age in enumerate(backups):
            file = folder / f"veil-{number}.tar.gz"
            file.touch()
            os.utime(file, (time.time() - age,) * 2)
        (folder / "notes.txt").touch()
    (tmp_path / "show").write_text(SHOW)
    scripts = {
        "SYSTEMCTL": f"cat {tmp_path / 'show'}",
        "VEIL_UMBRA": f"""case "$2" in
status) echo '{{"ok":true,"data":{{"state":"{umbra_status}"}}}}';;
query) echo '{{"ok":true,"data":{{"status":"{answer}"}}}}';;
esac""",
    }
    source = HELPER.read_text()
    for name, body in scripts.items():
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        source, count = re.subn(rf'^{name} = .*$', f"{name} = {str(path)!r}", source, flags=re.M)
        assert count == 1
    source = source.replace('"/var/backups/veil"', repr(str(folder)))
    script = tmp_path / "helper.py"
    script.write_text(source)
    result = subprocess.run([sys.executable, str(script)], input='{"action": "health"}\n',
                            capture_output=True, text=True, timeout=30)
    reply = json.loads(result.stdout)
    assert reply["ok"], reply
    return reply["data"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
def test_helper_health(tmp_path):
    data = helper_health(tmp_path)
    units = data["units"]
    assert units["veilrelay.service"]["active"] == "active"
    assert units["veilrelay.service"]["starts_at_boot"] is True
    assert units["veilrelay.service"]["active_seconds"] > 0
    assert units["veil-backup.service"] == {"installed": True, "active": "failed",
                                            "starts_at_boot": False, "active_seconds": None}
    assert units["veilrelay-direct.service"]["installed"] is False
    assert data["dns"] == {"state": "running", "answers": True}
    assert data["backup"]["count"] == 2 and 60 <= data["backup"]["age_seconds"] < 120


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
@pytest.mark.parametrize("state, answer, expected", [
    ("running", "SERVFAIL", {"state": "running", "answers": False}),
    ("running", "REFUSED", {"state": "running", "answers": None}),
    ("unavailable", "", {"state": "unavailable", "answers": None}),
])
def test_helper_dns_and_missing_backups(tmp_path, state, answer, expected):
    data = helper_health(tmp_path, umbra_status=state, answer=answer, backups=None)
    assert data["dns"] == expected
    assert data["backup"] == {"count": 0, "age_seconds": None}
