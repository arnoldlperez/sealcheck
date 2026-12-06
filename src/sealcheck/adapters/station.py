"""The fold-and-insert station: capture (C2, C3; I2), rules (C6), and assistant actions (C7; I5).

Every action returns the messages the station shows, so the command-line demo and the tests
see exactly what an assistant would. Batch-level exceptions (gaps, ORDER_DISTURBED) are derived
from the capture history by `analyze_order`; raising or closing one is written to the audit
trail with the rules version as the actor.
"""

from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchStore
from sealcheck.adapters.db import Clock, utc_now
from sealcheck.adapters.ledger import ItemLedger
from sealcheck.core.locator import Location, TrayEnvelope, due_for_banding, locate
from sealcheck.core.order import OrderState, Placement, analyze_order
from sealcheck.core.validation import Candidate, EngineId, Verdict, validate
from sealcheck.errors import EngineError, StationError
from sealcheck.models import Actor, BatchState, ExceptionType, ExpectedEntry, ItemStatus

CORRECTION_ENGINE: EngineId = ("assistant-correction", "-", "-")
_ACCOUNTED = (ItemStatus.VALIDATED.value, ItemStatus.CORRECTED.value)
_HAS_SEQ = (*_ACCOUNTED, ItemStatus.SUPERSEDED.value)
_DISPATCHED = (BatchState.DISPATCHED, BatchState.DISPATCHED_WITH_OVERRIDE)


@dataclass(frozen=True)
class StationConfig:
    approved_engines: frozenset[EngineId]
    rules_version: str = "rules-v1"
    station_id: str = "station-1"


