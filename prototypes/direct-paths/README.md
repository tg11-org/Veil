# Prototype: direct paths

Shows that two devices of a group can exchange packets directly, and use the gateway when they cannot. The [design](../../docs/architecture/direct-paths.md) explains the method, its limits, and why it is not ready for use.

**Do not install this.** It is not reviewed, has no service files, and removes all peers except the gateway from the WireGuard interface that it is given.

| File | Purpose |
| --- | --- |
| `coordinator.py` | Runs on the gateway, and tells the devices of a group where the others are |
| `agent.py` | Runs on each device, and switches between the direct path and the gateway |
| `test.sh`, `test.py` | Test both with the real `veilrelay`, in containers without network access |

Run the tests with Docker, a kernel with WireGuard, and a checkout of Veil-Relay next to this repository:

```
prototypes/direct-paths/test.sh
```

They cover two homes, one home, a router that makes a direct path impossible, a device without the agent, another group, leaving a group without cooperating, a path that breaks both ways or one way, programs that stop, and a group member that tries to reach the network behind a device.
