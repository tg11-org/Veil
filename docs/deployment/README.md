# Deployment

Only Umbra can be deployed today. Follow the [Umbra deployment guide](https://github.com/tg11-org/Veil-Umbra/blob/main/docs/deployment.md), then use `veilctl` on the same machine:

```
veilctl init
veilctl doctor
veilctl dns test
```

`dns test` resolves `example.com` and `dnssec-failed.org`. `veilctl` does not change the system's DNS settings; the guide explains how to do that.

The Umbra control socket belongs to the service user, so `status`, `doctor` and `dns flush` need the right to reach it. Run them with `sudo`, and pass `--config-dir` to keep using your own profiles:

```
sudo veilctl --config-dir ~/.config/veil doctor
```

`dns resolve` and `dns test` work for every user that can read `umbra.toml`.

## Names reserved for TG11 hosting

`veil.tg11.org`, `cloak.tg11.org`, `relay.tg11.org`, `umbra.tg11.org` and `mist.tg11.org` are proposals. Nothing is deployed there by this project, and no program contacts them.
