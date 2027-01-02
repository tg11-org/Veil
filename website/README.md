# veil.tg11.org

The Veil website: a public page about Veil with a "Request to join" form, and
an admin page for the TG11 gateway.

- **Public** (`/`): what Veil is, and a form to request access to the TG11
  gateway. Each request gets a private status link. Once approved, that page
  sets up the device: one button gives a QR code, a `veil.conf` file and the
  settings as text. The private key is made in the browser; see "Setting up a
  device".
- **Help** (`/help`): the setup steps for each kind of device, and what to do
  about common problems. The settings link shows the same texts, from
  `templates/_help.html`. Button names there are those of the official
  WireGuard apps, so check them when an app changes.
- **Admin** (`/admin`): sign in with TG11 Accounts. Only the account ids in
  `VEILSITE_ADMIN_SUBS` get in. It shows the gateway's state and clients from
  `veilrelay status`, lists requests to approve or deny, can add a device
  without a request, creates and manages groups of devices, makes a
  new settings link, lets someone set up a device again, and removes access.
- **Health** (`/admin/health`): whether the gateway, the name service and the
  daily backup work, and when each device was last connected. See "Health".

## How it is put together

| Part | Runs as | What it does |
| --- | --- | --- |
| `veilsite.service` | `veilsite` | FastAPI app on 127.0.0.1:8796, behind Apache. SQLite in `/var/lib/veilsite`. Hardened, with no rights on the gateway. No access log, because status links carry a secret. |
| `veilsite-gateway.socket` + `@.service` | root | Takes one JSON command per connection on `/run/veilsite-gateway.sock` (group `veilsite`) and runs `veilrelay`. Accepts only `status`, `health` (read-only checks), and `peer add` / `peer remove` for clients named `web-*`, so it can never remove clients added by hand or change their keys. It can change the group and the hostname of every client. |
| `deploy/apache/veil.tg11.org.conf` | Apache | TLS with the Cloudflare origin certificate, reverse proxy. Status links are left out of the access log. |

Spam protection on the form: a hidden trap field, a signed time stamp (too
fast or older than a day is refused), 3 requests per hour from one IPv4
address or IPv6 /64 network (from `CF-Connecting-IP`; the server only accepts
web traffic from Cloudflare), one open request per email address, and at most
50 open requests.

## Setting up a device

1. The admin approves a request, or adds a device on `/admin`. Nothing is
   added to the gateway yet.
2. The person opens their link and presses "Show my QR code and settings".
   Their browser makes a WireGuard key pair and sends only the **public** key.
3. The site adds that key to the gateway, in the group the admin chose, and
   answers with the address. The page puts the private key into the settings
   and draws the QR code, all in the browser.

The site sends no email. People have to open their link again to see that they
were approved, so tell them. The database has only a hash of each link, so a
lost link cannot be looked up; "Make a new settings link" replaces it once the
request is approved.

The private key is never sent to the server or stored there. It stays in that
one browser tab (`sessionStorage`), so it survives a reload, and is gone when
the tab is closed or the person presses the clear button. The site therefore
cannot show the QR code a second time.

A link sets up one device, once. After that, the link only shows the settings
without the private key, so a link that leaks later gives no access. Before
that, whoever has the link can use it, so send it privately. For a new phone or
a lost QR code, use "Set up again" on `/admin`: it takes the old device off the
gateway and makes a new link. The group and the name stay; the address can
change, so check any firewall rule that names the old address.

What this does not protect against: the page's script comes from this site
through Cloudflare. Whoever controls either could change the script to steal
keys. People who do not want to rely on that can choose "Use a key from the
WireGuard app instead" and paste only their public key.

The scripts are in `veilsite/static`, with two small libraries in `vendor/`.
The Content-Security-Policy allows scripts only from this site, and none
inline.

The database gets two new columns by itself at the first start. An older
version of the site still runs with that database, but cannot finish devices
that were approved and not set up yet.

## On a phone's home screen

The site can be opened from the home screen in its own window, without an app
store. On an iPhone, open the page in Safari, tap Share, then "Add to Home
Screen", leave "Open as Web App" on, and tap Add. The page that is open when
you add it decides what the icon opens:

| Added from | Opens |
| --- | --- |
| `/admin`, while signed in | "Veil Admin", at the admin page |
| the front page | "Veil", at the front page |
| a settings link | that same link, so the icon is as private as the link |

If you add it while you are signed out, the open page is TG11 Accounts, and the
icon is for that site.

- This is the website in its own window. The VPN itself still runs in the
  WireGuard app.
- The iPhone copies the cookies once, when the icon is made. After that the app
  and Safari are separate, so sign in to each of them. Signing out also ends
  the sign-in that was copied, but not one that you started separately.
- A device cannot be set up inside the app. The secret key lives in one open
  page, and a phone may close the app when the person switches to WireGuard.
  The page asks them to open the link in the browser instead.
- There is no service worker, so no page is stored for offline use.

The two manifests are `/veil.webmanifest` and `/veil-admin.webmanifest`. The
icons are the mark of `favicon.svg` on a full square, because phones round the
corners themselves.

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

## Health

`/admin` starts with one line that says whether anything is wrong, and links to
`/admin/health` for the details. Each check happens when a page is opened.
Nothing is stored and nobody is notified, so the site cannot tell what happened
earlier, or report that the whole server is down.

| Check | How | A problem when |
| --- | --- | --- |
| Gateway | `veilrelay status` | it is stopped or damaged |
| Name service | `veil-umbra status`, then one lookup of `example.com` | it is stopped, or the lookup fails |
| Backup | the newest `veil-*.tar.gz` in `/var/backups/veil`, and the systemd units | there is none, it is older than 30 hours, the last run failed, or the timer is off |
| Device names, direct connections | the systemd units, if they are set to start | the unit does not run |
| After a restart | the systemd units | the gateway, the name service or the backup timer would not start |
| Access | the site's database and `veilrelay status` | a device without access is still on the gateway |

What could not be checked is shown as unknown. Copies of the backup on other
computers cannot be seen from the server.

The devices' times and amounts of data come from WireGuard and start at zero
when the gateway starts. WireGuard counts bytes and does not know what they
were. The page shows no addresses or names that a device looked up or visited.

The checks are in the gateway helper, so update
`/usr/local/lib/veilsite/veilsite-gateway` together with the site. With an older
helper, the page says that it could not check.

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
