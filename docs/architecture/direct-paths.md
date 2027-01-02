# Direct paths between devices

Status: a first version for [Windows](../../direct/README.md), off by default. It needs [Relay](https://github.com/tg11-org/Veil-Relay/blob/main/docs/deployment.md#let-devices-connect-directly) with `direct` turned on.

Normally, a packet from one device of a group to another goes through the gateway, even when both are in the same room. A direct path sends it straight to the other device, as Tailscale does, and uses the gateway only when that fails.

## Who can use it

It needs a small program on each device. Two or more Windows PCs in one group gain from it. One PC and an iPhone gain nothing.

| Pair | Possible? | What it needs |
| --- | --- | --- |
| Windows and Windows | Yes | `veil-direct` on both. The WireGuard app stays, because [its tunnels can be changed while they run](https://git.zx2c4.com/wireguard-windows/tree/docs/enterprise.md) |
| Linux | Not yet. The same logic passes its tests there | This work, moved into Cloak |
| iPhone and anything, with the WireGuard app | No, not with a fallback | An iPhone app of our own |
| iPhone with an app of our own | Yes, in principle | A new app and a paid [Apple developer membership](https://developer.apple.com/forums/thread/816045) |

The gain is speed and delay between two devices, mostly for large copies at home, and less traffic on the server. The gateway also can no longer see that traffic. How much faster it is was not measured. Reaching devices, their names and the groups already work without it.

### Why the iPhone app is not enough

The WireGuard app has a fixed list of peers. One could add the PC as a second peer by hand, but WireGuard sends to the peer with the most specific address and never tries another. Away from home, the phone would then lose the PC completely instead of using the gateway. The app has no way to learn a new address of the PC or to switch back.

## How it works

1. **Finding each other.** The gateway already sees the public address and port of each device, because WireGuard packets come from there. A coordinator on the gateway tells the devices of a group about each other. No outside service is involved.
2. **Getting through the routers.** Both devices send to each other at the same time. Each router then takes the other side's packets for answers. Behind the same router, the devices use their local addresses.
3. **Checking.** Each device adds the other as a WireGuard peer, but without a tunnel address. That peer carries only test packets. All real traffic still uses the gateway.
4. **Switching.** When both hear each other, both assign the tunnel address to the direct peer at the same moment. This has to be coordinated: WireGuard drops a packet that comes from a peer that does not own its source address, so one side alone cannot switch.
5. **Falling back.** Every interval, each side sends a packet. After about three silent intervals, the address goes back to the gateway.

The time between two rounds varies randomly. Otherwise two devices that lose each other would start every new handshake at the same moment, and WireGuard then drops both answers.

Encryption stays WireGuard's, with the keys that the devices already have. Private keys never leave a device.

## Only the same group

Today, the gateway enforces groups, because it sees every packet. It does not see direct packets, so each device has to enforce them:

- The coordinator reads the groups from `relay.toml` and mentions only devices of the same group. WireGuard proves who asks.
- A device accepts direct packets only from keys that it was told about, and only from that device's own address.
- After a change of group, the *other* devices drop the key within one interval. The device that left does not have to cooperate.
- If the coordinator does not answer for 10 seconds, all direct paths end, because nobody can say who is still in the group.
- Direct packets must reach only the device's own tunnel address, as with the gateway. Otherwise a group member could try to reach the network behind a device. Windows ensures this by itself, unless forwarding or "weak host receive" is on for the tunnel. The program checks both before it uses a direct path, and again every 30 seconds.

What becomes weaker:

- Leaving a group takes up to one interval. On the gateway it is immediate.
- A device whose program was killed keeps its last direct peers until the program starts again. Windows does that after a second, and the program then removes them.
- After someone turns on forwarding for the tunnel, up to 30 seconds pass until the program notices.
- Broadcast and multicast packets of a group member can reach a device directly. The gateway never passes them on.

## Privacy

Devices of a group learn each other's public address, which tells roughly where someone is, and behind the same router also the local address. Relay deliberately hides this today. It matters when a group has several people. Therefore a device takes part only when it runs the program, and nobody learns the address of one that does not. The program explains this, and asks before it turns itself on.

The internet providers of both sides can see that the two addresses exchange packets.

## Limits

- Some networks, mostly mobile and office ones, use a new port for each destination. A direct path to a device behind a similarly strict router then fails, and the gateway stays in use.
- A direct path needs the gateway. When it is down for more than about 10 seconds, direct paths end too. A short restart does not interrupt them.
- When a direct path breaks, the connection stops until the gateway takes over. That took about 10 seconds in the Windows test, with the normal check every 2 seconds. A device that loses its own address, because it is now in another network, goes back within about 2 seconds. Checking less often saves energy and makes this longer.
- IPv6 between the devices, port forwarding with UPnP, and several gateways are not covered.
- Cloak's kill switch allows WireGuard packets only to the gateway. It blocks direct paths today, which is safe. It would need an exception for each approved device, with leak tests.
- Test packets keep a phone's radio awake. On a phone, a program should look for a path only while two devices exchange traffic.
- The coordinator is a running process on the gateway, reachable by all clients through the tunnel. It needs an independent security review.

## Steps from here

1. Try it between two real homes, and measure the speed.
2. An installer, and a signature so that Windows trusts the program.
3. Move the agent into Cloak for Linux, with exceptions in its kill switch.
4. Decide about an iPhone app. Until then, iPhones use the gateway.
