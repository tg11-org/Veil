# Direct connections for Windows

`veil-direct` lets the Windows PCs of a Veil group send to each other directly, without the way over the server. It runs next to the normal WireGuard app, which stays as it is. When a direct connection does not work, or stops working, traffic goes over the server as before.

> **Status: 0.1.0, early development.** Tested on a GitHub machine with the real WireGuard app, and once for a short time between two PCs on different home connections. The speed has not been measured. Nobody has reviewed the code independently.

## Before you turn it on

The other PCs in your group that turn this on learn your PC's home internet address, and you learn theirs. It tells roughly where someone is. PCs behind the same router also learn each other's local address. Everyone else learns nothing, and neither do PCs in the group that leave it off.

It is therefore off until someone turns it on, on each PC, and it asks first.

## What it needs

- Windows 10 or 11, with the WireGuard app and an active Veil tunnel
- a server with [direct paths turned on](https://github.com/tg11-org/Veil-Relay/blob/main/docs/deployment.md#let-devices-connect-directly)
- two or more PCs in the same group that turn it on. iPhones and other devices keep using the server

## Use

There is no installer yet. Build the program with `cargo build -p veil-direct --release --locked`, and open PowerShell with "Run as administrator":

| Command | What it does |
| --- | --- |
| `veil-direct enable` | Explains the above, asks, and turns it on. It stays on after a restart |
| `veil-direct status` | Shows which PCs are connected directly |
| `veil-direct disable` | Turns it off, and removes the service |

Afterwards, use the copy in `C:\Program Files\Veil`: `& "C:\Program Files\Veil\veil-direct.exe" status` in PowerShell, or the same without `& ` in Command Prompt.

`enable` copies the program to `C:\Program Files\Veil` and adds the Windows service "Veil direct connections". It changes no firewall rule and no setting of the WireGuard app. While it runs, the app shows the other PCs as additional peers.

## If Windows blocks the program

The program is not signed yet, so an antivirus program can block it. `enable` then says so and leaves direct connections off. Do not turn off the antivirus program for it.

## If a PC stays on the server

- Some routers and mobile networks do not allow direct connections. Nothing is broken then.
- It takes no part while Windows passes packets from the tunnel on to other networks, for example with internet sharing. Otherwise the others could reach your home network. `C:\Program Files\Veil\direct.log` says so.
- A PC that another entry in the tunnel's settings already covers is left alone.

## How it works

The [design](../docs/architecture/direct-paths.md) explains the method and its limits, and the [protocol](../docs/protocols/direct-paths.md) is what the PCs and the server say to each other.

`cargo test -p veil-direct` runs two simulated PCs. `tests/windows` uses the real WireGuard app and runs only on GitHub, because it installs tunnels. `integration-tests/direct-paths` tests the same logic with the real Relay on Linux.
