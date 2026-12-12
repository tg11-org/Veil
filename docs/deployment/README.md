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

## Names reserved for TG11 hosting

`veil.tg11.org`, `cloak.tg11.org`, `relay.tg11.org`, `umbra.tg11.org` and `mist.tg11.org` are proposals. Nothing is deployed there by this project, and no program contacts them.
