#!/opt/veilsite/.venv/bin/python
"""Fills the running website with made-up people, as their browsers and the
admin's would do it. Prints what a visitor and the admin keep: the status links
and the sign-in cookie."""

import base64
import json
import os
import re
import sys

import httpx
from itsdangerous import TimestampSigner

sys.path.insert(0, "/opt/veilsite")
from veilsite.db import Database  # noqa: E402

admin = {"sub": os.environ["VEILSITE_ADMIN_SUBS"], "name": "admin"}
# Signing in itself needs TG11 Accounts, so this makes the result of it.
session = {"sid": Database(os.environ["VEILSITE_DATABASE"]).start_session(3600),
           "admin": admin, "csrf": "c" * 32}
cookie = TimestampSigner(os.environ["VEILSITE_SECRET_KEY"]).sign(
    base64.b64encode(json.dumps(session).encode())).decode()
web = httpx.Client(base_url="http://127.0.0.1:8796")
keys = json.load(open("/lab-keys.json"))


def act(path, **form):
    # A fresh client each time, because the site's answers also set cookies.
    answer = httpx.post(f"http://127.0.0.1:8796{path}", data={"csrf": "c" * 32, **form},
                        headers={"cookie": f"veil_session={cookie}"}, timeout=90)
    assert answer.status_code == 303, (path, answer.status_code, answer.text)


def join(name, number):
    import time
    page = httpx.get("http://127.0.0.1:8796/").text
    stamp = re.search(r'name="stamp" value="([^"]+)"', page).group(1)
    time.sleep(4)  # Faster senders count as bots.
    answer = httpx.post("http://127.0.0.1:8796/request", data={
        "name": name, "email": f"{name.lower()}@example.com", "device": "Android",
        "reason": "Practice", "stamp": stamp}, headers={"cf-connecting-ip": f"192.0.2.{number}"})
    assert answer.status_code == 303, answer.text
    return answer.headers["location"]


links = {name: join(name, number) for number, name in
         enumerate(["Dana", "Waiting", "Undecided", "Denied", "Removed"], 1)}
act("/admin/requests/1/approve", group="family")
act("/admin/requests/2/approve", group="family")
act("/admin/requests/4/deny")
act("/admin/requests/5/approve")
for name, key in (("Dana", "dana"), ("Removed", "removed")):
    assert httpx.post(f"http://127.0.0.1:8796{links[name]}/key",
                      data={"public_key": keys[key]}, timeout=90).status_code == 303
act("/admin/requests/5/revoke", confirm="yes")
act("/admin/hostname", peer="web-1-dana", hostname="tablet")
print(json.dumps({"cookie": cookie, "links": links}))
