# Contributing

1. Open an issue before a large change, so that the approach can be agreed first.
2. Work on a branch, and open a pull request against `main`.
3. Make sure that these pass:

```
cargo fmt --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
```

When `veilctl` or the component contract changes, also run `integration-tests/umbra.sh`. It needs Docker and a checkout of Veil-Umbra.

The [development guide](docs/development/README.md) has the conventions for all Veil repositories.

Never commit private keys, credentials, query logs or packet captures from real networks.

Contributions are accepted under the [Mozilla Public License 2.0](LICENSE).
