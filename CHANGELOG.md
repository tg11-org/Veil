# Changelog

This project follows [Semantic Versioning](https://semver.org).

## 0.2.0 (unreleased)

### Added

- `connect`, `disconnect`, `reconnect` and `dns leak-test`, through Cloak. `connect` refuses to connect when Cloak's configuration differs from the profile.
- `relay list` and `relay status`.
- `doctor` and `status` report the tunnel.
- Profile setting `cloak.config`, the path of `cloak.toml`.
- Test of the whole suite with systemd, reboots, ufw and packet capture: `integration-tests/full-tunnel.sh`.
- `website/`: veil.tg11.org, with a form to request access to the TG11 gateway and an admin page (sign in with TG11) to review requests, add devices and see the gateway's clients.
- Settings links on the website set up a device with a QR code, a `veil.conf` file and complete settings. The browser makes the private key, and the server never gets it. "Set up again" on the admin page replaces a device.
- Website: a help page with the setup steps for iPhone, iPad, Android, Mac, Windows and Linux, and answers to common problems. Settings links show the steps for the device that was chosen, a button to copy the link while waiting, and what to do when a link was used, replaced or lost.
- Device groups on the website's admin page: create, rename and delete groups, and move devices between them.
- Website: a health page for the admin, which shows problems first: the gateway, the name service, the last backup, and when each device was last connected.
- [Direct connections between Windows PCs](direct/README.md) of the same group, next to the WireGuard app. Off until someone turns it on, on each PC and on the gateway.
- `deploy/backup/`: a daily backup of a gateway and its website, with steps to restore it.
- `veil-restore` and [a guide](deploy/backup/RESTORE.md) to replace a lost gateway. Devices keep their settings. `integration-tests/restore.sh` practises it with made-up data.

### Security

- "Remove access" on the website reported success without removing the device while the gateway was stopped or damaged. It now removes the device or says that it could not. The admin page also warns about a device that is still on the gateway without having access.
- Signing out of the admin page also ends copies of the sign-in cookie. Everyone has to sign in once after the update.
- Join requests sent at the same moment no longer pass the limit for each network.
- `veil-direct` goes back to the gateway when it cannot carry out the gateway's answers, not only when there are none.
- Website: updated FastAPI, Starlette, Uvicorn and python-multipart. The site also refuses requests larger than 64 KB.

### Fixed

- `veil-backup` reports a failure when the website's database is missing, instead of leaving it out silently.
- `veil-direct` goes back to the gateway within about 2 seconds when the PC changes to another network, instead of after 7 to 10.
- `veil-direct` keeps a good direct path while the way to the gateway loses many packets.
- Website: the limit for join requests counts a whole IPv6 /64 network as one sender, and the admin page always lists every device that has access.

### Changed

- `tunnel` in the output of `status --json` is an object with a `state`.

## 0.1.0 (unreleased)

### Added

- `veilctl` with profiles, configuration validation, component discovery, `doctor` and the DNS commands. Commands for later phases report that they are unavailable.
- Veil profile schema, version 1.
- Component contract, version 1, with its JSON schema.
- Architecture, threat model, deployment and development documents, and the roadmap.
