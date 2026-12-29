# Development

These conventions apply to all five repositories.

## Build and test

Install a current stable Rust toolchain. Version 0.1.0 was developed with Rust 1.100.

```
cargo fmt --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
```

CI runs the same commands on x86-64 and ARM64 Linux. `veilctl` is also tested on Windows, and `veil-direct` with the real WireGuard app. Umbra, Cloak and Relay target Linux.

Umbra, Cloak and Relay each have an offline integration suite, `scripts/integration-test.sh`. This repository tests them together, with checkouts of the others next to it:

- `integration-tests/umbra.sh` runs `veilctl` with a real Umbra.
- `integration-tests/direct-paths/test.sh` tests direct paths between devices with a real Relay.
- `integration-tests/full-tunnel.sh` installs everything on machines that run systemd, connects, restarts both ends, and checks for leaks.

All of them need Docker, and those with a tunnel also need a kernel with WireGuard. WSL 2 works.

After a change to a configuration structure, regenerate its schema with `UPDATE_SCHEMA=1 cargo test`.

## Conventions

- `unsafe` code is forbidden by a lint. An exception needs a review and a written reason.
- Unknown configuration keys are errors.
- Unavailable features exit with status 69 and never pretend to succeed.
- Every privacy claim in a document needs a test, or a note that it is a plan.
- Tests that change network settings run only in a container or network namespace of their own. Tests never send real browsing data, credentials or private network details anywhere.
- Prefer the standard library and the operating system to a new dependency.

## Branches and releases

Work happens on branches and reaches `main` through a reviewed pull request.

Each repository follows [Semantic Versioning](https://semver.org) on its own. Before 1.0.0, a minor release may contain incompatible changes, and the changelog lists them. Two other numbers are independent of the program version: `schema_version` in configuration files, and `contract_version` in [JSON output](../protocols/component-contract.md).
