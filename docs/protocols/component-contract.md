# Component contract, version 1

This is the interface between `veilctl` and the component programs, and the format of `veilctl --json`.

## Reply

A program called with `--json` prints one JSON object on standard output and nothing else there:

```json
{"contract_version": 1, "component": "umbra", "ok": true, "data": {}}
```

| Field | Meaning |
| --- | --- |
| `contract_version` | Always `1` for this version |
| `component` | `veil`, `cloak`, `relay`, `umbra` or `mist` |
| `ok` | `true` exactly when the exit status is 0 |
| `data` | The result. After a failure, `data.error` is a message for people |

The schema is [schemas/component-reply.v1.schema.json](../../schemas/component-reply.v1.schema.json).

A command-line usage error is the exception: it prints a message on standard error, no JSON, and exits with status 2.

## Exit status

| Status | Meaning |
| --- | --- |
| 0 | Success |
| 1 | The command ran and failed, or a check did not pass |
| 2 | Wrong command-line usage |
| 69 | The feature does not exist yet. `data.unavailable` is `true` |

A program must never report success for a feature that does not exist.

## Required commands

| Command | Required data |
| --- | --- |
| `version` | `version`: the semantic version of the program |
| `status` | `version`, and `state` |

| Component | Values of `state` |
| --- | --- |
| `umbra` | `running`, `unavailable` |
| `cloak` | `disconnected`, `waiting`, `connected`, `blocked`, `damaged` |
| `relay` | `stopped`, `running`, `damaged` |
| `mist` | `not-implemented` |

`damaged` means that protection is missing although it was started, so the exit status is 1.

Umbra also provides these, which `veilctl dns` uses:

| Command | Data |
| --- | --- |
| `status` | `settings` with `mode`, `dnssec`, `cache`, `query_logging` and `filtering` |
| `query NAME [TYPE]` | `status` (the DNS response code), `authenticated` and `records` |
| `test` | `checks`: a list of objects with `check`, `passed` and `detail` |
| `cache flush NAME` or `cache flush --all` | `flushed` |

Cloak also provides these:

| Command | Data |
| --- | --- |
| `check`, `status` | `settings` with `endpoint`, `kill_switch`, `ipv4`, `ipv6`, `restore_network_on_disconnect` and `intercept_standard_dns` |
| `up`, `reconnect` | `state`. They fail when the gateway does not answer, and traffic stays blocked |
| `down`, `down --restore` | `notes`: a list of messages for people |
| `leak-test` | `passed`, and `capture` with `tunnel_packets` and `leaks` |

## Compatibility

Adding a field or a command keeps the version. Readers must ignore fields they do not know. Removing a field, or changing its meaning or type, needs a new `contract_version`. `veilctl` refuses a version it does not know.

## Trust

`veilctl` runs programs found in `PATH`, with the rights of the user who called it. `VEIL_COMPONENT_DIR` makes it use one directory instead.
