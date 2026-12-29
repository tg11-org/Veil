# Veil

**Privacy by architecture.** Veil is an open-source, self-hosted network privacy suite: a DNS resolver you control, and a full VPN tunnel with tested leak prevention.

> **Status: 0.2.0, early development.** DNS protection and full tunnels work on Linux. Automated tests check for leaks with packet capture, but nobody has reviewed the code independently. Do not rely on Veil where a leak would put you in danger.

| Component | What it does | State |
| --- | --- | --- |
| **Veil** (this repository) | `veilctl`, shared documentation and schemas | Works |
| [Umbra](https://github.com/tg11-org/Veil-Umbra) | DNS resolution, encrypted DNS, cache and policy | Works |
| [Cloak](https://github.com/tg11-org/Veil-Cloak) | Client tunnel and kill switch | Full tunnels work on Linux |
| [Relay](https://github.com/tg11-org/Veil-Relay) | Gateway and routing | Works on Linux |
| [Mist](https://github.com/tg11-org/Veil-Mist) | Research into traffic analysis resistance | Interface only |
| [veil-direct](direct/README.md) (this repository) | Direct connections between the Windows PCs of a group | First version, off by default |

Every component can be used alone. None needs a TG11 account, a hosted service or telemetry.

## Start

Install [Umbra](https://github.com/tg11-org/Veil-Umbra) first, then build `veilctl` with a current stable Rust toolchain:

```
cargo install --locked --path .
veilctl init
veilctl doctor
veilctl dns resolve example.com
```

This protects DNS only. For a full tunnel, see [Deployment](docs/deployment/README.md).

## Commands

| Command | State |
| --- | --- |
| `init`, `status`, `doctor`, `version` | Works |
| `profile list`, `create`, `select` | Works |
| `config validate`, `export`, `import` | Works |
| `dns status`, `resolve`, `test`, `flush` | Works, through Umbra |
| `connect`, `disconnect`, `reconnect`, `dns leak-test` | Works, through Cloak |
| `relay list`, `status` | Works. `status` is for the gateway itself |
| `relay test` | Phase 3 |
| `service start`, `stop`, `restart` | Phase 3 |

Commands that do not work yet say so and exit with status 69. `connect` refuses to connect when Cloak's configuration protects less than the active profile promises. Add `--json` to any command for machine-readable output.

## Documentation

- [Architecture](docs/architecture/overview.md)
- [Threat model](docs/security/threat-model.md): what Veil protects, and what it does not
- [Component contract](docs/protocols/component-contract.md)
- [Deployment](docs/deployment/README.md)
- [Development](docs/development/README.md)
- [Roadmap](docs/roadmap.md)
- [Website](website/README.md): veil.tg11.org

## License

[Mozilla Public License 2.0](LICENSE)
