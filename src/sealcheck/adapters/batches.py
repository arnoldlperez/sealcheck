"""Batch records: registration (Batch Intake, C1) and state changes (Figure 4).

Every batch-state change is checked against Figure 4, must be made by a named person
(NFR-20), and is written in the same transaction as its audit event. List versions are kept
side by side, so a reconciliation can always name the version it used (NFR-07).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.db import Clock, utc_now
from sealcheck.core.intake import RecipientList
from sealcheck.core.transitions import require_batch_transition
from sealcheck.errors import IllegalTransitionError, IntakeError, SealCheckError
from sealcheck.models import Actor, Batch, BatchState, ExpectedEntry


class BatchNotFoundError(SealCheckError):
    """No batch has the given id."""


def batch_ref(batch_id: str) -> str:
    """The audit object reference for a batch's state."""
    return f"batch:{batch_id}"


def list_ref(batch_id: str) -> str:
    """The audit object reference for a batch's recipient list versions."""
    return f"batch:{batch_id}/list"


class BatchStore:
    """Reads, registers, and changes batch records."""

    def __init__(self, conn: sqlite3.Connection, audit: AuditTrail, clock: Clock = utc_now) -> None:
        self._conn = conn
        self._audit = audit
        self._clock = clock

    def register_list(self, recipients: RecipientList, actor: Actor) -> Batch:
        """Register a list (FR-01): open a new batch, or supersede the list of an open one.

        A new version is accepted only while the batch is open and only if it is newer than
        the current one (I1). Raises IntakeError otherwise.
        """
        _require_person(actor)
        header = recipients.header
        with self._conn:
            existing = self._find(header.batch_id)
            if existing is None:
                self._insert_batch(header.batch_id, actor, has_list=True, reason=None)
            else:
                _check_supersede(existing, header.list_version)
            self._conn.execute(
                "UPDATE batch SET list_version = ?, release_ts = ?, expected_count = ?,"
                " has_list = 1, has_sequence = ?, is_synthetic = ?, unverified_reason = NULL"
                " WHERE batch_id = ?",
                (
                    header.list_version,
                    header.release_ts.isoformat(),
                    len(recipients.entries),
                    recipients.has_sequence,
                    header.is_synthetic,
                    header.batch_id,
                ),
            )
            self._conn.executemany(
                "INSERT INTO expected_entry (batch_id, list_version, seq, applicant_ref, name,"
                " street, city, state, zip5) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (header.batch_id, header.list_version, *_entry_values(e))
                    for e in recipients.entries
                ],
            )
            previous = None if existing is None else existing.list_version
            self._audit.record(
                list_ref(header.batch_id),
                None if previous is None else f"v{previous}",
                f"v{header.list_version}",
                actor,
            )
        return self.get(header.batch_id)

    def open_without_list(self, batch_id: str, reason: str, actor: Actor) -> Batch:
        """Open a batch with no list (FR-02). It can never be verified until a list arrives."""
        _require_person(actor)
        if not reason.strip():
            raise IntakeError(["a batch opened without a list needs a stated reason"])
        with self._conn:
            if self._find(batch_id) is not None:
                raise IntakeError([f"batch {batch_id!r} already exists"])
            self._insert_batch(batch_id, actor, has_list=False, reason=reason.strip())
        return self.get(batch_id)

    def get(self, batch_id: str) -> Batch:
        """The batch's registration fields. Raises BatchNotFoundError if there is none."""
        batch = self._find(batch_id)
        if batch is None:
            raise BatchNotFoundError(f"no batch {batch_id!r}")
        return batch

    def expected_entries(self, batch_id: str) -> list[ExpectedEntry]:
        """The entries of the batch's current list version, in sequence order when it has one."""
        batch = self.get(batch_id)
        rows = self._conn.execute(
            "SELECT * FROM expected_entry WHERE batch_id = ? AND list_version = ?"
            " ORDER BY seq, applicant_ref",
            (batch_id, batch.list_version),
        ).fetchall()
        return [
            ExpectedEntry(
                seq=row["seq"],
                applicant_ref=row["applicant_ref"],
                name=row["name"],
                street=row["street"],
                city=row["city"],
                state=row["state"],
                zip5=row["zip5"],
            )
            for row in rows
        ]

    def state(self, batch_id: str) -> BatchState:
        """The batch's current state. Raises BatchNotFoundError if there is none."""
        return self.get(batch_id).state

    def set_state(self, batch_id: str, target: BatchState, actor: Actor) -> None:
        """Move a batch to `target`. Raises IllegalTransitionError if Figure 4 forbids it."""
        with self._conn:
            current = self.state(batch_id)
            require_batch_transition(current, target, actor)
            self._conn.execute(
                "UPDATE batch SET state = ? WHERE batch_id = ?", (target.value, batch_id)
            )
            self._audit.record(batch_ref(batch_id), current, target, actor)

    def _insert_batch(
        self, batch_id: str, actor: Actor, *, has_list: bool, reason: str | None
    ) -> None:
        self._conn.execute(
            "INSERT INTO batch (batch_id, has_list, has_sequence, is_synthetic, state,"
            " unverified_reason, created_at) VALUES (?, ?, 0, 1, ?, ?, ?)",
            (batch_id, has_list, BatchState.OPEN.value, reason, self._clock().isoformat()),
        )
        self._audit.record(batch_ref(batch_id), None, BatchState.OPEN, actor)

    def _find(self, batch_id: str) -> Batch | None:
        row = self._conn.execute("SELECT * FROM batch WHERE batch_id = ?", (batch_id,)).fetchone()
        if row is None:
            return None
        return Batch(
            batch_id=row["batch_id"],
            list_version=row["list_version"],
            release_ts=datetime.fromisoformat(row["release_ts"]) if row["release_ts"] else None,
            expected_count=row["expected_count"],
            has_list=bool(row["has_list"]),
            has_sequence=bool(row["has_sequence"]),
            is_synthetic=bool(row["is_synthetic"]),
            state=BatchState(row["state"]),
            verified=bool(row["verified"]),
            unverified_reason=row["unverified_reason"],
        )


def _entry_values(e: ExpectedEntry) -> tuple[int | None, str, str, str, str, str, str]:
    return (e.seq, e.applicant_ref, e.name, e.street, e.city, e.state, e.zip5)


def _require_person(actor: Actor) -> None:
    if not actor.is_human:
        raise IllegalTransitionError("a batch is registered by a named person (NFR-20)")


def _check_supersede(existing: Batch, new_version: int) -> None:
    if existing.state is not BatchState.OPEN:
        state = existing.state
        raise IntakeError(
            [f"batch {existing.batch_id!r} is {state}; its list can change only while open"]
        )
    if existing.list_version is not None and new_version <= existing.list_version:
        raise IntakeError(
            [f"list_version {new_version} is not newer than the current {existing.list_version}"]
        )
