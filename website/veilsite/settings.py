"""Settings, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(value: str) -> frozenset[str]:
    return frozenset(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    # Signs the session cookie. Required: a missing key would make every
    # restart log the admin out, and a guessable one would let anyone in.
    secret_key: str
    database: str = "/var/lib/veilsite/veilsite.sqlite3"
    base_url: str = "https://veil.tg11.org"
    gateway_socket: str = "/run/veilsite-gateway.sock"

    # What clients put into their WireGuard app.
    public_endpoint: str = "relay0.tg11.org:51820"
    client_dns: str = "10.77.0.1"
    # Device names end with this. The same as device_names.zone in umbra.toml.
    device_zone: str = "veil"

    # Sign in with TG11. Only the accounts listed in admin_subs get in.
    oidc_issuer: str = "https://accounts.tg11.org"
    oidc_client_id: str = "veil"
    oidc_client_secret: str = ""
    admin_subs: frozenset[str] = field(default_factory=frozenset)

    # Join requests.
    requests_per_ip_per_hour: int = 3
    max_open_requests: int = 50
    min_form_seconds: int = 3

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        secret = env.get("VEILSITE_SECRET_KEY", "")
        if len(secret) < 32:
            raise RuntimeError("VEILSITE_SECRET_KEY must be at least 32 characters")
        defaults = cls(secret_key=secret)
        return cls(
            secret_key=secret,
            database=env.get("VEILSITE_DATABASE", defaults.database),
            base_url=env.get("VEILSITE_BASE_URL", defaults.base_url).rstrip("/"),
            gateway_socket=env.get("VEILSITE_GATEWAY_SOCKET", defaults.gateway_socket),
            public_endpoint=env.get("VEILSITE_PUBLIC_ENDPOINT", defaults.public_endpoint),
            client_dns=env.get("VEILSITE_CLIENT_DNS", defaults.client_dns),
            device_zone=env.get("VEILSITE_DEVICE_ZONE", defaults.device_zone).strip("."),
            oidc_issuer=env.get("VEILSITE_OIDC_ISSUER", defaults.oidc_issuer).rstrip("/"),
            oidc_client_id=env.get("VEILSITE_OIDC_CLIENT_ID", defaults.oidc_client_id),
            oidc_client_secret=env.get("VEILSITE_OIDC_CLIENT_SECRET", ""),
            admin_subs=_list(env.get("VEILSITE_ADMIN_SUBS", "")),
            requests_per_ip_per_hour=int(
                env.get("VEILSITE_REQUESTS_PER_IP_PER_HOUR", defaults.requests_per_ip_per_hour)
            ),
            max_open_requests=int(
                env.get("VEILSITE_MAX_OPEN_REQUESTS", defaults.max_open_requests)
            ),
        )
