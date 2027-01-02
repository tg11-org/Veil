# Deployment

| Goal | Install |
| --- | --- |
| Protect DNS on one device or network | Umbra and `veilctl` |
| Send all traffic through your own gateway | Relay and Umbra on a server; Cloak and `veilctl` on the device |

All steps are for Linux. There are no packages yet.

## DNS only

Follow the [Umbra deployment guide](https://github.com/tg11-org/Veil-Umbra/blob/main/docs/deployment.md), then use `veilctl` on the same machine:

```
veilctl init
veilctl doctor
veilctl dns test
```

`dns test` resolves `example.com` and `dnssec-failed.org`. `veilctl` does not change the system's DNS settings; the guide explains how to do that.

## Full tunnel

1. On the server, follow the [Relay deployment guide](https://github.com/tg11-org/Veil-Relay/blob/main/docs/deployment.md), which includes Umbra.
2. On the device, [install Cloak](https://github.com/tg11-org/Veil-Cloak#install), and exchange the public key for a `cloak.toml`.
3. On the device, copy [examples/full-tunnel.toml](../../examples/full-tunnel.toml), and set `relay.endpoint` to the address in `cloak.toml`. Then:

```
sudo veilctl config import full-tunnel.toml
sudo veilctl profile select full-tunnel
sudo veilctl connect
sudo veilctl dns leak-test
```

`veilctl connect` ends existing connections to the device, including SSH. `sudo veilctl disconnect` restores the original network settings.

## Rights

Cloak and Relay change network settings, so their commands need root. The Umbra control socket belongs to the service user, so `status`, `doctor` and `dns flush` need root too. With `sudo`, `veilctl` uses the profiles of root. Pass `--config-dir` to use your own:

```
sudo veilctl --config-dir ~/.config/veil doctor
```

`dns resolve` and `dns test` work for every user that can read `umbra.toml`.

## Backups

[deploy/backup](../../deploy/backup/README.md) saves the gateway's key, its clients and the website every day. Without a copy of the key, a new server cannot replace a lost one, and every client has to be set up again. [RESTORE.md](../../deploy/backup/RESTORE.md) has the steps to replace a lost server.

## More than one gateway

Number the gateways from 0, and give each one its own name, key and tunnel network. Then a device can have a profile for every gateway, and a lost server does not affect the others.

| Gateway | Name | Tunnel network |
| --- | --- | --- |
| 0 | `relay0.example.com` | 10.77.0.0/24 |
| 1 | `relay1.example.com` | 10.77.1.0/24 |

The DNS record of a gateway publishes its address. Do not use a web proxy such as Cloudflare's for it, because they do not carry WireGuard.

Use the IP address in `cloak.toml`, `relay.toml` and Veil profiles. Cloak does not look up names, because that would need DNS outside the tunnel. Other WireGuard programs can use the name.

## TG11 names

| Name | Use |
| --- | --- |
| `relay0.tg11.org` | First TG11 gateway, on UDP port 51820. It has only an IPv4 address, and accepts only clients that its operator added |
| `relay1.tg11.org` and so on | Reserved for more gateways |
| `veil.tg11.org` | Reserved for the project's website |

No program contacts these names by itself.
