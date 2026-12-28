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
- Device groups on the website's admin page: create, rename and delete groups, and move devices between them.
- [Direct connections between Windows PCs](direct/README.md) of the same group, next to the WireGuard app. Off until someone turns it on, on each PC and on the gateway.
- `deploy/backup/`: a daily backup of a gateway and its website, with steps to restore it.

### Security

- Website: updated FastAPI, Starlette, Uvicorn and python-multipart. The site also refuses requests larger than 64 KB.

### Fixed

- Website: the limit for join requests counts a whole IPv6 /64 network as one sender, and the admin page always lists every device that has access.

### Changed

- `tunnel` in the output of `status --json` is an object with a `state`.

## 0.1.0 (unreleased)

### Added

- `veilctl` with profiles, configuration validation, component discovery, `doctor` and the DNS commands. Commands for later phases report that they are unavailable.
- Veil profile schema, version 1.
- Component contract, version 1, with its JSON schema.
- Architecture, threat model, deployment and development documents, and the roadmap.
