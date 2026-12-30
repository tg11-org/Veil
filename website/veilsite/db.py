"""Join requests, kept in SQLite."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    device TEXT NOT NULL,
    reason TEXT NOT NULL,
    public_key TEXT,
    token_hash TEXT NOT NULL UNIQUE,
    ip TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'approved', 'denied', 'revoked')),
    decided_at TEXT,
    decided_by TEXT,
    peer_name TEXT UNIQUE,
    address TEXT,
    gateway_public_key TEXT,
    setup_group TEXT,
    setup_hostname TEXT
);
CREATE INDEX IF NOT EXISTS requests_ip_created ON requests (ip, created_at);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Request:
    """An approved request without a peer_name waits for its device: the person
    has to open the settings link, where the browser makes the key. Until then
    setup_group and setup_hostname hold what the device will get."""

    id: int
    created_at: str
    name: str
    email: str
    device: str
    reason: str
    public_key: Optional[str]
    ip: str
    state: str
    decided_at: Optional[str]
    decided_by: Optional[str]
    peer_name: Optional[str]
    address: Optional[str]
    gateway_public_key: Optional[str]
    setup_group: Optional[str]
    setup_hostname: Optional[str]


_COLUMNS = ", ".join(Request.__dataclass_fields__)


class Database:
    def __init__(self, path: str):
        self.path = path
        with self._connect() as db:
            db.executescript(SCHEMA)
            # Databases from before devices were set up on the settings link.
            present = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
            for column in ("setup_group", "setup_hostname"):
                if column not in present:
                    db.execute(f"ALTER TABLE requests ADD COLUMN {column} TEXT")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            yield db
        finally:
            db.close()

    def _one(self, sql: str, args: tuple) -> Optional[Request]:
        with self._connect() as db:
            row = db.execute(f"SELECT {_COLUMNS} FROM requests WHERE {sql}", args).fetchone()
        return Request(**dict(row)) if row else None

    def create(self, *, name: str, email: str, device: str, reason: str,
               public_key: Optional[str], ip: str) -> tuple[Request, str]:
        """Store a request. Returns it and the secret token of its status page."""
        token = secrets.token_urlsafe(24)
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO requests (created_at, name, email, device, reason, public_key,"
                " token_hash, ip) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (now(), name, email, device, reason, public_key, token_hash(token), ip),
            )
            request_id = cursor.lastrowid
        request = self.get(request_id)
        assert request is not None
        return request, token

    def get(self, request_id: int) -> Optional[Request]:
        return self._one("id = ?", (request_id,))

    def by_token(self, token: str) -> Optional[Request]:
        return self._one("token_hash = ?", (token_hash(token),))

    def all(self, closed: int = 100) -> list[Request]:
        """Waiting requests, then devices with access, then the latest closed
        ones. Only closed ones are cut off, because a device that is missing
        here cannot be removed on the admin page."""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM requests"
                " WHERE state IN ('pending', 'approved') OR id IN (SELECT id FROM requests"
                " WHERE state IN ('denied', 'revoked') ORDER BY id DESC LIMIT ?)"
                " ORDER BY state != 'pending', state != 'approved', id DESC",
                (closed,),
            ).fetchall()
        return [Request(**dict(row)) for row in rows]

    def recent_from_ip(self, ip: str, hours: int = 1) -> int:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0)
        with self._connect() as db:
            (count,) = db.execute(
                "SELECT COUNT(*) FROM requests WHERE ip = ? AND created_at >= ?",
                (ip, since.isoformat()),
            ).fetchone()
        return count

    def open_count(self) -> int:
        with self._connect() as db:
            (count,) = db.execute(
                "SELECT COUNT(*) FROM requests WHERE state = 'pending'"
            ).fetchone()
        return count

    def pending_with_email(self, email: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM requests WHERE state = 'pending' AND lower(email) = lower(?)",
                (email,),
            ).fetchone()
        return row is not None

    def key_in_use(self, public_key: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM requests WHERE public_key = ? AND state IN ('pending', 'approved')",
                (public_key,),
            ).fetchone()
        return row is not None

    def accept(self, request_id: int, *, by: str, group: Optional[str]) -> None:
        """Approve a request whose device has no key yet."""
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET state = 'approved', decided_at = ?, decided_by = ?,"
                " setup_group = ? WHERE id = ? AND state = 'pending'",
                (now(), by, group, request_id),
            )

    def claim(self, request_id: int, public_key: str) -> bool:
        """Reserve the one setup of an approved request for this key. False if
        another key was first."""
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE requests SET public_key = ? WHERE id = ? AND state = 'approved'"
                " AND peer_name IS NULL AND public_key IS NULL",
                (public_key, request_id),
            )
            return cursor.rowcount == 1

    def unclaim(self, request_id: int, public_key: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET public_key = NULL"
                " WHERE id = ? AND public_key = ? AND peer_name IS NULL",
                (request_id, public_key),
            )

    def finish_setup(self, request_id: int, public_key: str, *, peer_name: str, address: str,
                     gateway_public_key: str) -> bool:
        """False if the access was removed or reset since the claim."""
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE requests SET peer_name = ?, address = ?, gateway_public_key = ?,"
                " setup_group = NULL, setup_hostname = NULL"
                " WHERE id = ? AND state = 'approved' AND public_key = ? AND peer_name IS NULL",
                (peer_name, address, gateway_public_key, request_id, public_key),
            )
            return cursor.rowcount == 1

    def reset_setup(self, request_id: int, *, group: Optional[str],
                    hostname: Optional[str]) -> None:
        """Let an approved request set up a device again."""
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET public_key = NULL, peer_name = NULL, address = NULL,"
                " gateway_public_key = NULL, setup_group = ?, setup_hostname = ?"
                " WHERE id = ? AND state = 'approved'",
                (group, hostname, request_id),
            )

    def change_setup_group(self, group: str, new: Optional[str]) -> None:
        """Follow a renamed or deleted group."""
        with self._connect() as db:
            db.execute("UPDATE requests SET setup_group = ? WHERE setup_group = ?", (new, group))

    def approve(self, request_id: int, *, by: str, peer_name: str, address: str,
                gateway_public_key: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET state = 'approved', decided_at = ?, decided_by = ?,"
                " peer_name = ?, address = ?, gateway_public_key = ?"
                " WHERE id = ? AND state = 'pending'",
                (now(), by, peer_name, address, gateway_public_key, request_id),
            )

    def deny(self, request_id: int, *, by: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET state = 'denied', decided_at = ?, decided_by = ?"
                " WHERE id = ? AND state = 'pending'",
                (now(), by, request_id),
            )

    def revoke(self, request_id: int, *, by: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET state = 'revoked', decided_at = ?, decided_by = ?"
                " WHERE id = ? AND state = 'approved'",
                (now(), by, request_id),
            )

    def delete(self, request_id: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM requests WHERE id = ?", (request_id,))

    def start_session(self, seconds: int) -> str:
        """Remember that an admin signed in. Returns the secret id."""
        session = secrets.token_urlsafe(24)
        expires = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now(),))
            db.execute("INSERT INTO sessions (id_hash, expires_at) VALUES (?, ?)",
                       (token_hash(session), expires.replace(microsecond=0).isoformat()))
        return session

    def session_active(self, session: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT 1 FROM sessions WHERE id_hash = ? AND expires_at > ?",
                             (token_hash(session), now())).fetchone()
        return row is not None

    def end_session(self, session: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE id_hash = ?", (token_hash(session),))

    def new_token(self, request_id: int) -> str:
        """Replace the status link. The old link stops working."""
        token = secrets.token_urlsafe(24)
        with self._connect() as db:
            db.execute("UPDATE requests SET token_hash = ? WHERE id = ?",
                       (token_hash(token), request_id))
        return token
