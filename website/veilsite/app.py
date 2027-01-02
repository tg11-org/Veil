"""The veil.tg11.org website: public information, join requests and an admin page."""

from __future__ import annotations

import hashlib
import ipaddress
import mimetypes
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import db as dbmod
from . import health as healthmod
from .gateway import (Gateway, GatewayError, peer_name, valid_group, valid_hostname,
                      valid_public_key)
from .oidc import Client as OidcClient
from .oidc import SignInError
from .settings import Settings

HERE = Path(__file__).parent
# Some systems call these text/plain, and browsers then refuse to run them.
mimetypes.add_type("text/javascript", ".js")
DEVICES = ["iPhone or iPad", "Android", "macOS", "Windows", "Linux", "Other"]
PHONES = ["iPhone or iPad", "Android"]
COMPUTERS = ["macOS", "Windows", "Linux"]
BAD_GROUP = ("A group name is 1 to 32 lowercase letters, digits or hyphens, and cannot start "
             "with a hyphen.")
BAD_KEY = "That is not a WireGuard public key. It is 44 characters and ends in =."
BAD_HOSTNAME = ("A device name is 1 to 32 lowercase letters, digits or hyphens, and cannot start or "
                "end with a hyphen.")
# Far more than the largest form needs.
MAX_BODY = 64 * 1024
SESSION_SECONDS = 12 * 3600
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; manifest-src 'self'; "
        "form-action 'self' https://accounts.tg11.org; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # Status links carry a secret, so never send them on as a referrer.
    "Referrer-Policy": "no-referrer",
}


class BodyLimit:
    """Stops reading a request that is larger than any form of this site.
    Counts what arrives, because a request does not have to state its size."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        size = 0

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY:
                raise HTTPException(status_code=413)
            return message

        await self.app(scope, limited if scope["type"] == "http" else receive, send)


def network(ip: str) -> str:
    """What counts as one sender. A home gets a whole IPv6 /64 and can pick
    any address in it, so a limit for a single IPv6 address limits nobody."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 4:
        return str(address)
    return str(ipaddress.ip_network((address, 64), strict=False))


