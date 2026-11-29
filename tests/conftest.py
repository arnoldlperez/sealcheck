"""Shared fixtures: an in-memory database per test, a fixed clock, and seed helpers."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchStore
from sealcheck.adapters.db import connect
from sealcheck.adapters.ledger import ItemLedger
from sealcheck.models import Actor, BatchState

FIXED_NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
ASSISTANT = Actor.user("assistant.demo")
SUPERVISOR = Actor.user("supervisor.demo")
ADMISSIONS = Actor.user("admissions.demo")
RULES = Actor.rules("rules-v1")


def fixed_clock() -> datetime:
    return FIXED_NOW


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    connection = connect(":memory:")
    yield connection
    connection.close()


@pytest.fixture
def audit(conn: sqlite3.Connection) -> AuditTrail:
    return AuditTrail(conn, clock=fixed_clock)


@pytest.fixture
def ledger(conn: sqlite3.Connection, audit: AuditTrail) -> ItemLedger:
    return ItemLedger(conn, audit, clock=fixed_clock)


@pytest.fixture
def batches(conn: sqlite3.Connection, audit: AuditTrail) -> BatchStore:
    return BatchStore(conn, audit, clock=fixed_clock)


def insert_batch(
    conn: sqlite3.Connection, batch_id: str = "B1", state: BatchState = BatchState.OPEN
) -> str:
    """A bare batch row, for tests that do not exercise Batch Intake (C1)."""
    with conn:
        conn.execute(
            "INSERT INTO batch (batch_id, list_version, has_list, has_sequence, is_synthetic,"
            " state, created_at) VALUES (?, 1, 1, 1, 1, ?, ?)",
            (batch_id, state.value, FIXED_NOW.isoformat()),
        )
    return batch_id


def insert_capture(conn: sqlite3.Connection, batch_id: str = "B1", capture_no: int = 1) -> int:
    """A bare capture row. The Capture Store (C3) replaces this on Monday."""
    with conn:
        cur = conn.execute(
            "INSERT INTO capture (batch_id, capture_no, ts, station_id, crop_ref, crop_sha256)"
            " VALUES (?, ?, ?, 'S1', 'crop.png', 'sha')",
            (batch_id, capture_no, FIXED_NOW.isoformat()),
        )
    assert cur.lastrowid is not None
    return cur.lastrowid
