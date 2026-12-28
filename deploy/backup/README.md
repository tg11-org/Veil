# Daily backup of a gateway

`veil-backup` saves the gateway's key and clients (`/etc/veilrelay`), the DNS
settings, the website's settings and requests, and the ufw rules into one file
in `/var/backups/veil`. It keeps the latest 30. With such a file, a new server
can replace the old one and no client has to be set up again.

The files contain the gateway's private key and the website's secrets. Only
root can read them. Treat copies like passwords.

## Install

As root, from a checkout of this repository:

```
install -m 0755 deploy/backup/veil-backup /usr/local/sbin/
install -m 0644 deploy/backup/veil-backup.service deploy/backup/veil-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now veil-backup.timer
systemctl start veil-backup.service && ls -l /var/backups/veil
```

To undo: `systemctl disable --now veil-backup.timer`, then delete the three
files and `/var/backups/veil`.

## Keep a copy somewhere else

These files are on the same disk as the gateway, so they help after a mistake
or a failed update, but not if the server is lost. Copy the latest one to
another computer now and then, and after adding clients. For example, from a
computer that can sign in to the server as root:

```
ssh SERVER 'cat "$(ls /var/backups/veil/veil-*.tar.gz | tail -1)"' > veil-backup.tar.gz
```

## Restore

To take back one file after a mistake, for example the list of clients:

```
tar -xzf /var/backups/veil/veil-DATE.tar.gz -C / etc/veilrelay/relay.toml
veilrelay check && systemctl reload veilrelay
```

On a new server, install Relay, Umbra and the website first, but do not start
them. Then unpack `etc/veilrelay`, `etc/veil-umbra`, `etc/veilsite` and
`var/lib/veilsite`, and correct what differs on this server:

- the owner of the website's files: `chown -R veilsite: /var/lib/veilsite` and
  `chgrp -R veilsite /etc/veilsite`
- `public_endpoint` and `egress.interface` in `relay.toml`
- the DNS record that clients use as the endpoint, such as relay0.tg11.org
- the ufw rules: use the saved ones to look things up instead of copying them,
  because they belong to the old server's interfaces