def human_size(value: Any) -> str:
    size = float(value or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"


def human_ago(seconds: Any) -> str:
    if seconds is None:
        return "never"
    seconds = int(seconds)
    for unit, length in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= length:
            count = seconds // length
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def web_app(name: str, start: str, version: str) -> JSONResponse:
    """What a phone needs to open the site from its home screen like an app."""
    return JSONResponse({
        "id": start,
        "name": name,
        "short_name": name,
        "start_url": start,
        # The whole site, so that signing in can come back to the app.
        "scope": "/",
        "display": "standalone",
        "background_color": "#f7f7f5",
        "theme_color": "#4b47c9",
        "icons": [{"src": f"/static/icon-{size}.png?v={version}", "sizes": f"{size}x{size}",
                   "type": "image/png"} for size in (192, 512)],
    }, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


def static_version() -> str:
    """Changes with the static files, so that caches never mix old and new."""
    digest = hashlib.sha256()
    for path in sorted((HERE / "static").rglob("*")):
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def create_app(settings: Settings, *, gateway: Optional[Gateway] = None,
               oidc: Optional[OidcClient] = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="veil_session",
        max_age=SESSION_SECONDS,
        same_site="lax",
        https_only=settings.base_url.startswith("https://"),
    )
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["size"] = human_size
    templates.env.filters["ago"] = human_ago
    templates.env.filters["device"] = lambda name: {"macOS": "Mac"}.get(name, name)
    templates.env.globals["version"] = static_version()
    templates.env.globals["phones"] = PHONES
    templates.env.globals["computers"] = COMPUTERS
    database = dbmod.Database(settings.database)
    gateway = gateway or Gateway(settings.gateway_socket)
    oidc = oidc or OidcClient(settings)
    # Without this, requests at the same moment would all pass the limits.
    # Enough because the site runs as one process.
    join_lock = threading.Lock()
    form_signer = URLSafeTimedSerializer(settings.secret_key, salt="join-form")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith(("/admin", "/status")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def page(request: Request, name: str, status_code: int = 200, **context: Any) -> Response:
        context.setdefault("admin", request.session.get("admin"))
        context["flash"] = request.session.pop("flash", None)
        context["settings"] = settings
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def client_ip(request: Request) -> str:
        # The server only accepts web traffic from Cloudflare, which sets this.
        return request.headers.get("cf-connecting-ip") or (
            request.client.host if request.client else "unknown"
        )

    # ---------------------------------------------------------------- public

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "index.html", devices=DEVICES, form={},
                    stamp=form_signer.dumps("join"), errors=[])

    @app.get("/help", response_class=HTMLResponse)
    def help_page(request: Request):
        return page(request, "help.html", devices=DEVICES)

    @app.post("/request", response_class=HTMLResponse)
    def submit(
        request: Request,
        name: str = Form(""),
        email: str = Form(""),
        device: str = Form(""),
        reason: str = Form(""),
        stamp: str = Form(""),
        website: str = Form(""),
    ):
        form = {"name": name.strip(), "email": email.strip(), "device": device,
                "reason": reason.strip()}
        errors = []
        try:
            _, signed_at = form_signer.loads(stamp, max_age=24 * 3600, return_timestamp=True)
            age = (datetime.now(timezone.utc) - signed_at).total_seconds()
        except (BadSignature, SignatureExpired):
            age = -1.0
        if website or 0 <= age < settings.min_form_seconds:
            # A bot filled in the hidden field or sent the form at once.
            # Answer as if it worked, and store nothing.
            return page(request, "message.html", title="Request received",
                        body="Thank you. Your request was received.")
        if age < 0:
            errors.append("The form expired. Please send it again.")
        if not 1 <= len(form["name"]) <= 80:
            errors.append("Enter your name, at most 80 characters.")
        if len(form["email"]) > 200 or not EMAIL.match(form["email"]):
            errors.append("Enter an email address we can reach you at.")
        if form["device"] not in DEVICES:
            errors.append("Choose your device.")
        if not 1 <= len(form["reason"]) <= 1000:
            errors.append("Tell us in a few words why you want to join (at most 1000 characters).")
        sender = network(client_ip(request))
        with join_lock:
            if not errors:
                errors = over_limit(sender, form["email"])
            if not errors:
                _, token = database.create(
                    name=form["name"], email=form["email"], device=form["device"],
                    reason=form["reason"], public_key=None, ip=sender,
                )
        if errors:
            return page(request, "index.html", status_code=400, devices=DEVICES, form=form,
                        stamp=form_signer.dumps("join"), errors=errors)
        request.session["flash"] = "Your request was sent. Now save the link to this page."
        return RedirectResponse(f"/status/{token}", status_code=303)

    def over_limit(sender: str, email: str) -> list[str]:
        if database.recent_from_ip(sender) >= settings.requests_per_ip_per_hour:
            return ["Too many requests from your network. Please try again in an hour."]
        if database.open_count() >= settings.max_open_requests:
            return ["We cannot take new requests right now. Please try again later."]
        if database.pending_with_email(email):
            return ["A request with this email address is already waiting. "
                    "Use the link you saved to check on it. If you lost it, ask the person who "
                    "told you about Veil. They can send you a new link once they approve you."]
        return []

    def find(token: str) -> Optional[dbmod.Request]:
        return database.by_token(token) if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token) else None

    @app.get("/status/{token}", response_class=HTMLResponse)
    def status(request: Request, token: str):
        join = find(token)
        if join is None:
            return page(request, "message.html", status_code=404, title="This link does not work",
                        body="Check that you copied the whole link. If you were sent a newer one, "
                             "use that, because it replaces the old one. Otherwise, ask the person "
                             "who gave you access to Veil for a new link.")
        return page(request, "status.html", join=join, token=token, devices=DEVICES, errors=[])

    @app.post("/status/{token}/key", response_class=HTMLResponse)
    def add_key(request: Request, token: str, public_key: str = Form("")):
        """Finish an approved request with the public key of its device. This
        works once, so that a link that leaks later gives nobody access."""
        join = find(token)
        back = RedirectResponse(f"/status/{token}", status_code=303)
        if join is None or join.state != "approved" or join.peer_name:
            return back
        key, error = public_key.strip(), None
        if not valid_public_key(key):
            error = BAD_KEY
        elif database.key_in_use(key):
            error = "That public key is already used. Create a new tunnel in the app."
        elif database.claim(join.id, key):
            try:
                connect(join, key)
            except GatewayError:
                database.unclaim(join.id, key)
                error = ("The gateway could not add this device. Try again in a few minutes. If it "
                         "keeps happening, tell the person who gave you access.")
        if error:
            return page(request, "status.html", status_code=400, join=database.get(join.id),
                        token=token, devices=DEVICES, errors=[error])
        return back

    def connect(join: dbmod.Request, key: str) -> None:
        """Add the device of an approved request to the gateway."""
        peer = gateway.add(peer_name(join.id, join.name), key, join.setup_group)
        if not database.finish_setup(join.id, key, peer_name=peer.name, address=peer.address,
                                     gateway_public_key=peer.gateway_public_key):
            gateway.remove(peer.name)
            raise GatewayError("the access was changed at the same time")
        if join.setup_hostname:
            try:
                gateway.set_hostname(peer.name, join.setup_hostname)
            except GatewayError:
                pass  # The device works without its name, and the admin can set it again.

    def disconnect(join: dbmod.Request, *, keep_settings: bool = False) -> dict[str, Any]:
        """Take the device of a request off the gateway, if it is there.
        Returns what the gateway knew about it."""
        name = join.peer_name or peer_name(join.id, join.name)
        status = gateway.status()
        for peer in status.get("peers", []):
            if peer["name"] == name:
                gateway.remove(name)
                return peer
        if status.get("state") != "running":
            # It then lists no clients at all, so a missing one means nothing.
            if keep_settings:
                raise GatewayError("the gateway is not running properly, so the device's group "
                                   "and name cannot be read")
            if join.public_key:
                gateway.remove(name)
        return {}

    # ----------------------------------------------------------------- admin

    def admin_or_none(request: Request) -> Optional[dict[str, str]]:
        admin = request.session.get("admin")
        if (admin and admin.get("sub") in settings.admin_subs
                and database.session_active(request.session.get("sid", ""))):
            return admin
        return None

    def check_csrf(request: Request, token: str) -> bool:
        expected = request.session.get("csrf", "")
        return bool(expected) and secrets.compare_digest(expected, token)

    @app.get("/admin/login")
    def login(request: Request):
        try:
            url, pending = oidc.start()
        except SignInError as error:
            return page(request, "message.html", status_code=502, title="Sign-in failed",
                        body=str(error))
        request.session["oidc"] = pending
        return RedirectResponse(url, status_code=303)

    @app.get("/admin/callback")
    def callback(request: Request, code: str = "", state: str = "", error: str = ""):
        pending = request.session.pop("oidc", None)
        if error or not code:
            return page(request, "message.html", status_code=400, title="Sign-in cancelled",
                        body="TG11 Accounts did not sign you in.")
        try:
            user = oidc.finish(pending, code=code, state=state)
        except SignInError as failure:
            return page(request, "message.html", status_code=400, title="Sign-in failed",
                        body=str(failure))
        if user.get("sub") not in settings.admin_subs:
            request.session.clear()
            return page(request, "message.html", status_code=403, title="No access",
                        body="This TG11 account cannot manage Veil.")
        database.end_session(request.session.get("sid", ""))
        request.session.clear()
        request.session["sid"] = database.start_session(SESSION_SECONDS)
        request.session["admin"] = {
            "sub": user["sub"],
            "name": user.get("preferred_username") or user.get("name") or "admin",
        }
        request.session["csrf"] = secrets.token_urlsafe(24)
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/logout")
    def logout(request: Request, csrf: str = Form("")):
        if check_csrf(request, csrf):
            # Clearing the cookie alone would leave copies of it working.
            database.end_session(request.session.get("sid", ""))
            request.session.clear()
        return RedirectResponse("/", status_code=303)

    @app.get("/admin", response_class=HTMLResponse)
    def admin_home(request: Request):
        admin = admin_or_none(request)
        if admin is None:
            return RedirectResponse("/admin/login", status_code=303)
        try:
            gateway_status, gateway_error = gateway.status(), None
        except GatewayError as failure:
            gateway_status, gateway_error = None, str(failure)
        joins = database.all()
        by_peer = {join.peer_name: join for join in joins if join.peer_name}
        groups = members(gateway_status or {})
        left_behind = without_access(joins, gateway_status)
        return page(request, "admin.html", admin=admin, csrf=request.session.get("csrf"),
                    gateway=gateway_status, gateway_error=gateway_error, joins=joins,
                    by_peer=by_peer, groups=groups, devices=DEVICES,
                    left_behind=left_behind,
                    health=check_health(gateway_status, left_behind),
                    hostnames={p["name"]: p.get("hostname") or ""
                               for p in (gateway_status or {}).get("peers", [])})

    def without_access(joins: list[dbmod.Request],
                       status: Optional[dict[str, Any]]) -> set[int]:
        """Denied and removed requests whose device is still on the gateway.
        Should never happen, but nobody would notice it otherwise."""
        on_gateway = {peer["name"] for peer in (status or {}).get("peers", [])}
        return {join.id for join in joins if join.state in {"denied", "revoked"}
                and (join.peer_name or peer_name(join.id, join.name)) in on_gateway}

    def check_health(status: Optional[dict[str, Any]], left_behind: set[int]) -> healthmod.Health:
        try:
            server = gateway.health()
        except GatewayError:
            server = {}  # Everything about the server is then unknown.
        return healthmod.assess(status, server, left_behind=len(left_behind))

    @app.get("/admin/health", response_class=HTMLResponse)
    def health_page(request: Request):
        admin = admin_or_none(request)
        if admin is None:
            return RedirectResponse("/admin/login", status_code=303)
        try:
            status = gateway.status()
        except GatewayError:
            status = None
        joins = database.all()
        return page(request, "health.html", admin=admin,
                    health=check_health(status, without_access(joins, status)),
                    devices=healthmod.devices(status),
                    names={join.peer_name: join.name for join in joins if join.peer_name})

    def members(status: dict[str, Any]) -> dict[str, list[str]]:
        """The clients of each group. Only the gateway stores groups, so a
        group exists as long as it has a client."""
        groups: dict[str, list[str]] = {}
        for peer in status.get("peers", []):
            if peer.get("group"):
                groups.setdefault(peer["group"], []).append(peer["name"])
        return dict(sorted(groups.items()))

    @app.post("/admin/groups/{action}")
    def change_group(request: Request, action: str, csrf: str = Form(""),
                     group: str = Form(""), new: str = Form(""), confirm: str = Form(""),
                     peer: list[str] = Form([])):
        admin = admin_or_none(request)
        if admin is None or not check_csrf(request, csrf):
            return Response("Forbidden", status_code=403)
        if action not in {"create", "add", "remove", "rename", "delete"}:
            return Response("Not found", status_code=404)
        group, new = group.strip().lower(), new.strip().lower()
        try:
            message = apply_group_change(action, group, new, peer, confirm == "yes")
        except GatewayError as failure:
            message = f"The gateway did not finish the change: {failure}"
        request.session["flash"] = message
        return RedirectResponse("/admin", status_code=303)

    def apply_group_change(action: str, group: str, new: str, peers: list[str],
                           confirmed: bool) -> str:
        """Returns what to tell the admin."""
        if not valid_group(group) or (action == "rename" and not valid_group(new)):
            return BAD_GROUP
        if action == "rename":
            gateway.rename_group(group, new)
            database.change_setup_group(group, new)
            return f"Renamed the group {group} to {new}."
        if action == "delete":
            if not confirmed:
                return "Tick the box to confirm deleting the group."
            gateway.remove_group(group)
            database.change_setup_group(group, None)
            return (f"Deleted the group {group}. Its devices are still on the gateway, but can "
                    "no longer reach each other.")
        if not peers:
            return "Choose at least one device."
        # The page can be old, so compare with the groups of this moment.
        groups = members(gateway.status())
        if action == "create" and group in groups:
            return f"There is already a group {group}. Add the devices to it instead."
        if action == "add" and group not in groups:
            return f"There is no group {group} any more."
        if action == "remove" and not set(peers) <= set(groups.get(group, [])):
            return f"That device is not in the group {group} any more."
        for name in peers:
            gateway.set_group(name, None if action == "remove" else group)
        names = ", ".join(peers)
        if action == "remove":
            return f"Took {names} out of the group {group}."
        return f"{'Created' if action == 'create' else 'Changed'} the group {group}: added {names}."

    @app.post("/admin/hostname")
    def set_hostname(request: Request, csrf: str = Form(""), peer: str = Form(""),
                     hostname: str = Form("")):
        """Name a device for the others in its group. An empty name removes it."""
        admin = admin_or_none(request)
        if admin is None or not check_csrf(request, csrf):
            return Response("Forbidden", status_code=403)
        zone = settings.device_zone
        # People may type the whole name.
        hostname = hostname.strip().lower().removesuffix(f".{zone}")
        if hostname and not valid_hostname(hostname):
            request.session["flash"] = BAD_HOSTNAME
        else:
            try:
                gateway.set_hostname(peer, hostname or None)
            except GatewayError as failure:
                request.session["flash"] = f"The gateway did not finish the change: {failure}"
            else:
                request.session["flash"] = (
                    f"Named {peer} {hostname}.{zone}. It works in a few seconds." if hostname
                    else f"Removed the name of {peer}.")
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/devices")
    def add_device(request: Request, csrf: str = Form(""), name: str = Form(""),
                   device: str = Form(""), public_key: str = Form(""),
                   group: str = Form("")):
        """Add a device without a join request. Without a public key, the
        settings link makes one."""
        admin = admin_or_none(request)
        if admin is None or not check_csrf(request, csrf):
            return Response("Forbidden", status_code=403)
        name, key, group = name.strip(), public_key.strip(), group.strip().lower()
        if not 1 <= len(name) <= 80:
            request.session["flash"] = "Give the device a name, at most 80 characters."
        elif device not in DEVICES:
            request.session["flash"] = "Choose the kind of device."
        elif key and not valid_public_key(key):
            request.session["flash"] = BAD_KEY
        elif key and database.key_in_use(key):
            request.session["flash"] = "That public key is already used by another device."
        elif group and not valid_group(group):
            request.session["flash"] = BAD_GROUP
        elif not key:
            join, token = database.create(
                name=name, email="", device=device, reason=f"Added by {admin['name']}.",
                public_key=None, ip="admin",
            )
            database.accept(join.id, by=admin["name"], group=group or None)
            request.session["flash"] = (
                f"Added {name}. Send them this link to set up the device. It works for one "
                f"device: {settings.base_url}/status/{token}")
        else:
            join, token = database.create(
                name=name, email="", device=device, reason=f"Added by {admin['name']}.",
                public_key=key, ip="admin",
            )
            peer = peer_name(join.id, name)
            try:
                added = gateway.add(peer, key, group or None)
            except GatewayError as failure:
                database.delete(join.id)
                request.session["flash"] = f"The gateway did not add {peer}: {failure}"
            else:
                database.approve(join.id, by=admin["name"], peer_name=added.name,
                                 address=added.address,
                                 gateway_public_key=added.gateway_public_key)
                request.session["flash"] = (
                    f"Added {name} at {added.address}. Send them this link for the settings: "
                    f"{settings.base_url}/status/{token}")
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/requests/{request_id}/{action}")
    def decide(request: Request, request_id: int, action: str, csrf: str = Form(""),
               confirm: str = Form(""), group: str = Form("")):
        admin = admin_or_none(request)
        if admin is None or not check_csrf(request, csrf):
            return Response("Forbidden", status_code=403)
        join = database.get(request_id)
        if join is None or action not in {"approve", "deny", "revoke", "link", "reset"}:
            return Response("Not found", status_code=404)
        who = admin["name"]
        group = group.strip().lower()
        if action == "approve" and group and not valid_group(group):
            request.session["flash"] = BAD_GROUP
            return RedirectResponse("/admin", status_code=303)

        if action == "approve" and join.state == "pending":
            if not join.public_key:
                database.accept(join.id, by=who, group=group or None)
                request.session["flash"] = (
                    f"Approved {join.name}. They can now set up their device on their status "
                    "page. The site does not email them, so let them know.")
            else:
                name = peer_name(join.id, join.name)
                try:
                    peer = gateway.add(name, join.public_key, group or None)
                except GatewayError as failure:
                    request.session["flash"] = f"The gateway did not add {name}: {failure}"
                else:
                    database.approve(join.id, by=who, peer_name=peer.name, address=peer.address,
                                     gateway_public_key=peer.gateway_public_key)
                    request.session["flash"] = (
                        f"Approved {join.name}. They have {peer.address} and can see their "
                        "settings on their status page.")
        elif action == "deny" and join.state == "pending":
            database.deny(join.id, by=who)
            request.session["flash"] = f"Denied the request from {join.name}."
        elif action == "link" and join.state == "approved":
            token = database.new_token(join.id)
            request.session["flash"] = (
                f"New settings link for {join.name} (the old one no longer works): "
                f"{settings.base_url}/status/{token}")
        elif action == "reset" and join.state == "approved":
            if confirm != "yes":
                request.session["flash"] = "Tick the box to confirm setting up again."
            else:
                try:
                    old = disconnect(join, keep_settings=True)
                except GatewayError as failure:
                    request.session["flash"] = (
                        f"The gateway did not remove the old device: {failure}")
                else:
                    database.reset_setup(join.id, group=old.get("group") or join.setup_group,
                                         hostname=old.get("hostname") or join.setup_hostname)
                    token = database.new_token(join.id)
                    request.session["flash"] = (
                        f"{join.name} can set up a device again with this new link (the old one "
                        f"no longer works): {settings.base_url}/status/{token}")
        elif action == "revoke" and join.state in {"approved", "denied", "revoked"}:
            if confirm != "yes":
                request.session["flash"] = "Tick the box to confirm removing access."
            else:
                try:
                    disconnect(join)
                except GatewayError as failure:
                    request.session["flash"] = (
                        f"The gateway did not remove {join.name}: {failure}")
                else:
                    database.revoke(join.id, by=who)
                    request.session["flash"] = f"Removed {join.name}'s access."
        return RedirectResponse("/admin", status_code=303)

    @app.get("/veil.webmanifest")
    def public_web_app():
        return web_app("Veil", "/", templates.env.globals["version"])

    @app.get("/veil-admin.webmanifest")
    def admin_web_app():
        return web_app("Veil Admin", "/admin", templates.env.globals["version"])

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app


def main_app() -> FastAPI:
    return create_app(Settings.from_env())
