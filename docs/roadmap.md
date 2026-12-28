# Roadmap

Phases finish when their exit criteria pass in automated tests. There are no dates.

## Phase 0: Foundation (done in 0.1.0)

- [x] Buildable projects in all five repositories, with formatting, linting, tests and CI
- [x] Architecture, threat model and component contract
- [x] Versioned configuration schemas
- [x] Initial `veilctl`

## Phase 1: DNS MVP (0.1.0 of Umbra)

- [x] Recursive resolution and DNSSEC validation through Unbound
- [x] DNS over TLS upstreams with certificate verification and no fallback
- [x] UDP, TCP, DoT and DoH listeners
- [x] Cache management, DNS policies, private zones, conditional forwarding
- [x] Diagnostics, offline integration tests, systemd unit and container image
- [ ] Run the systemd unit on real x86-64 and ARM64 servers
- [ ] Packages for Debian and Ubuntu
- [ ] Policy lists that update by themselves, if users want them

## Phase 2: Full tunnel (0.2.0)

- [x] Relay: WireGuard interface, peers, forwarding and NAT on Linux
- [x] Cloak: WireGuard interface, routes for IPv4 and IPv6, DNS settings
- [x] Kill switch in nftables, installed before the tunnel and kept after a crash
- [x] Restore the original network settings after an intentional disconnect
- [x] Reconnection and network changes
- [x] `veilctl connect`, `disconnect`, `reconnect`, `relay` and `dns leak-test`
- [x] Adding and removing clients with `veilrelay peer`
- [x] Run on a real server
- [ ] Run on a physical client

Exit criteria, all in isolated network namespaces with packet capture on the external interface: no packet leaves outside the tunnel during connection, interruption, gateway failure, process kill, reconnection and disconnection; an unknown peer gets no reply; the original settings return.

## Phase 3: Management

- [x] Device groups: clients in the same group, such as one person's phone and computer, can reach each other through the gateway, while clients in other groups stay isolated. Groups are set per client in `relay.toml` and on the website's admin page.
- [x] Device names: reach a group's devices by name through Umbra, such as `phone.veil`. Names are set on the website's admin page or with `veilrelay peer hostname`.
- [ ] Device groups, next step: direct paths between devices when both can be reached, instead of a hosted service such as Tailscale. [Designed](architecture/direct-paths.md), and a prototype passes its tests on Linux. It becomes useful with the Windows client of Phase 4. iPhones keep using the gateway unless there is an app of our own.
- [ ] Deployment automation
- [ ] `veilctl service`, `relay test`, health monitoring, and packages for all components
- [ ] Benchmarks of CPU, memory and throughput

## Phase 4: Platforms

- [ ] Windows client, then other systems
- [ ] Authenticated HTTP CONNECT and SOCKS5 proxies
- [ ] Split tunneling
- [ ] Optional graphical interface and optional TG11Accounts integration

## Phase 5: Research

- [ ] Mist, multi-hop gateways and DNS over QUIC
- [ ] A native Rust resolver as an alternative to Unbound
- [ ] Aegis, only after independent cryptographic review
