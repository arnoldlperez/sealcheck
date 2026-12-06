"""SQLite connection and schema for the records in report §7.4.

Two rules are enforced by the database itself, so a bug in Python code cannot break them:

- `audit_event` and `correction` are append-only (C10, NFR-09): triggers abort any UPDATE or
  DELETE.
- A batch audit event must name a person (NFR-20): a CHECK constraint rejects a rules actor.

Tables for candidates, exceptions, reconciliations and decisions are added with the
components that write them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The default clock: an aware UTC timestamp."""
    return datetime.now(UTC)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS batch (
    batch_id            TEXT PRIMARY KEY,
    list_version        INTEGER,
    release_ts          TEXT,
    expected_count      INTEGER NOT NULL DEFAULT 0,
    has_list            INTEGER NOT NULL,
    has_sequence        INTEGER NOT NULL,
    is_synthetic        INTEGER NOT NULL,
    direction           TEXT CHECK (direction IN ('ascending', 'descending')),
    late_count          INTEGER NOT NULL DEFAULT 0,
    order_disturbed_at  INTEGER,
    last_in_order       INTEGER,
    state               TEXT NOT NULL,
    verified            INTEGER NOT NULL DEFAULT 0,
    unverified_reason   TEXT,
    completed_by        TEXT,
    completed_at        TEXT,
    created_at          TEXT NOT NULL,
    CHECK (has_list = 1 OR unverified_reason IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS expected_entry (
    batch_id           TEXT NOT NULL REFERENCES batch(batch_id),
    list_version       INTEGER NOT NULL,
    seq                INTEGER,
    applicant_ref      TEXT NOT NULL,
    name               TEXT NOT NULL,
    street             TEXT NOT NULL,
    city               TEXT NOT NULL,
    state              TEXT NOT NULL,
    zip5               TEXT NOT NULL,
    accounted_by_item  INTEGER,
    PRIMARY KEY (batch_id, list_version, applicant_ref),
    UNIQUE (batch_id, list_version, seq)
);

CREATE TABLE IF NOT EXISTS capture (
    capture_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id       TEXT NOT NULL REFERENCES batch(batch_id),
    capture_no     INTEGER NOT NULL,
    ts             TEXT NOT NULL,
    station_id     TEXT NOT NULL,
    crop_ref       TEXT NOT NULL,
    crop_sha256    TEXT NOT NULL,
    superseded_by  INTEGER REFERENCES capture(capture_id),
    set_aside      INTEGER NOT NULL DEFAULT 0,
    bundle_no      INTEGER,
    recovery_of    INTEGER,
    opened         INTEGER NOT NULL DEFAULT 0,
    UNIQUE (batch_id, capture_no)
);

CREATE TABLE IF NOT EXISTS item (
    item_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id     INTEGER NOT NULL UNIQUE REFERENCES capture(capture_id),
    status         TEXT NOT NULL,
    matched_entry  TEXT,
    failed_rule    TEXT,
    decided_by     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS correction (
    correction_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id          INTEGER NOT NULL REFERENCES item(item_id),
    user             TEXT NOT NULL CHECK (length(trim(user)) > 0),
    field            TEXT NOT NULL,
    original_value   TEXT NOT NULL,
    corrected_value  TEXT NOT NULL,
    ts               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_event (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    object_ref  TEXT NOT NULL,
    from_state  TEXT,
    to_state    TEXT NOT NULL,
    actor_kind  TEXT NOT NULL CHECK (actor_kind IN ('user', 'rules')),
    actor       TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    ts          TEXT NOT NULL,
    CHECK (object_ref NOT LIKE 'batch:%' OR actor_kind = 'user')
);

CREATE INDEX IF NOT EXISTS audit_event_object ON audit_event(object_ref);

CREATE TABLE IF NOT EXISTS candidate (
    candidate_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id      INTEGER NOT NULL REFERENCES capture(capture_id),
    engine          TEXT NOT NULL,
    engine_version  TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    name            TEXT NOT NULL,
    street          TEXT NOT NULL,
    zip             TEXT NOT NULL,
    legible         INTEGER NOT NULL,
    confidence      REAL,
    failed_rule     TEXT
);

CREATE TABLE IF NOT EXISTS recovery (
    batch_id       TEXT NOT NULL REFERENCES batch(batch_id),
    suspect_no     INTEGER NOT NULL,
    opened_by      TEXT NOT NULL,
    opened_at      TEXT NOT NULL,
    done_by        TEXT,
    done_at        TEXT,
    PRIMARY KEY (batch_id, suspect_no)
);

CREATE TABLE IF NOT EXISTS reconciliation (
    batch_id      TEXT NOT NULL REFERENCES batch(batch_id),
    version       INTEGER NOT NULL,
    list_version  INTEGER,
    computed_at   TEXT NOT NULL,
    payload       TEXT NOT NULL,
    PRIMARY KEY (batch_id, version)
);

CREATE TABLE IF NOT EXISTS decision (
    decision_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id       TEXT NOT NULL REFERENCES batch(batch_id),
    recon_version  INTEGER NOT NULL,
    decision       TEXT NOT NULL,
    user           TEXT NOT NULL,
    reason         TEXT,
    ts             TEXT NOT NULL,
    covered        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS incident (
    incident_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      TEXT NOT NULL REFERENCES batch(batch_id),
    missing       TEXT NOT NULL,
    suspects      TEXT NOT NULL,
    decision_id   INTEGER NOT NULL REFERENCES decision(decision_id),
    state         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mailed_log (
    entry_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    applicant_ref  TEXT NOT NULL,
    name           TEXT NOT NULL,
    batch_id       TEXT NOT NULL REFERENCES batch(batch_id),
    dispatch_date  TEXT NOT NULL,
    outcome        TEXT NOT NULL,
    incident_id    INTEGER REFERENCES incident(incident_id),
    capture_id     INTEGER REFERENCES capture(capture_id)
);

CREATE TRIGGER IF NOT EXISTS audit_event_no_update BEFORE UPDATE ON audit_event
BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_event_no_delete BEFORE DELETE ON audit_event
BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END;
CREATE TRIGGER IF NOT EXISTS correction_no_update BEFORE UPDATE ON correction
BEGIN SELECT RAISE(ABORT, 'correction is append-only'); END;
CREATE TRIGGER IF NOT EXISTS correction_no_delete BEFORE DELETE ON correction
BEGIN SELECT RAISE(ABORT, 'correction is append-only'); END;
"""


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (and if needed create) the database at `path`; use ":memory:" in tests.

    Callers group related writes with `with conn:` so they commit or roll back together.
    """
    if isinstance(path, Path):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    return conn
