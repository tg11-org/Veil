# Protocol for direct paths

Version 1. A device asks the gateway where the other devices of its group are. `veilrelay direct` answers, and `veil-direct` asks. The [design](../architecture/direct-paths.md) explains why it works this way.

## Transport

One TCP connection for each question, to the gateway's tunnel address, port 7765 unless configured. The question and the answer are each one line of JSON in UTF-8. The connection exists only inside the tunnel, so WireGuard encrypts it and proves who asks. A device must check that the connection really uses the tunnel, because the network it is in could use the same addresses.

Without a usable answer, for whatever reason, a device keeps its state for at most 10 seconds and then uses only the gateway. With an interval of more than 2.5 seconds, this is 4 intervals.

## Question

```json
{"version": 1, "local": ["192.168.1.10:51820"], "heard": ["KEY"]}
```

| Field | Meaning |
| --- | --- |
| `version` | 1. The gateway does not answer other versions |
| `local` | Up to 4 places in the home network where the device can be reached. The gateway ignores addresses that are not private |
| `heard` | Public keys of the devices from which direct packets arrived lately |

By asking, a device agrees that the others in its group learn where it is. A device that has not asked for 10 seconds or 4 intervals, whichever is longer, plus one interval, is no longer mentioned.

After a restart, the gateway closes the connection without an answer while the device hears one of its group that has not asked yet. Otherwise it would leave that one out, and end a path that works.

## Answer

```json
{"version": 1, "interval": 2.0, "devices": [
  {"key": "KEY", "addresses": ["10.77.0.3/32"], "endpoints": ["203.0.113.2:40003"], "direct_in": 1.5}
]}
```

| Field | Meaning |
| --- | --- |
| `interval` | Seconds until the next question |
| `devices` | The devices of the same group that take part. A device that is missing here must be removed at once |
| `key`, `addresses` | The device's public key and tunnel addresses |
| `endpoints` | Where to try, best first. Local places are included only for devices behind the same public address |
| `direct_in` | Seconds until both sides use the direct path. `null` means that they must use the gateway |

Unknown fields are ignored. Any other change needs a new version.
