"""Batch state changes follow Figure 4 and are made only by a named person (NFR-20)."""

from __future__ import annotations

import sqlite3

import pytest

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchNotFoundError, BatchStore, batch_ref
from sealcheck.errors import IllegalTransitionError
from sealcheck.models import BatchState
from tests.conftest import ASSISTANT, RULES, SUPERVISOR, insert_batch


def test_declaring_completion_moves_the_batch_and_is_audited(
    conn: sqlite3.Connection, batches: BatchStore, audit: AuditTrail
) -> None:
    insert_batch(conn)

    batches.set_state("B1", BatchState.COMPLETION_DECLARED, ASSISTANT)

    assert batches.state("B1") is BatchState.COMPLETION_DECLARED
    [event] = audit.events_for(batch_ref("B1"))
    assert (event.from_state, event.to_state, event.actor) == (
        "open",
        "completion_declared",
        ASSISTANT,
    )


def test_open_batch_cannot_be_dispatched_and_nothing_is_written(
    conn: sqlite3.Connection, batches: BatchStore, audit: AuditTrail
) -> None:
    insert_batch(conn)

    with pytest.raises(IllegalTransitionError):
        batches.set_state("B1", BatchState.DISPATCHED, SUPERVISOR)

    assert batches.state("B1") is BatchState.OPEN
    assert audit.events_for(batch_ref("B1")) == []


def test_held_batch_leaves_only_by_override_or_reconciliation(
    conn: sqlite3.Connection, batches: BatchStore
) -> None:
    insert_batch(conn, state=BatchState.HELD)

    with pytest.raises(IllegalTransitionError):
        batches.set_state("B1", BatchState.DISPATCHED, SUPERVISOR)
    batches.set_state("B1", BatchState.DISPATCHED_WITH_OVERRIDE, SUPERVISOR)

    assert batches.state("B1") is BatchState.DISPATCHED_WITH_OVERRIDE


def test_rules_cannot_change_batch_state(conn: sqlite3.Connection, batches: BatchStore) -> None:
    insert_batch(conn)

    with pytest.raises(IllegalTransitionError, match="named person"):
        batches.set_state("B1", BatchState.COMPLETION_DECLARED, RULES)


def test_unknown_batch_is_reported(batches: BatchStore) -> None:
    with pytest.raises(BatchNotFoundError):
        batches.state("nope")
