"""Sign in with TG11 (OpenID Connect, authorization code flow with PKCE)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from .settings import Settings


class SignInError(Exception):
    pass


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(id_token: str) -> dict[str, Any]:
    # The ID token came straight from the token endpoint over TLS, which
    # OpenID Connect Core 3.1.3.7 accepts in place of checking the signature.
    # Its claims are still checked below.
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        raise SignInError("the ID token cannot be read") from error


class Client:
    def __init__(self, settings: Settings, http: Optional[httpx.Client] = None):
        self.settings = settings
        self.http = http or httpx.Client(timeout=10)
        self._metadata: Optional[dict[str, Any]] = None

    @property
    def redirect_uri(self) -> str:
        return f"{self.settings.base_url}/admin/callback"

    def metadata(self) -> dict[str, Any]:
        if self._metadata is None:
            url = f"{self.settings.oidc_issuer}/.well-known/openid-configuration"
            try:
                response = self.http.get(url)
                response.raise_for_status()
                metadata = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise SignInError(f"TG11 Accounts cannot be reached: {error}") from error
            if metadata.get("issuer") != self.settings.oidc_issuer:
                raise SignInError("TG11 Accounts reports a different issuer")
            self._metadata = metadata
        return self._metadata

    def start(self) -> tuple[str, dict[str, str]]:
        """The URL to send the browser to, and what to keep in the session."""
        pending = {
            "state": secrets.token_urlsafe(24),
            "nonce": secrets.token_urlsafe(24),
            "verifier": secrets.token_urlsafe(48),
        }
        challenge = _b64url(hashlib.sha256(pending["verifier"].encode()).digest())
        query = urlencode({
            "response_type": "code",
            "client_id": self.settings.oidc_client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "openid profile email",
            "state": pending["state"],
            "nonce": pending["nonce"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return f"{self.metadata()['authorization_endpoint']}?{query}", pending

    def finish(self, pending: dict[str, str], *, code: str, state: str) -> dict[str, Any]:
        """Redeem the code. Returns the user's claims."""
        if not pending or not secrets.compare_digest(pending.get("state", ""), state):
            raise SignInError("the sign-in expired or was started elsewhere; try again")
        metadata = self.metadata()
        try:
            response = self.http.post(
                metadata["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                    "code_verifier": pending["verifier"],
                },
                auth=(self.settings.oidc_client_id, self.settings.oidc_client_secret),
            )
            response.raise_for_status()
            tokens = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise SignInError(f"TG11 Accounts refused the sign-in: {error}") from error

        claims = _claims(tokens.get("id_token", ""))
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if claims.get("iss") != self.settings.oidc_issuer:
            raise SignInError("the ID token is from a different issuer")
        if self.settings.oidc_client_id not in audiences:
            raise SignInError("the ID token is for a different application")
        if not secrets.compare_digest(str(claims.get("nonce", "")), pending["nonce"]):
            raise SignInError("the ID token does not belong to this sign-in")

        try:
            response = self.http.get(
                metadata["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            response.raise_for_status()
            user = response.json()
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise SignInError(f"TG11 Accounts did not send the account: {error}") from error
        if user.get("sub") != claims.get("sub"):
            raise SignInError("the account does not match the ID token")
        return user