class Station:
    """Station-side services for one database."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        audit: AuditTrail,
        ledger: ItemLedger,
        batches: BatchStore,
        config: StationConfig,
        clock: Clock = utc_now,
    ) -> None:
        self._conn = conn
        self._audit = audit
        self._ledger = ledger
        self._batches = batches
        self._config = config
        self._clock = clock
        self._rules = Actor.rules(config.rules_version)

    # ---- capture (I2) and validation (C6) -------------------------------------------------

    def capture(self, batch_id: str, capture_no: int, crop_ref: str, crop_sha256: str) -> int:
        """Store a capture. Idempotent on (batch, capture_no); refused unless capturing is open."""
        row = self._conn.execute(
            "SELECT capture_id, crop_sha256 FROM capture WHERE batch_id = ? AND capture_no = ?",
            (batch_id, capture_no),
        ).fetchone()
        if row is not None:
            if row["crop_sha256"] != crop_sha256:
                raise StationError(f"capture {capture_no} already exists with a different crop")
            return int(row["capture_id"])
        recovery = self.open_recovery(batch_id)
        if self._batches.state(batch_id) is not BatchState.OPEN and recovery is None:
            raise StationError(f"batch {batch_id} is not open for capture")
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO capture (batch_id, capture_no, ts, station_id, crop_ref, crop_sha256,"
                " recovery_of) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    capture_no,
                    self._clock().isoformat(),
                    self._config.station_id,
                    crop_ref,
                    crop_sha256,
                    recovery,
                ),
            )
        assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it after INSERT
        return cur.lastrowid

    def submit(self, batch_id: str, capture_no: int, candidates: Iterable[Candidate]) -> list[str]:
        """Validate a capture's candidates in engine order and record the outcome.

        `candidates` is consumed lazily and only until one passes, so in the OCR-first
        configuration the vision LLM is read only when the OCR candidate is rejected.
        """
        pending = iter(candidates)
        first = next(pending, None)
        if first is None:
            raise StationError("submit needs at least one candidate")
        before = self.order_state(batch_id)
        capture_id = self._capture_id(batch_id, capture_no)
        if self._conn.execute("SELECT 1 FROM item WHERE capture_id = ?", (capture_id,)).fetchone():
            raise StationError(f"capture {capture_no} has already been submitted")
        item_id = self._ledger.open_item(capture_id, self._rules)
        entries = self._batches.expected_entries(batch_id)
        accounted = self.accounted_refs(batch_id)
        verdict = Verdict(None, ExceptionType.ENGINE_TIMEOUT)
        try:
            for candidate in itertools.chain([first], pending):
                verdict = validate(
                    candidate, entries, accounted, self._config.approved_engines, traceable=True
                )
                self._store_candidate(capture_id, candidate, verdict.failed)
                if verdict.is_valid:
                    break
        except EngineError:
            # The engine failed outright (I3: provider unavailable). The item becomes an
            # exception the assistant can resolve, never a stuck candidate or a pass.
            verdict = Verdict(None, ExceptionType.ENGINE_TIMEOUT)
        if verdict.is_valid and verdict.entry is not None:
            self._ledger.transition(
                item_id,
                ItemStatus.VALIDATED,
                self._rules,
                matched_entry=verdict.entry.applicant_ref,
            )
            messages = [f"capture {capture_no}: validated {_who(verdict.entry)}"]
        else:
            assert verdict.failed is not None  # noqa: S101 - not valid means a rule failed
            self._ledger.transition(
                item_id, ItemStatus.EXCEPTION, self._rules, failed_rule=verdict.failed
            )
            messages = [
                f"capture {capture_no}: EXCEPTION {verdict.failed} - shown to the assistant"
            ]
        return messages + self._order_messages(batch_id, before) + self._banding_prompt(batch_id)

    def correct(
        self, batch_id: str, capture_no: int, user: Actor, changes: Mapping[str, str]
    ) -> list[str]:
        """Apply an assistant's correction (FR-10); the corrected fields must pass R1-R3."""
        before = self.order_state(batch_id)
        capture_id = self._capture_id(batch_id, capture_no)
        item = self._item_for(capture_id)
        last = self._last_candidate(capture_id)
        if last is None:
            raise StationError(f"capture {capture_no} has no reading to correct")
        values = {"name": last["name"], "street": last["street"], "zip5": last["zip"]}
        corrected = {**values, **changes}
        candidate = Candidate(
            *CORRECTION_ENGINE,
            corrected["name"],
            corrected["street"],
            corrected["zip5"],
            legible=True,
        )
        own_match = self._ledger.get(item).matched_entry  # re-correcting must not be a DUPLICATE
        accounted = self.accounted_refs(batch_id) - {own_match}
        verdict = validate(
            candidate,
            self._batches.expected_entries(batch_id),
            accounted,
            {CORRECTION_ENGINE},
            traceable=True,
        )
        if not verdict.is_valid or verdict.entry is None:
            raise StationError(f"the corrected values still fail: {verdict.failed}")
        diffs = {f: (values[f], v) for f, v in changes.items() if values.get(f) != v}
        action = "corrected"
        if not diffs:
            # The reading was right but failed for another reason (a timeout, a low OCR
            # confidence): the assistant confirms each value, recorded with original == new.
            diffs = {f: (values[f], values[f]) for f in values}
            action = "confirmed"
        self._ledger.correct(item, user, diffs, matched_entry=verdict.entry.applicant_ref)
        return [
            f"capture {capture_no}: {action} by {user.name} -> {_who(verdict.entry)}",
            *self._order_messages(batch_id, before),
        ]

    # ---- assistant actions on envelopes (I5) ---------------------------------------------

    def set_aside(self, batch_id: str, capture_no: int, user: Actor) -> list[str]:
        """Move an envelope to the set-aside tray with a slip carrying its capture number."""
        self._mark(batch_id, capture_no, "set_aside", user, "set-aside")
        return [f"capture {capture_no}: set aside by {user.name}"]

    def open_suspect(self, batch_id: str, capture_no: int, user: Actor) -> list[str]:
        """Open a suspect envelope (FR-17): supersede its item and start a recovery."""
        if self._batches.state(batch_id) in _DISPATCHED:
            raise StationError(f"batch {batch_id} has been dispatched; its envelopes are gone")
        if self.open_recovery(batch_id) is not None:
            raise StationError("finish the open recovery before opening another envelope")
        capture_id = self._capture_id(batch_id, capture_no)
        self._mark(batch_id, capture_no, "opened", user, "opened")
        row = self._conn.execute(
            "SELECT item_id, status FROM item WHERE capture_id = ?", (capture_id,)
        ).fetchone()
        if row is not None and row["status"] != ItemStatus.SUPERSEDED.value:
            self._ledger.transition(row["item_id"], ItemStatus.SUPERSEDED, user)
        with self._conn:
            self._conn.execute(
                "INSERT INTO recovery (batch_id, suspect_no, opened_by, opened_at)"
                " VALUES (?, ?, ?, ?)",
                (batch_id, capture_no, user.name, self._clock().isoformat()),
            )
            self._audit.record(f"recovery:{batch_id}:{capture_no}", None, "open", user)
        return [f"capture {capture_no}: opened by {user.name}; re-insert each letter found inside"]

    def recovery_done(self, batch_id: str, user: Actor) -> list[str]:
        """Close the open recovery once the opened envelope is empty."""
        suspect = self.open_recovery(batch_id)
        if suspect is None:
            raise StationError("no recovery is open")
        with self._conn:
            self._conn.execute(
                "UPDATE recovery SET done_by = ?, done_at = ?"
                " WHERE batch_id = ? AND suspect_no = ?",
                (user.name, self._clock().isoformat(), batch_id, suspect),
            )
            self._audit.record(f"recovery:{batch_id}:{suspect}", "open", "done", user)
        return [f"recovery of capture {suspect} done ({user.name})"]

    def band(self, batch_id: str, user: Actor) -> list[str]:
        """Confirm the bundle-banded prompt: record which captures the new bundle holds."""
        due = due_for_banding(self.envelopes(batch_id))
        if not due:
            raise StationError("fewer than 25 unbanded envelopes; nothing to band")
        row = self._conn.execute(
            "SELECT COALESCE(MAX(bundle_no), 0) AS n FROM capture WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        bundle = int(row["n"]) + 1
        with self._conn:
            self._conn.executemany(
                "UPDATE capture SET bundle_no = ? WHERE batch_id = ? AND capture_no = ?",
                [(bundle, batch_id, c) for c in due],
            )
            self._audit.record(f"bundle:{batch_id}:{bundle}", None, "banded", user)
        return [f"bundle {bundle} banded: {len(due)} envelopes, captures {due[0]}-{due[-1]}"]

    def locate(self, batch_id: str, capture_no: int) -> tuple[Location, str]:
        """Where an envelope is (FR-21) and the name its window should show."""
        return locate(capture_no, self.envelopes(batch_id)), self.window_name(batch_id, capture_no)

    def declare_complete(self, batch_id: str, user: Actor) -> list[str]:
        """FR-15: the assistant declares the batch complete. Refused during a recovery."""
        if self.open_recovery(batch_id) is not None:
            raise StationError("a recovery is still open")
        self._batches.set_state(batch_id, BatchState.COMPLETION_DECLARED, user)  # checks first
        with self._conn:
            self._conn.execute(
                "UPDATE batch SET completed_by = ?, completed_at = ? WHERE batch_id = ?",
                (user.name, self._clock().isoformat(), batch_id),
            )
        return [f"batch {batch_id}: completion declared by {user.name}"]

    # ---- shared read models --------------------------------------------------------------

    def placements(self, batch_id: str) -> list[Placement]:
        seq_of = {e.applicant_ref: e.seq for e in self._batches.expected_entries(batch_id)}
        rows = self._conn.execute(
            "SELECT c.capture_no, c.recovery_of, i.status, i.matched_entry FROM capture c"
            " LEFT JOIN item i ON i.capture_id = c.capture_id WHERE c.batch_id = ?"
            " ORDER BY c.capture_no",
            (batch_id,),
        ).fetchall()
        return [
            Placement(
                r["capture_no"],
                seq_of.get(r["matched_entry"]) if r["status"] in _HAS_SEQ else None,
                is_recovery=r["recovery_of"] is not None,
            )
            for r in rows
        ]

    def order_state(self, batch_id: str) -> OrderState:
        seqs = [e.seq for e in self._batches.expected_entries(batch_id) if e.seq is not None]
        return analyze_order(self.placements(batch_id), seqs)

    def envelopes(self, batch_id: str) -> list[TrayEnvelope]:
        rows = self._conn.execute(
            "SELECT capture_no, bundle_no, set_aside, opened FROM capture WHERE batch_id = ?"
            " ORDER BY capture_no",
            (batch_id,),
        ).fetchall()
        return [
            TrayEnvelope(r["capture_no"], r["bundle_no"], bool(r["set_aside"]), bool(r["opened"]))
            for r in rows
        ]

    def sealed(self, batch_id: str) -> list[int]:
        """Captures whose envelope is still sealed (in the tray or set aside)."""
        return [e.capture_no for e in self.envelopes(batch_id) if not e.opened]

    def accounted_refs(self, batch_id: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT i.matched_entry FROM item i JOIN capture c ON c.capture_id = i.capture_id"
            " WHERE c.batch_id = ? AND i.status IN (?, ?)",
            (batch_id, *_ACCOUNTED),
        ).fetchall()
        # A match against an earlier list version does not account for the current list.
        current = {e.applicant_ref for e in self._batches.expected_entries(batch_id)}
        return {r["matched_entry"] for r in rows} & current

    def open_exceptions(self, batch_id: str) -> list[int]:
        rows = self._conn.execute(
            "SELECT c.capture_no FROM item i JOIN capture c ON c.capture_id = i.capture_id"
            " WHERE c.batch_id = ? AND i.status = ? ORDER BY c.capture_no",
            (batch_id, ItemStatus.EXCEPTION.value),
        ).fetchall()
        return [r["capture_no"] for r in rows]

    def item_id(self, batch_id: str, capture_no: int) -> int:
        """The ledger item created for a capture."""
        return self._item_for(self._capture_id(batch_id, capture_no))

    def open_recovery(self, batch_id: str) -> int | None:
        row = self._conn.execute(
            "SELECT suspect_no FROM recovery WHERE batch_id = ? AND done_at IS NULL", (batch_id,)
        ).fetchone()
        return None if row is None else int(row["suspect_no"])

    def window_name(self, batch_id: str, capture_no: int) -> str:
        """The name read through this capture's window: its match, else the last reading."""
        capture_id = self._capture_id(batch_id, capture_no)
        row = self._conn.execute(
            "SELECT e.name FROM item i JOIN expected_entry e ON e.applicant_ref = i.matched_entry"
            " JOIN batch b ON b.batch_id = e.batch_id AND b.list_version = e.list_version"
            " WHERE i.capture_id = ? AND e.batch_id = ?",
            (capture_id, batch_id),
        ).fetchone()
        if row is not None:
            return str(row["name"])
        last = self._last_candidate(capture_id)
        return str(last["name"]) if last is not None else "?"

    # ---- internals -----------------------------------------------------------------------

    def _order_messages(self, batch_id: str, before: OrderState) -> list[str]:
        after = self.order_state(batch_id)
        names = {e.seq: e for e in self._batches.expected_entries(batch_id)}
        messages: list[str] = []
        with self._conn:
            for seq, gap in after.gaps.items():
                ref = f"gap:{batch_id}:{seq}"
                if seq not in before.gaps:
                    self._audit.record(ref, None, "open", self._rules)
                    messages.append(self._gap_message(batch_id, names[seq], gap.suspects))
                if not gap.is_open and (seq not in before.gaps or before.gaps[seq].is_open):
                    self._audit.record(
                        ref, "open", f"closed by capture {gap.closed_by}", self._rules
                    )
                    messages.append(f"gap closed: {_who(names[seq])} (capture {gap.closed_by})")
            if after.disturbed_at is not None and before.disturbed_at is None:
                self._audit.record(
                    f"order:{batch_id}", None, ExceptionType.ORDER_DISTURBED, self._rules
                )
                messages.append(
                    f"ORDER_DISTURBED at capture {after.disturbed_at} ({after.disturbed_reason})."
                    " Stop and put the unsealed remainder back in print order."
                )
        return messages

    def _gap_message(self, batch_id: str, entry: ExpectedEntry, suspects: tuple[int, ...]) -> str:
        text = f"SEQUENCE_GAP: {_who(entry)} missing"
        if not suspects:
            return text + " (order disturbed: suspects come at reconciliation)"
        checks = []
        for capture_no in suspects:
            where, window = self.locate(batch_id, capture_no)
            checks.append(f"capture {capture_no} ({where.describe()}; window: {window})")
        return text + "; check " + " and ".join(checks)

    def _banding_prompt(self, batch_id: str) -> list[str]:
        due = due_for_banding(self.envelopes(batch_id))
        return [f"PROMPT: band {len(due)} envelopes (captures {due[0]}-{due[-1]})"] if due else []

    def _mark(self, batch_id: str, capture_no: int, column: str, user: Actor, state: str) -> None:
        self._capture_id(batch_id, capture_no)
        with self._conn:
            # `column` is one of two fixed names chosen by this class, never user input.
            self._conn.execute(
                f"UPDATE capture SET {column} = 1 WHERE batch_id = ? AND capture_no = ?",  # noqa: S608
                (batch_id, capture_no),
            )
            self._audit.record(f"capture:{batch_id}:{capture_no}", None, state, user)

    def _capture_id(self, batch_id: str, capture_no: int) -> int:
        row = self._conn.execute(
            "SELECT capture_id FROM capture WHERE batch_id = ? AND capture_no = ?",
            (batch_id, capture_no),
        ).fetchone()
        if row is None:
            raise StationError(f"no capture {capture_no} in batch {batch_id}")
        return int(row["capture_id"])

    def _item_for(self, capture_id: int) -> int:
        row = self._conn.execute(
            "SELECT item_id FROM item WHERE capture_id = ?", (capture_id,)
        ).fetchone()
        if row is None:
            raise StationError("this capture has no item yet")
        return int(row["item_id"])

    def _last_candidate(self, capture_id: int) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self._conn.execute(
            "SELECT * FROM candidate WHERE capture_id = ? ORDER BY candidate_id DESC LIMIT 1",
            (capture_id,),
        ).fetchone()
        return row

    def _store_candidate(
        self, capture_id: int, candidate: Candidate, failed: ExceptionType | None
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO candidate (capture_id, engine, engine_version, prompt_version, name,"
                " street, zip, legible, confidence, failed_rule)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    capture_id,
                    *candidate.engine_id,
                    candidate.name,
                    candidate.street,
                    candidate.zip_code,
                    candidate.legible,
                    candidate.confidence,
                    failed,
                ),
            )


def _who(entry: ExpectedEntry) -> str:
    seq = f" (seq {entry.seq})" if entry.seq is not None else ""
    return f"{entry.name}{seq}"
