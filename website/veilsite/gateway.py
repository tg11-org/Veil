"""Talks to the gateway helper, which runs veilrelay as root.

The web service has no rights on the gateway itself. It sends one JSON
command over a Unix socket to veilsite-gateway (see helper/), which accepts
only status, health, adding and removing clients whose name starts with "web-",
and changing groups and hostnames.
"""

from __future__ import annotations

import json
import re
import socket
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

PUBLIC_KEY = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=\Z")
GROUP = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}\Z")
HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?\Z")
PEER_PREFIX = "web-"


class GatewayError(Exception):
    pass


def valid_public_key(key: str) -> bool:
    return bool(PUBLIC_KEY.match(key))


def valid_group(group: str) -> bool:
    """The same rule as in Relay."""
    return bool(GROUP.match(group))


def valid_hostname(hostname: str) -> bool:
    """The same rule as in Relay."""
    return bool(HOSTNAME.match(hostname))


def peer_name(request_id: int, name: str) -> str:
    """A gateway client name such as web-12-dana. At most 32 characters."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    prefix = f"{PEER_PREFIX}{request_id}"
    slug = slug[: 32 - len(prefix) - 1].rstrip("-")
    return f"{prefix}-{slug}" if slug else prefix


@dataclass
class NewPeer:
    name: str
    address: str
    gateway_public_key: str


class Gateway:
    # Longer than the helper waits for veilrelay. Otherwise a slow change could
    # still happen after the site reported that it failed.
    def __init__(self, socket_path: str, timeout: float = 75):
        self.socket_path = socket_path
        self.timeout = timeout

    def _call(self, command: dict[str, Any]) -> dict[str, Any]:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout)
                sock.connect(self.socket_path)
                sock.sendall(json.dumps(command).encode() + b"\n")
                sock.shutdown(socket.SHUT_WR)
                chunks = []
                while chunk := sock.recv(65536):
                    chunks.append(chunk)
        except OSError as error:
            raise GatewayError(f"the gateway helper cannot be reached: {error}") from error
        try:
            reply = json.loads(b"".join(chunks))
        except ValueError as error:
            raise GatewayError("the gateway helper sent an unreadable answer") from error
        if not reply.get("ok"):
            raise GatewayError(reply.get("error") or "the gateway refused the command")
        return reply.get("data") or {}

    def status(self) -> dict[str, Any]:
        return self._call({"action": "status"})

    def health(self) -> dict[str, Any]:
        """How the services and the backup are. See the helper."""
        return self._call({"action": "health"})

    def add(self, name: str, public_key: str, group: Optional[str] = None) -> NewPeer:
        command = {"action": "add", "name": name, "public_key": public_key}
        if group:
            command["group"] = group
        data = self._call(command)
        addresses = [str(a) for a in data.get("addresses", [])]
        ipv4 = [a for a in addresses if ":" not in a]
        match = re.search(
            r'^\[peer\][^\[]*?^public_key\s*=\s*"([^"]+)"',
            data.get("client_config", ""),
            re.MULTILINE | re.DOTALL,
        )
        if not addresses or not match:
            raise GatewayError("the gateway added the client but its answer is incomplete")
        return NewPeer(
            name=name,
            address=", ".join(ipv4 + [a for a in addresses if a not in ipv4]),
            gateway_public_key=match.group(1),
        )

    def set_group(self, name: str, group: Optional[str]) -> None:
        self._call({"action": "group", "name": name, "group": group})

    def set_hostname(self, name: str, hostname: Optional[str]) -> None:
        self._call({"action": "hostname", "name": name, "hostname": hostname})

    def rename_group(self, group: str, new: str) -> None:
        self._call({"action": "rename-group", "group": group, "new": new})

    def remove_group(self, group: str) -> None:
        self._call({"action": "remove-group", "group": group})

    def remove(self, name: str) -> None:
        self._call({"action": "remove", "name": name})
