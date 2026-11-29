"""Batch records: state changes (Figure 4) now; registration is added with Batch Intake (C1).

Every batch-state change is checked against Figure 4, must be made by a named person
(NFR-20), and is written in the same transaction as its audit event.
"""

from __future__ import annotations

import sqlite3

from sealcheck.adapters.audit import AuditTrail
from sealcheck.core.transitions import require_batch_transition
from sealcheck.errors import SealCheckError
from sealcheck.models import Actor, BatchState


class BatchNotFoundError(SealCheckError):
    """No batch has the given id."""


def batch_ref(batch_id: str) -> str:
    """The audit object reference for a batch."""
    return f"batch:{batch_id}"


class BatchStore:
    """Reads and changes batch records."""

    def __init__(self, conn: sqlite3.Connection, audit: AuditTrail) -> None:
        self._conn = conn
        self._audit = audit

    def state(self, batch_id: str) -> BatchState:
        """The batch's current state. Raises BatchNotFoundError if there is none."""
        row = self._conn.execute(
            "SELECT state FROM batch WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise BatchNotFoundError(f"no batch {batch_id!r}")
        return BatchState(row["state"])

    def set_state(self, batch_id: str, target: BatchState, actor: Actor) -> None:
        """Move a batch to `target`. Raises IllegalTransitionError if Figure 4 forbids it."""
        with self._conn:
            current = self.state(batch_id)
            require_batch_transition(current, target, actor)
            self._conn.execute(
                "UPDATE batch SET state = ? WHERE batch_id = ?", (target.value, batch_id)
            )
            self._audit.record(batch_ref(batch_id), current, target, actor)
