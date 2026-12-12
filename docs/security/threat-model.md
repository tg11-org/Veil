# Threat model

Veil moves trust, and reduces who can see what. It does not make anyone anonymous or invisible.

This document covers the whole design. Today only DNS protection through Umbra exists. The tunnel rows describe Phase 2 goals, not present behavior.

## What each party can see

| Party | DNS only, recursive | DNS only, encrypted upstream | Full tunnel (Phase 2) |
| --- | --- | --- | --- |
| Local network and ISP | Destinations and all DNS queries. Umbra's queries are plaintext | Destinations, and that DNS over TLS is used | That a tunnel exists, its endpoint, timing and volume |
| Relay operator | Not involved | Not involved | Client address, all destinations, timing, and any unencrypted content |
| Umbra operator | All DNS queries of its clients | All DNS queries of its clients | All DNS queries of its clients |
| Upstream DNS provider | Not involved | All queries that the cache does not answer, from Umbra's address | The same, if one is configured |
| Authoritative DNS servers | Queries for their zones, from Umbra's address | Queries from the upstream provider | Queries from Umbra's address |
| Destination | The client's address | The client's address | The Relay's address, plus whatever the application reveals |

Two results matter most:

- **Recursive mode does not hide DNS from an ISP by itself.** Authoritative servers generally do not offer encryption, so Umbra's own queries are readable on the network it uses. Recursive mode removes the central DNS provider. To hide queries from the ISP as well, run Umbra behind a tunnel or on another network, or use encrypted upstreams.
- **Whoever runs the Relay is in the position the ISP had.** Self-hosting makes that person you, but the hosting provider can still see the Relay's traffic.

## What Veil protects

| Threat | Protection | State |
| --- | --- | --- |
| ISP or network changes DNS answers | DNSSEC validation, for signed zones | Works |
| ISP reads DNS queries | Encrypted upstreams, or the tunnel | Encrypted upstreams work |
| Fallback to the ISP resolver | There is none. Failures return SERVFAIL | Works |
| A false encrypted DNS server | Certificate and name verification, always on | Works |
| Traffic leaks while the tunnel connects, fails or stops | Kill switch that is active before the tunnel and stays after a crash | Phase 2 |
| IPv6 leaks | IPv6 is tunneled or blocked | Phase 2 |
| Unknown clients use the gateway or resolver | WireGuard peer keys; Umbra access lists, with loopback as the default | Umbra works |
| Queries recorded on disk | Query logging is off by default | Works |

## What Veil does not protect against

- Someone who observes both ends of a tunnel and correlates timing and volume.
- Identification by cookies, accounts, browser fingerprints or other application behavior.
- Malware or an administrator on the client, the Relay or the Umbra host.
- Forged answers for zones that are not signed. Most domains are not.
- The server name that many TLS connections reveal when traffic is not tunneled.
- An application that brings its own encrypted DNS. Veil cannot always detect or redirect it. In full-tunnel mode its traffic still goes through the tunnel, but Umbra's policy does not apply to it.

## DNSSEC is not encryption

DNSSEC proves that an answer came from the zone's owner and was not changed. Everyone on the path can still read the query and the answer. Encryption of DNS comes from DNS over TLS, DNS over HTTPS or the tunnel.

## Rules for every component

1. Fail closed. When protection cannot be provided, traffic or queries stop.
2. Never fall back from an encrypted mode to plaintext, or from Umbra to the system resolver.
3. Never disable certificate validation, and offer no setting for it.
4. Never log queries, destinations, packet contents or credentials by default.
5. Send no telemetry.
6. Never intercept TLS or install root certificates.
7. Never run an unauthenticated public proxy. A public resolver needs an explicit setting.
8. Run with the least privilege that works, and keep management interfaces local.
9. Store secrets outside configuration files, readable only by the service.
10. Use no cryptography of our own.
