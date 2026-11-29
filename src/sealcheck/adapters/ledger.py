"""Item Ledger (C5): each item's single status, its corrections, and their audit events.

Every status change is checked against Figure 3 and written in the same transaction as its
audit event (C10). A refused change leaves both the item and the audit trail untouched.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import datetime

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.db import Clock, utc_now
from sealcheck.core.transitions import require_item_transition
from sealcheck.errors import IllegalTransitionError, SealCheckError
from sealcheck.models import Actor, ActorKind, Correction, ExceptionType, Item, ItemStatus

# The extracted fields an assistant may correct (§7.4 Candidate; rule R2 matches on these).
CORRECTABLE_FIELDS = frozenset({"name", "street", "zip5"})


class ItemNotFoundError(SealCheckError):
    """No item has the given id."""


def item_ref(item_id: int) -> str:
    """The audit object reference for an item."""
    return f"item:{item_id}"


def _parse_actor(stored: str) -> Actor:
    kind, _, name = stored.partition(":")
    return Actor(ActorKind(kind), name)


class ItemLedger:
    """Reads and changes item status. The only writer of the `item` table."""

    def __init__(self, conn: sqlite3.Connection, audit: AuditTrail, clock: Clock = utc_now) -> None:
        self._conn = conn
        self._audit = audit
        self._clock = clock

    def open_item(self, capture_id: int, actor: Actor) -> int:
        """Create the item for a new capture, in status candidate. Returns the item id."""
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO item (capture_id, status, decided_by) VALUES (?, ?, ?)",
                (capture_id, ItemStatus.CANDIDATE.value, str(actor)),
            )
            assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it after INSERT
            item_id = cur.lastrowid
            self._audit.record(item_ref(item_id), None, ItemStatus.CANDIDATE, actor)
        return item_id

    def get(self, item_id: int) -> Item:
        """The item's current row. Raises ItemNotFoundError if there is none."""
        row = self._conn.execute("SELECT * FROM item WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise ItemNotFoundError(f"no item {item_id}")
        return Item(
            item_id=row["item_id"],
            capture_id=row["capture_id"],
            status=ItemStatus(row["status"]),
            matched_entry=row["matched_entry"],
            failed_rule=ExceptionType(row["failed_rule"]) if row["failed_rule"] else None,
            decided_by=_parse_actor(row["decided_by"]),
        )

    def transition(
        self,
        item_id: int,
        target: ItemStatus,
        actor: Actor,
        *,
        matched_entry: str | None = None,
        failed_rule: ExceptionType | None = None,
    ) -> Item:
        """Move an item to `target`, recording who did it. Raises IllegalTransitionError.

        A validated item must name the entry it matched; an exception must name its rule.
        """
        if target is ItemStatus.VALIDATED and matched_entry is None:
            raise IllegalTransitionError("a validated item must name its matched entry")
        if target is ItemStatus.EXCEPTION and failed_rule is None:
            raise IllegalTransitionError("an exception must name the rule that failed")
        with self._conn:
            self._apply(item_id, target, actor, matched_entry, failed_rule)
        return self.get(item_id)

    def correct(
        self,
        item_id: int,
        user: Actor,
        changes: Mapping[str, tuple[str, str]],
        matched_entry: str,
    ) -> Item:
        """Record an assistant's correction and move the item to corrected (FR-10, NFR-09).

        `changes` maps a field name to (original value, corrected value). Each change is kept
        as its own append-only record.
        """
        if not user.is_human:
            raise IllegalTransitionError("only a named person can correct an item")
        unknown = set(changes) - CORRECTABLE_FIELDS
        if not changes or unknown:
            raise IllegalTransitionError(
                f"corrections must change one or more of {sorted(CORRECTABLE_FIELDS)}"
            )
        ts = self._clock().isoformat()
        with self._conn:
            self._apply(item_id, ItemStatus.CORRECTED, user, matched_entry, None)
            self._conn.executemany(
                "INSERT INTO correction"
                " (item_id, user, field, original_value, corrected_value, ts)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (item_id, user.name, field, original, corrected, ts)
                    for field, (original, corrected) in sorted(changes.items())
                ],
            )
        return self.get(item_id)

    def corrections(self, item_id: int) -> list[Correction]:
        """Every correction made to an item, oldest first."""
        rows = self._conn.execute(
            "SELECT * FROM correction WHERE item_id = ? ORDER BY correction_id", (item_id,)
        ).fetchall()
        return [
            Correction(
                item_id=row["item_id"],
                user=row["user"],
                field=row["field"],
                original_value=row["original_value"],
                corrected_value=row["corrected_value"],
                ts=datetime.fromisoformat(row["ts"]),
            )
            for row in rows
        ]

    def _apply(
        self,
        item_id: int,
        target: ItemStatus,
        actor: Actor,
        matched_entry: str | None,
        failed_rule: ExceptionType | None,
    ) -> None:
        current = self.get(item_id).status
        require_item_transition(current, target, actor)
        # COALESCE keeps the earlier match and failed rule when a change does not set them,
        # so a superseded item still shows what it had matched and why it was an exception.
        self._conn.execute(
            "UPDATE item SET status = ?, matched_entry = COALESCE(?, matched_entry),"
            " failed_rule = COALESCE(?, failed_rule), decided_by = ? WHERE item_id = ?",
            (target.value, matched_entry, failed_rule, str(actor), item_id),
        )
        self._audit.record(item_ref(item_id), current, target, actor)
