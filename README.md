# Veil

**Privacy by architecture.** Veil is an open-source, self-hosted network privacy suite: a DNS resolver you control, and later a full VPN tunnel with verified leak prevention.

> **Status: 0.1.0, early development.** DNS protection works. The tunnel, kill switch and gateway do not exist yet. Do not rely on Veil to hide your traffic.

| Component | What it does | State |
| --- | --- | --- |
| **Veil** (this repository) | `veilctl`, shared documentation and schemas | Works for DNS |
| [Umbra](https://github.com/tg11-org/Veil-Umbra) | DNS resolution, encrypted DNS, cache and policy | Works |
| [Cloak](https://github.com/tg11-org/Veil-Cloak) | Client tunnel and kill switch | Configuration only |
| [Relay](https://github.com/tg11-org/Veil-Relay) | Gateway and routing | Configuration only |
| [Mist](https://github.com/tg11-org/Veil-Mist) | Research into traffic analysis resistance | Interface only |

Every component can be used alone. None needs a TG11 account, a hosted service or telemetry.

## Start

Install [Umbra](https://github.com/tg11-org/Veil-Umbra) first, then build `veilctl` with a current stable Rust toolchain:

```
cargo install --locked --path .
veilctl init
veilctl doctor
veilctl dns resolve example.com
```

## Commands

| Command | State |
| --- | --- |
| `init`, `status`, `doctor`, `version` | Works |
| `profile list`, `create`, `select` | Works |
| `config validate`, `export`, `import` | Works |
| `dns status`, `resolve`, `test`, `flush` | Works, through Umbra |
| `connect`, `disconnect`, `reconnect` | Phase 2 |
| `dns leak-test`, `relay list`, `status`, `test` | Phase 2 |
| `service start`, `stop`, `restart` | Phase 3 |

Commands that do not work yet say so and exit with status 69. Add `--json` to any command for machine-readable output.

## Documentation

- [Architecture](docs/architecture/overview.md)
- [Threat model](docs/security/threat-model.md): what Veil protects, and what it does not
- [Component contract](docs/protocols/component-contract.md)
- [Deployment](docs/deployment/README.md)
- [Development](docs/development/README.md)
- [Roadmap](docs/roadmap.md)

## License

[Mozilla Public License 2.0](LICENSE)
