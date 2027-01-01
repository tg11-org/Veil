#!/opt/veilsite/.venv/bin/python
"""Prints everything that has to survive a restore, as this server knows it."""

import html
import json
import re
import sqlite3
import subprocess
import sys

import httpx

kept = json.load(sys.stdin)


def run(*command):
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def text(path, **headers):
    page = httpx.get(f"http://127.0.0.1:8796{path}", headers=headers, timeout=90)
    body = re.sub(r"<[^>]+>", " ", page.text)
    return page.status_code, " ".join(html.unescape(body).split())


relay = json.loads(run("veilrelay", "--json", "status"))["data"]
database = sqlite3.connect("/var/lib/veilsite/veilsite.sqlite3")
admin_status, admin = text("/admin", cookie=f"veil_session={kept['cookie']}")
print(json.dumps({
    "gateway state": relay["state"],
    "gateway public key": run("wg", "show", "veilrelay0", "public-key").strip(),
    "gateway port": run("wg", "show", "veilrelay0", "listen-port").strip(),
    "addresses of each key": sorted(run("wg", "show", "veilrelay0", "allowed-ips").splitlines()),
    "devices": [[p["name"], p["group"], p["hostname"]] for p in relay["peers"]],
    "names": json.load(open("/run/veil-names/devices.json")),
    "requests": database.execute("SELECT * FROM requests ORDER BY id").fetchall(),
    "status links": {name: text(link) for name, link in kept["links"].items()},
    "admin is signed in": admin_status,
    "admin sees": [name for name in ("iphone", "pc", "web-1-dana", "family", "home", "Undecided")
                   if name in admin],
}, indent=1))
