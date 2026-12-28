# veil.tg11.org

The Veil website: a public page about Veil with a "Request to join" form, and
an admin page for the TG11 gateway.

- **Public** (`/`): what Veil is, and a form to request access to the TG11
  gateway. Each request gets a private status link. Once approved, that page
  shows the WireGuard settings. The private key never leaves the requester's
  device: they paste only the public key.
- **Admin** (`/admin`): sign in with TG11 Accounts. Only the account ids in
  `VEILSITE_ADMIN_SUBS` get in. It shows the gateway's state and clients from
  `veilrelay status`, lists requests to approve or deny, can add a device
  directly from a public key, creates and manages groups of devices, makes a
  new settings link, and removes access.

## How it is put together

| Part | Runs as | What it does |
| --- | --- | --- |
| `veilsite.service` | `veilsite` | FastAPI app on 127.0.0.1:8796, behind Apache. SQLite in `/var/lib/veilsite`. Hardened, with no rights on the gateway. No access log, because status links carry a secret. |
| `veilsite-gateway.socket` + `@.service` | root | Takes one JSON command per connection on `/run/veilsite-gateway.sock` (group `veilsite`) and runs `veilrelay`. Accepts only `status`, and `peer add` / `peer remove` for clients named `web-*`, so it can never remove clients added by hand or change their keys. It can change the group and the hostname of every client. |
| `deploy/apache/veil.tg11.org.conf` | Apache | TLS with the Cloudflare origin certificate, reverse proxy. Status links are left out of the access log. |

Spam protection on the form: a hidden trap field, a signed time stamp (too
fast or older than a day is refused), 3 requests per hour from one IPv4
address or IPv6 /64 network (from `CF-Connecting-IP`; the server only accepts
web traffic from Cloudflare), one open request per email address, and at most
50 open requests.

## Groups

Devices in the same group can reach each other; see Relay's deployment guide.
Relay stores the groups, and this site only shows and changes them. A group
exists as long as it has a device. Only the admin sees groups. This needs a
Relay with `veilrelay group`, so update Relay before this site.

The site can change the group of every client, also of those added by hand.
Whoever controls the admin page can therefore connect any devices on the
gateway to each other, but cannot remove a hand-added client.

If the server uses ufw, add the lines from "Let devices reach each other" in
Relay's deployment guide once. ufw then follows the groups by itself. Without
them, a new group has no effect.

## Device names

Under Groups, each device can get a name such as `phone`. The others in its
group then find it as `phone.veil`. Relay stores the names and Umbra answers
them; see "Device names" in Umbra's deployment guide for the setup. Update
Relay and Umbra before this site. `VEILSITE_DEVICE_ZONE` has to match
`device_names.zone` in `umbra.toml`.

## Install on tg11

As root, from a checkout of this repository:

```
# User, code and Python environment
useradd --system --home /var/lib/veilsite --shell /usr/sbin/nologin veilsite
install -d -m 0755 /opt/veilsite
cp -r website/veilsite website/requirements.txt /opt/veilsite/
python3 -m venv /opt/veilsite/.venv
/opt/veilsite/.venv/bin/pip install -r /opt/veilsite/requirements.txt
install -D -m 0755 website/helper/veilsite-gateway /usr/local/lib/veilsite/veilsite-gateway

# Sign in with TG11: register the client and keep the secret it prints
cd /var/www/TG11Accounts && sudo -u tg11accounts .venv/bin/python -m tg11.cli add-client \
  --client-id veil --name Veil --application veil \
  --redirect https://veil.tg11.org/admin/callback --post-logout https://veil.tg11.org/ \
  --scopes "openid profile email" --trusted

# Settings: copy deploy/env.example, fill in the secret key, client secret and admin ids
install -d -m 0750 -g veilsite /etc/veilsite
install -m 0640 -g veilsite website/deploy/env.example /etc/veilsite/env

# Services
cp website/deploy/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now veilsite-gateway.socket veilsite.service

# Apache (replaces the temporary redirect; keep the old file to undo)
cp /etc/apache2/sites-available/veil.tg11.org.conf /root/veil/veil.tg11.org.conf.redirect
cp website/deploy/apache/veil.tg11.org.conf /etc/apache2/sites-available/
apache2ctl configtest && systemctl reload apache2
```

To undo: put the saved redirect file back and reload Apache, then
`systemctl disable --now veilsite.service veilsite-gateway.socket`. Clients
added through the site stay on the gateway until removed with
`veilrelay peer remove web-...`.

## Develop

```
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

The tests use a fake gateway and a fake TG11 Accounts, and run the real
gateway helper against a fake `veilrelay`.
