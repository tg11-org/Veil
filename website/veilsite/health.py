"""Turns what the server reports into plain words: what is wrong, what could
not be checked, and what is fine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# The backup runs once a day, up to 15 minutes late.
BACKUP_MAX_AGE = 30 * 3600

PROBLEM, UNKNOWN, OK = "problem", "unknown", "ok"


@dataclass(frozen=True)
class Check:
    level: str
    title: str
    detail: str
    # How long ago the thing in the title happened.
    age: Optional[int] = None


@dataclass
class Health:
    checks: list[Check] = field(default_factory=list)
    # How long the gateway has been counting, if that is known.
    gateway_seconds: Optional[int] = None

    def count(self, level: str) -> int:
        return sum(check.level == level for check in self.checks)

    @property
    def level(self) -> str:
        return next((level for level in (PROBLEM, UNKNOWN) if self.count(level)), OK)

    @property
    def summary(self) -> str:
        problems, unknown = self.count(PROBLEM), self.count(UNKNOWN)
        if problems:
            return f"{problems} problem{'s' if problems != 1 else ''} with Veil"
        if unknown:
            return (f"No problems found, but {unknown} "
                    f"thing{'s' if unknown != 1 else ''} could not be checked")
        return "Veil is working"


def assess(status: Optional[dict[str, Any]], server: dict[str, Any], *,
           left_behind: int = 0) -> Health:
    """`status` is what veilrelay says, None if it gave no answer. `server` is
    the helper's answer to "health", empty if it gave none."""
    units = server.get("units") or {}
    relay = units.get("veilrelay.service") or {}
    running = (status or {}).get("state") == "running"
    checks = [_gateway(status), _dns(server.get("dns") or {}, units),
              *_backup(server.get("backup"), units), *_helpers(units), _restart(units)]
    if left_behind:
        checks.append(Check(
            PROBLEM, "The gateway still accepts a device that should have no access"
            if left_behind == 1 else
            f"The gateway still accepts {left_behind} devices that should have no access",
            "You denied or removed the request before. Use Remove access on the Admin page "
            "again."))
    order = (PROBLEM, UNKNOWN, OK)
    checks.sort(key=lambda check: order.index(check.level))
    return Health(checks, relay.get("active_seconds")
                  if running and relay.get("active") == "active" else None)


def _gateway(status: Optional[dict[str, Any]]) -> Check:
    state = (status or {}).get("state")
    if state == "running":
        return Check(OK, "The gateway is running", "Devices can connect to Veil.")
    if state == "stopped":
        return Check(PROBLEM, "The gateway is stopped",
                     "No device can connect. Devices that have Veil turned on may have no "
                     "internet until they turn it off or the gateway runs again.")
    if state == "damaged":
        return Check(PROBLEM, "The gateway is not running properly",
                     "A part of it is missing on the server, so devices may not connect. "
                     "Restarting the gateway on the server should repair it.")
    return Check(UNKNOWN, "The gateway could not be checked",
                 "The website got no usable answer from it. That does not mean it is down: if "
                 "your devices work, it is running.")


def _dns(dns: dict[str, Any], units: dict[str, Any]) -> Check:
    state, answers = dns.get("state"), dns.get("answers")
    unit = units.get("veil-umbra.service") or {}
    if state == "unavailable" or unit.get("active") in {"inactive", "failed"}:
        return Check(PROBLEM, "The name service is not running",
                     "It finds the address behind names such as example.com. Without it, most "
                     "websites and apps do not work on connected devices.")
    if state == "running" and answers is False:
        return Check(PROBLEM, "The name service runs, but does not find names",
                     "A test lookup failed, so most websites and apps may not work on connected "
                     "devices. Open this page again in a minute to see if it was brief.")
    if state == "running" and answers:
        return Check(OK, "The name service is running", "It answered a test lookup.")
    if state == "running":
        return Check(UNKNOWN, "The name service runs, but could not be tested",
                     "It does not accept questions from the server itself.")
    return Check(UNKNOWN, "The name service could not be checked",
                 "If websites open on a connected device, it is working.")


def _backup(backup: Optional[dict[str, Any]], units: dict[str, Any]) -> list[Check]:
    job = units.get("veil-backup.service") or {}
    timer = units.get("veil-backup.timer") or {}
    checks = []
    if backup is None:
        checks.append(Check(UNKNOWN, "The server backup could not be checked",
                            "The website could not see the backup files."))
    elif backup.get("age_seconds") is None:
        checks.append(Check(PROBLEM, "There is no server backup",
                            "If the server broke now, every device would have to be set up "
                            "again."))
    elif backup["age_seconds"] > BACKUP_MAX_AGE:
        checks.append(Check(PROBLEM, "The last good server backup is too old",
                            "There should be one every day. Changes since then are not saved.",
                            backup["age_seconds"]))
    else:
        checks.append(Check(OK, "The server backup is up to date",
                            "It is made every day and kept on the server. Copies on other "
                            "computers cannot be checked from here.", backup["age_seconds"]))
    if job.get("active") == "failed":
        checks.append(Check(PROBLEM, "The latest try to make a backup failed",
                            "Older backups are still there. The reason is in the server's log "
                            "for veil-backup."))
    if timer and timer.get("active") != "active":
        checks.append(Check(PROBLEM, "The daily backup is turned off",
                            "No new backups are made until it is turned on again on the server."))
    return checks


def _helpers(units: dict[str, Any]) -> list[Check]:
    """Parts that a server may leave off on purpose."""
    checks = []
    for unit, title, detail in (
        ("veil-umbra-names.path", "Changes to device names are not picked up",
         "Names that already work keep working. New or changed ones do not."),
        ("veilrelay-direct.service", "Direct connections between PCs are not working",
         "The PCs still reach each other through the gateway, only slower."),
    ):
        state = units.get(unit) or {}
        if state.get("starts_at_boot") and state.get("active") in {"inactive", "failed"}:
            checks.append(Check(PROBLEM, title, detail))
    return checks


def _restart(units: dict[str, Any]) -> Check:
    needed = {"veilrelay.service": "the gateway", "veil-umbra.service": "the name service",
              "veil-backup.timer": "the daily backup"}
    off = [name for unit, name in needed.items()
           if unit in units and not units[unit].get("starts_at_boot")]
    if off:
        return Check(PROBLEM, "Veil would not fully come back after a server restart",
                     f"These do not start by themselves: {', '.join(off)}.")
    if not set(needed) <= set(units):
        return Check(UNKNOWN, "Starting after a server restart could not be checked",
                     "The website could not see how the services are set up.")
    return Check(OK, "Veil is set to start by itself after a server restart",
                 "This looks at the settings. It does not test a restart.")


def devices(status: Optional[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    """The latest seen first. None if the gateway does not list them now."""
    if (status or {}).get("state") != "running":
        return None

    def age(peer: dict[str, Any]) -> float:
        seconds = peer.get("seconds_since_handshake")
        return float("inf") if seconds is None else seconds

    return sorted(status.get("peers", []), key=lambda peer: (age(peer), peer["name"]))
