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
install -m 0755 deploy/backup/veil-backup deploy/backup/veil-restore /usr/local/sbin/
install -m 0644 deploy/backup/veil-backup.service deploy/backup/veil-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now veil-backup.timer
systemctl start veil-backup.service && ls -l /var/backups/veil
```

To undo: `systemctl disable --now veil-backup.timer`, then delete the
four files and `/var/backups/veil`.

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

To replace a lost server, follow [RESTORE.md](RESTORE.md). `veil-restore` does
most of it. Read the guide once now: some things in it, such as access to the
DNS settings, are hard to get in an emergency.

[integration-tests/restore.sh](../../integration-tests/restore.sh) practises
this with made-up data.

## What is not in the backup

- The HTTPS certificate of the website and the web server's settings. RESTORE.md
  says how to replace them.
- The programs. They are on GitHub. Use the newest versions, because an older
  one can refuse newer settings.
- TG11 Accounts, which the admin page needs for signing in, and everything else
  on the server.
