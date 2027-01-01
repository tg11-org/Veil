# Replace a lost gateway

Use this when the server is gone and you have a backup file, such as
`veil-20270101T000512Z.tar.gz`. Afterwards every device works again with the
settings it already has: nobody needs a new QR code.

Plan about an hour. [integration-tests/restore.sh](../../integration-tests/restore.sh)
practises step 3 with made-up data: it moves a gateway from Ubuntu 22.04 to
24.04, and its devices connect again. The other commands for the server were
tried by hand on empty Ubuntu 22.04 and 24.04 systems. Not tried: a real server,
Debian, and the steps in Cloudflare.

If the old server still runs, turn it off first. Two gateways with the same key
disturb each other.

## What you need

- The newest backup file. It contains the gateway's private key, so treat it
  like a password.
- A new server with Ubuntu 22.04 or later, or Debian 12, and its public IP
  address. Below it is `203.0.113.10`. Replace that with yours.
- Access to the DNS settings of your domain.
- If the hosting provider has its own firewall: open UDP port 51820 there, and
  TCP ports 80 and 443 for the website.

## 1. Copy the backup to the server

On the computer that has the file. This also works in the Windows Command Prompt:

```
scp veil-20270101T000512Z.tar.gz root@203.0.113.10:/root/
```

All other steps are on the new server, as root: `ssh root@203.0.113.10`.

## 2. Install the programs

Do not start anything yet. `veil-restore` does that.

```
apt update
apt install -y git curl build-essential wireguard-tools nftables iproute2 ufw \
  unbound dns-root-data ca-certificates python3-venv
systemctl disable --now unbound
curl --proto '=https' -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
. ~/.cargo/env

mkdir -p /root/veil && cd /root/veil
git clone https://github.com/tg11-org/Veil
git clone https://github.com/tg11-org/Veil-Relay
git clone https://github.com/tg11-org/Veil-Umbra
```

The gateway and its DNS:

```
cd /root/veil/Veil-Relay && cargo build --release --locked
install -m 0755 target/release/veilrelay /usr/bin/
install -m 0644 packaging/systemd/* /etc/systemd/system/

cd /root/veil/Veil-Umbra && cargo build --release --locked
install -m 0755 target/release/veil-umbra /usr/bin/
useradd --system --no-create-home --shell /usr/sbin/nologin veil-umbra
install -m 0644 packaging/systemd/* /etc/systemd/system/
install -m 0644 packaging/tmpfiles/veil-names.conf /etc/tmpfiles.d/
```

The website and the daily backup:

```
cd /root/veil/Veil
useradd --system --home /var/lib/veilsite --shell /usr/sbin/nologin veilsite
install -d -m 0755 /opt/veilsite
cp -r website/veilsite website/requirements.txt /opt/veilsite/
python3 -m venv /opt/veilsite/.venv
/opt/veilsite/.venv/bin/pip install -r /opt/veilsite/requirements.txt
install -D -m 0755 website/helper/veilsite-gateway /usr/local/lib/veilsite/veilsite-gateway
install -m 0644 website/deploy/systemd/* deploy/backup/*.service deploy/backup/*.timer /etc/systemd/system/
install -m 0755 deploy/backup/veil-backup deploy/backup/veil-restore /usr/local/sbin/
systemctl daemon-reload
```

## 3. Restore

```
veil-restore 203.0.113.10 /root/veil-20270101T000512Z.tar.gz
```

It checks the file and the server first, and changes nothing if something is
missing. Then it puts the files in place, enters the new address and network
card in `relay.toml`, adds the ufw rules for Veil, and starts everything. At the
end it lists what is left to do. It never replaces an existing gateway.

Look at the devices:

```
veilrelay status
```

**Check this list against what you remember.** It is from the time of the
backup. A device that you added later is missing and has to be set up again. A
device that you removed later **has access again**: remove it on the admin page,
or with `veilrelay peer remove NAME`.

## 4. Turn on the firewall

Allow your own way in first, or you lock yourself out:

```
ufw allow 22/tcp && ufw enable
```

Keep this window open, and check that you can sign in from a second one. If SSH
uses another port on this server, allow that one instead.

## 5. Send the devices to the new server

In the DNS settings, change the record of the gateway, for TG11
`relay0.tg11.org`, to the new address. In Cloudflare it must be "DNS only" (grey
cloud).

Then turn the tunnel off and on, on each device. WireGuard looks the name up
only at that moment. Devices whose settings have the old **address** instead of
the name, which includes those with Cloak, need the new address in their
settings.

The VPN works again at this point. The website can wait.

## 6. Bring back the website

The backup leaves out the HTTPS certificate on purpose. TG11's certificate is
valid for every site of the domain, so it should not be in more files than
needed, and a new one is free.

1. In Cloudflare, open the domain, then SSL/TLS, then Origin Server, and choose
   Create Certificate. Save the two texts on the server:

   ```
   apt install -y apache2
   install -d -m 0700 /etc/apache2/ssl
   nano /etc/apache2/ssl/tg11.org.pem    # Origin Certificate
   nano /etc/apache2/ssl/tg11.org.key    # Private Key
   chmod 600 /etc/apache2/ssl/tg11.org.key
   ```

2. Turn on the site:

   ```
   a2enmod ssl proxy proxy_http headers
   cp /root/veil/Veil/website/deploy/apache/veil.tg11.org.conf /etc/apache2/sites-available/
   a2ensite veil.tg11.org
   apache2ctl configtest && systemctl restart apache2
   ```

3. Allow web traffic, from Cloudflare only, because the site trusts the sender
   address that Cloudflare reports:

   ```
   for range in $(curl -sSf https://www.cloudflare.com/ips-v4) $(curl -sSf https://www.cloudflare.com/ips-v6); do
     ufw allow proto tcp from "$range" to any port 80,443
   done
   ```

4. Change the DNS record of `veil.tg11.org` to the new address. This one stays
   "Proxied" (orange cloud).

Settings links that people already have keep working. Signing in to `/admin`
needs TG11 Accounts. If that ran on the lost server too, restore it first, from
its own backup. Until then, `veilrelay peer` and `veilrelay group` do the same
on the command line.

## 7. Check

- A phone on mobile data connects, and opens a website.
- Two devices of one group reach each other, and by name, such as `phone.veil`.
- `https://veil.tg11.org/admin` lists the devices.
- `systemctl start veil-backup.service && ls -l /var/backups/veil` makes a new
  backup. Set up the copies to another computer again.
- After `reboot`, everything still works.

## If something fails

| You see | Do this |
| --- | --- |
| `nothing was changed, because` | Fix what it lists and run the same command again |
| `... exists already` | Something created a new gateway or website database. If nobody uses it yet, stop the services, move the named file away, and run it again |
| `... did not start` | The files are in place, so do not run it again. Read `journalctl -u NAME`, then `systemctl restart NAME` |
| Umbra's log says "permission denied" | See AppArmor in [Umbra's guide](https://github.com/tg11-org/Veil-Umbra/blob/main/docs/deployment.md). The backup has the old server's file, `etc/apparmor.d/local/usr.sbin.unbound` |
| A device does not connect | Turn its tunnel off and on. Check that the DNS name shows the new address, and that the provider's firewall allows UDP port 51820 |

To look something up in the backup, for example the other firewall rules:

```
tar -xOzf /root/veil-20270101T000512Z.tar.gz etc/ufw/user.rules | grep tuple
```

When everything works, delete the copy of the backup in `/root`.
