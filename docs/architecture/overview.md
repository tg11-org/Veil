# Architecture

Veil is a set of programs that work alone or together. No component needs a TG11 account or any TG11-hosted service.

| Component | Program | Repository | Responsibility | State |
| --- | --- | --- | --- | --- |
| Veil | `veilctl` | Veil | Profiles, diagnostics and one command line for the suite | Works |
| Umbra | `veil-umbra` | Veil-Umbra | DNS resolver, encrypted DNS, cache and policy | Works |
| Cloak | `veil-cloak` | Veil-Cloak | Client tunnel, kill switch and leak prevention | Full tunnels work on Linux |
| Relay | `veilrelay` | Veil-Relay | Gateway, routing, NAT and peers | Works on Linux |
| Mist | `veil-mist` | Veil-Mist | Research into traffic analysis resistance | Interface only |

Aegis, a possible post-quantum transport, is a separate later project. Nothing here depends on it.

## How the parts fit together

In full-tunnel mode, traffic takes this path:

```
applications -> Cloak == WireGuard ==> Relay -> internet
                                         |
system DNS ---> Cloak == WireGuard ==> Umbra -> authoritative DNS servers
```

In DNS-only mode, applications use the ordinary network and only DNS goes through Umbra:

```
applications ------------------------------------> internet
system DNS ---> Umbra -> authoritative servers, or DNS over TLS upstreams
```

## Rules between components

- **Dependencies point one way.** `veilctl` calls the components. Components never call `veilctl` or each other. Relay gives Umbra the names of its clients through a [file](../protocols/component-contract.md#device-names-file).
- **The interface is a process, not a library.** `veilctl` runs a component with `--json` and reads one JSON object. The [component contract](../protocols/component-contract.md) defines it. This keeps each repository independently buildable, and avoids shared crates that would have to be released together.
- **Each component owns its configuration file.** A Veil profile states what the user expects, and `veilctl doctor` reports differences. `veilctl connect` refuses to connect when there are any. Veil never edits a component's file, so a setting has exactly one place that controls it.
- **Established implementations do the critical work.** WireGuard encrypts tunnels, Unbound resolves and validates DNS, and nftables enforces network policy. Veil generates and checks their configuration.

## Configuration

| File | Owner | Schema |
| --- | --- | --- |
| `<config dir>/profiles/<name>.toml` | `veilctl` | [schemas/veil.v1.schema.json](../../schemas/veil.v1.schema.json) |
| `/etc/veil-umbra/umbra.toml` | Umbra | `config/umbra.v1.schema.json` in Veil-Umbra |
| `/etc/veil-cloak/cloak.toml` | Cloak | `config/cloak.v1.schema.json` in Veil-Cloak |
| `/etc/veilrelay/relay.toml` | Relay | `config/relay.v1.schema.json` in Veil-Relay |

Every file starts with `schema_version`. A program refuses a version it does not know, and treats an unknown key as an error, so that a misspelled privacy setting is never ignored. The schemas are generated from the code, and a test fails when they are out of date.

Configuration files never contain secrets. They name the files that hold private keys.

## Operating modes

| Mode | Meaning | Available |
| --- | --- | --- |
| `dns-only` | Only DNS is protected, by Umbra | Now |
| `full-tunnel` | All traffic and DNS use the tunnel | Now |
| `private-network` | Reach private networks and internal DNS zones | Not planned in detail yet |
| `proxy-only` | Applications opt in through an authenticated local proxy | Phase 4 |
| `split-tunnel` | Selected networks or applications use the tunnel | Phase 4 |

Multi-hop is Phase 5. It is not in the schema yet, because its design is open.

Split tunneling means that some traffic is visible to the local network and the ISP. The client will say so when the mode is selected.
