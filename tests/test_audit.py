"""The audit trail is append-only, and batch events must name a person (C10, NFR-20)."""

from __future__ import annotations

import sqlite3

import pytest

from sealcheck.adapters.audit import AuditTrail
from tests.conftest import ASSISTANT, FIXED_NOW, RULES


def test_recorded_event_reads_back_with_actor_and_time(
    conn: sqlite3.Connection, audit: AuditTrail
) -> None:
    with conn:
        audit.record("item:1", "candidate", "validated", RULES)

    [event] = audit.events_for("item:1")
    assert (event.from_state, event.to_state, event.actor, event.ts) == (
        "candidate",
        "validated",
        RULES,
        FIXED_NOW,
    )


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_event SET to_state = 'dispatched'", "DELETE FROM audit_event"],
)
def test_audit_events_cannot_be_edited_or_deleted(
    conn: sqlite3.Connection, audit: AuditTrail, statement: str
) -> None:
    with conn:
        audit.record("batch:B1", "open", "completion_declared", ASSISTANT)

    with pytest.raises(sqlite3.DatabaseError, match="append-only"), conn:
        conn.execute(statement)
    assert len(audit.events_for("batch:B1")) == 1


def test_database_rejects_a_batch_event_without_a_person(
    conn: sqlite3.Connection, audit: AuditTrail
) -> None:
    with pytest.raises(sqlite3.IntegrityError), conn:
        audit.record("batch:B1", "open", "completion_declared", RULES)
