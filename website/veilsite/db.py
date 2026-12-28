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
    gateway_public_key TEXT
);
CREATE INDEX IF NOT EXISTS requests_ip_created ON requests (ip, created_at);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Request:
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


_COLUMNS = ", ".join(Request.__dataclass_fields__)


class Database:
    def __init__(self, path: str):
        self.path = path
        with self._connect() as db:
            db.executescript(SCHEMA)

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

    def set_key(self, request_id: int, public_key: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE requests SET public_key = ? WHERE id = ? AND state = 'pending'",
                (public_key, request_id),
            )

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

    def new_token(self, request_id: int) -> str:
        """Replace the status link. The old link stops working."""
        token = secrets.token_urlsafe(24)
        with self._connect() as db:
            db.execute("UPDATE requests SET token_hash = ? WHERE id = ?",
                       (token_hash(token), request_id))
        return token
