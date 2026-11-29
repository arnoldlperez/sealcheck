"""Audit Trail (C10): an append-only record of every transition and who made it.

`record` does not commit. The caller wraps it with the change it describes in one
`with conn:` block, so a status change and its audit event are written together or not at all.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from sealcheck.adapters.db import Clock, utc_now
from sealcheck.models import Actor, ActorKind, AuditEvent


class AuditTrail:
    """Writes and reads audit events. Offers no way to edit or delete one."""

    def __init__(self, conn: sqlite3.Connection, clock: Clock = utc_now) -> None:
        self._conn = conn
        self._clock = clock

    def record(self, object_ref: str, from_state: str | None, to_state: str, actor: Actor) -> int:
        """Append one event and return its id. Runs inside the caller's transaction."""
        cur = self._conn.execute(
            "INSERT INTO audit_event (object_ref, from_state, to_state, actor_kind, actor, ts)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                object_ref,
                from_state,
                to_state,
                actor.kind.value,
                actor.name,
                self._clock().isoformat(),
            ),
        )
        assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it after INSERT
        return cur.lastrowid

    def events_for(self, object_ref: str) -> list[AuditEvent]:
        """All events for one object, oldest first."""
        rows = self._conn.execute(
            "SELECT * FROM audit_event WHERE object_ref = ? ORDER BY event_id", (object_ref,)
        ).fetchall()
        return [
            AuditEvent(
                event_id=row["event_id"],
                object_ref=row["object_ref"],
                from_state=row["from_state"],
                to_state=row["to_state"],
                actor=Actor(ActorKind(row["actor_kind"]), row["actor"]),
                ts=datetime.fromisoformat(row["ts"]),
            )
            for row in rows
        ]
