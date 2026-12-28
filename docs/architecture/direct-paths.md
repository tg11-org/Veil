# Direct paths between devices

Status: designed, with a [prototype](../../prototypes/direct-paths/README.md) that works in tests. Not part of any release, and not installed anywhere.

Today, a packet from one device of a group to another goes through the gateway, even when both are in the same room. A direct path sends it straight to the other device, as Tailscale does, and uses the gateway only when that fails.

## Is it worth it yet?

**Not for daily use yet.** The method works, but it needs a small program on each device, and it only runs on Linux so far. Phones and Windows PCs, which most people would connect, cannot use it.

| Pair | Possible? | What it needs |
| --- | --- | --- |
| Linux and Linux | Yes, tested | This work, moved from the prototype into Cloak |
| Windows and Windows or Linux | Probably, not tested | A Windows version of the program. The WireGuard app can stay, because [its tunnels can be changed while they run](https://git.zx2c4.com/wireguard-windows/tree/docs/enterprise.md) |
| iPhone and anything, with the WireGuard app | No, not with a fallback | An iPhone app of our own |
| iPhone with an app of our own | Yes, in principle | A new app and a paid [Apple developer membership](https://developer.apple.com/forums/thread/816045) |

The gain is speed and delay between two devices, mostly for large copies at home, and less traffic on the server. The gateway also can no longer see that traffic. How much faster it is was not measured. Reaching devices, their names and the groups already work without it.

The Windows client of Phase 4 is therefore the step that makes this useful.

### Why the iPhone app is not enough

The WireGuard app has a fixed list of peers. One could add the PC as a second peer by hand, but WireGuard sends to the peer with the most specific address and never tries another. Away from home, the phone would then lose the PC completely instead of using the gateway. The app has no way to learn a new address of the PC or to switch back.

## How it works

1. **Finding each other.** The gateway already sees the public address and port of each device, because WireGuard packets come from there. A coordinator on the gateway tells the devices of a group about each other. No outside service is involved.
2. **Getting through the routers.** Both devices send to each other at the same time. Each router then takes the other side's packets for answers. Behind the same router, the devices use their local addresses.
3. **Checking.** Each device adds the other as a WireGuard peer, but without a tunnel address. That peer carries only test packets. All real traffic still uses the gateway.
4. **Switching.** When both hear each other, both assign the tunnel address to the direct peer at the same moment. This has to be coordinated: WireGuard drops a packet that comes from a peer that does not own its source address, so one side alone cannot switch.
5. **Falling back.** Every interval, each side sends a packet. After about three silent intervals, the address goes back to the gateway.

Encryption stays WireGuard's, with the keys that the devices already have. Private keys never leave a device.

## Only the same group

Today, the gateway enforces groups, because it sees every packet. It does not see direct packets, so each device has to enforce them:

- The coordinator reads the groups from `relay.toml` and mentions only devices of the same group. WireGuard proves who asks.
- A device accepts direct packets only from keys that it was told about, and only from that device's own address.
- After a change of group, the *other* devices drop the key within one interval. The device that left does not have to cooperate.
- If the coordinator does not answer for 10 seconds, all direct paths end, because nobody can say who is still in the group.
- A firewall rule limits direct packets to the device's own tunnel address, as the gateway does. Without it, a group member could try to reach the network behind a device.

What becomes weaker:

- Leaving a group takes up to one interval. On the gateway it is immediate.
- A device whose program was killed keeps its last direct peers until the program starts again. A real version needs a supervisor that cleans up.

## Privacy

Devices of a group learn each other's public address, which tells roughly where someone is, and behind the same router also the local address. Relay deliberately hides this today. It matters when a group has several people. Therefore a device takes part only when it runs the program, and nobody learns the address of one that does not. A real version should ask on each device, and be off by default.

The internet providers of both sides can see that the two addresses exchange packets.

## Limits

- Some networks, mostly mobile and office ones, use a new port for each destination. A direct path to a device behind a similarly strict router then fails, and the gateway stays in use.
- A direct path needs the gateway. When it is down, direct paths end too.
- When a direct path breaks, the connection stops until the gateway takes over. That took about 5 seconds in the tests, with a check every second. Checking less often saves energy and makes this longer.
- IPv6 between the devices, port forwarding with UPnP, and several gateways are not covered.
- Cloak's kill switch allows WireGuard packets only to the gateway. It blocks direct paths today, which is safe. It would need an exception for each approved device, with leak tests.
- Test packets keep a phone's radio awake. A real version should look for a path only while two devices exchange traffic.
- Relay has no running process today. The coordinator would be one, reachable by all clients through the tunnel, and needs a security review.

## Steps from here

1. Windows client (Phase 4), because most devices would use it.
2. Move the coordinator into Relay as an optional service, and the agent into the clients, off by default. Add the exceptions to Cloak's kill switch.
3. Look for paths only on demand, and measure the speed on real networks.
4. Decide about an iPhone app. Until then, iPhones use the gateway.
