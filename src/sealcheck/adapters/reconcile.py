"""Reconciliation and log (C8; I6, I8) and the supervisor's dispatch decision (C9; I7).

Each reconciliation is a new numbered version that records the list version it used (NFR-07)
and why each suspect set is as large as it is (FR-18). A decision must cite the latest version.
Dispatch passes only through the CP3 gate; anything else is a hold or a recorded override, and
an override that leaves a suspect unopened creates a disclosure-risk incident (FR-20).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchStore
from sealcheck.adapters.db import Clock, utc_now
from sealcheck.adapters.station import Station
from sealcheck.core.gate import GateFacts, unmet_conditions
from sealcheck.core.normalize import normalize_text
from sealcheck.core.suspects import SuspectSet, suspects_for
from sealcheck.errors import AuthorizationError, GateRefusedError, StationError
from sealcheck.models import Actor, BatchState, ItemStatus

SUPERVISOR_ROLE = "supervisor"


class Decision(StrEnum):
    DISPATCH = "dispatch"
    HOLD = "hold"
    OVERRIDE = "override"
    REPRINT = "reprint"


@dataclass(frozen=True)
class Reconciliation:
    batch_id: str
    version: int
    list_version: int | None
    accounted: tuple[str, ...]
    outstanding: tuple[str, ...]
    suspects: tuple[SuspectSet, ...]
    open_exceptions: tuple[int, ...]
    order_disturbed_at: int | None

    @property
    def suspect_captures(self) -> list[int]:
        return sorted({c for s in self.suspects for c in s.captures})


@dataclass(frozen=True)
class LogEntry:
    applicant_ref: str
    name: str
    batch_id: str
    dispatch_date: str
    outcome: str
    incident_id: int | None
    capture_id: int | None


class Reconciler:
    """Builds reconciliations, records decisions, and answers inquiries."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        audit: AuditTrail,
        batches: BatchStore,
        station: Station,
        clock: Clock = utc_now,
    ) -> None:
        self._conn = conn
        self._audit = audit
        self._batches = batches
        self._station = station
        self._clock = clock

    def reconcile(self, batch_id: str, user: Actor) -> Reconciliation:
        """Compute and store a new reconciliation version (FR-11, FR-16, FR-18)."""
        if self._station.open_recovery(batch_id) is not None:
            raise StationError("a recovery is still open")
        latest = self.latest(batch_id)
        recon = self._compute(batch_id, 1 if latest is None else latest.version + 1)
        self._batches.set_state(batch_id, BatchState.RECONCILED, user)
        with self._conn:
            self._conn.execute(
                "INSERT INTO reconciliation (batch_id, version, list_version, computed_at, payload)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    batch_id,
                    recon.version,
                    recon.list_version,
                    self._clock().isoformat(),
                    json.dumps(_payload(recon)),
                ),
            )
        return recon

    def _compute(self, batch_id: str, version: int) -> Reconciliation:
        batch = self._batches.get(batch_id)
        entries = self._batches.expected_entries(batch_id)
        accounted = self._station.accounted_refs(batch_id)
        outstanding = [e for e in entries if e.applicant_ref not in accounted]
        order = self._station.order_state(batch_id)
        suspects = suspects_for(
            outstanding,
            self._station.placements(batch_id),
            order,
            has_sequence=batch.has_sequence,
            sealed=self._station.sealed(batch_id),
        )
        return Reconciliation(
            batch_id=batch_id,
            version=version,
            list_version=batch.list_version,
            accounted=tuple(sorted(accounted)),
            outstanding=tuple(e.applicant_ref for e in outstanding),
            suspects=tuple(suspects),
            open_exceptions=tuple(self._station.open_exceptions(batch_id)),
            order_disturbed_at=order.disturbed_at,
        )

    def _snapshot(self, batch_id: str) -> tuple[Any, ...]:
        """What a reconciliation computed now would contain, to detect a stale version."""
        return _comparable(self._compute(batch_id, 0))

    def latest(self, batch_id: str) -> Reconciliation | None:
        row = self._conn.execute(
            "SELECT * FROM reconciliation WHERE batch_id = ? ORDER BY version DESC LIMIT 1",
            (batch_id,),
        ).fetchone()
        if row is None:
            return None
        data = json.loads(row["payload"])
        return Reconciliation(
            batch_id=batch_id,
            version=row["version"],
            list_version=row["list_version"],
            accounted=tuple(data["accounted"]),
            outstanding=tuple(data["outstanding"]),
            suspects=tuple(
                SuspectSet(s["applicant_ref"], s["case"], tuple(s["captures"]))
                for s in data["suspects"]
            ),
            open_exceptions=tuple(data["open_exceptions"]),
            order_disturbed_at=data["order_disturbed_at"],
        )

    def decide(
        self,
        batch_id: str,
        recon_version: int,
        decision: Decision,
        user: Actor,
        *,
        role: str,
        reason: str | None = None,
    ) -> list[str]:
        """Record a supervisor decision (I7). Dispatch must pass CP3; override needs a reason."""
        _require_supervisor(role)
        latest = self.latest(batch_id)
        if latest is None or recon_version != latest.version:
            raise StationError(f"reconciliation v{recon_version} is not the latest; reload it")
        if self._batches.state(batch_id) not in (BatchState.RECONCILED, BatchState.HELD):
            raise StationError(
                f"batch {batch_id} is {self._batches.state(batch_id)}; no decision is due"
            )
        if self._station.open_recovery(batch_id) is not None:
            raise StationError("a recovery is still open")
        if self._snapshot(batch_id) != _comparable(latest):
            raise StationError(f"the batch changed after v{latest.version}; reconcile again")
        if decision is Decision.HOLD:
            self._batches.set_state(batch_id, BatchState.HELD, user)
            self._record(batch_id, latest, decision, user, reason, covered={})
            return [f"batch {batch_id} held by {user.name}: {reason or 'no reason given'}"]
        if decision is Decision.DISPATCH:
            unmet = unmet_conditions(self._gate_facts(batch_id, latest))
            if unmet:
                raise GateRefusedError(unmet)
            self._batches.set_state(batch_id, BatchState.DISPATCHED, user)
            self._record(batch_id, latest, decision, user, reason, covered={})
            with self._conn:
                self._conn.execute("UPDATE batch SET verified = 1 WHERE batch_id = ?", (batch_id,))
            self._write_log(batch_id, latest, "dispatched", incident=None)
            return [f"batch {batch_id} dispatched by {user.name} (CP3 passed, v{latest.version})"]
        if decision is Decision.OVERRIDE:
            return self._override(batch_id, latest, user, reason)
        raise StationError(f"use reprint() for {decision}")

    def reprint(
        self, batch_id: str, applicant_ref: str, user: Actor, *, role: str, reason: str
    ) -> list[str]:
        """FR-17: reprint after an override. Closes the shortfall but not the incident."""
        _require_supervisor(role)
        latest = self.latest(batch_id)
        if (
            self._batches.state(batch_id) is not BatchState.DISPATCHED_WITH_OVERRIDE
            or latest is None
        ):
            raise StationError("a reprint follows an override that left the recipient outstanding")
        if applicant_ref not in latest.outstanding:
            raise StationError(f"{applicant_ref} is not outstanding")
        if not reason.strip():
            raise StationError("record why the original is not available")
        already = self._conn.execute(
            "SELECT 1 FROM mailed_log WHERE batch_id = ? AND applicant_ref = ? AND outcome = ?",
            (batch_id, applicant_ref, "reprinted"),
        ).fetchone()
        if already:
            raise StationError(f"{applicant_ref} has already been reprinted")
        self._record(
            batch_id, latest, Decision.REPRINT, user, reason, covered={"entries": [applicant_ref]}
        )
        self._batches.set_state(batch_id, BatchState.DISPATCHED_WITH_OVERRIDE, user)
        entry = next(
            e for e in self._batches.expected_entries(batch_id) if e.applicant_ref == applicant_ref
        )
        with self._conn:
            self._conn.execute(
                "INSERT INTO mailed_log (applicant_ref, name, batch_id, dispatch_date, outcome)"
                " VALUES (?, ?, ?, ?, 'reprinted')",
                (applicant_ref, entry.name, batch_id, self._clock().date().isoformat()),
            )
        return [f"reprint recorded for {entry.name}; the incident stays open"]

    def inquire(self, name: str, user: Actor) -> list[LogEntry]:
        """I8: log entries for an applicant name; an empty list means not_found. Audited."""
        with self._conn:
            self._audit.record("log:query", None, "queried", user)
        rows = self._conn.execute("SELECT * FROM mailed_log ORDER BY entry_id").fetchall()
        wanted = normalize_text(name)
        return [
            LogEntry(
                r["applicant_ref"],
                r["name"],
                r["batch_id"],
                r["dispatch_date"],
                r["outcome"],
                r["incident_id"],
                r["capture_id"],
            )
            for r in rows
            if normalize_text(r["name"]) == wanted
        ]

    def incident_state(self, incident_id: int) -> str:
        row = self._conn.execute(
            "SELECT state FROM incident WHERE incident_id = ?", (incident_id,)
        ).fetchone()
        return str(row["state"])

    # ---- internals -----------------------------------------------------------------------

    def _override(
        self, batch_id: str, latest: Reconciliation, user: Actor, reason: str | None
    ) -> list[str]:
        if not reason or not reason.strip():
            raise StationError("an override needs a reason (FR-13)")
        unopened = [c for c in latest.suspect_captures if c in self._station.sealed(batch_id)]
        covered = {"entries": list(latest.outstanding), "suspects": unopened}
        self._batches.set_state(batch_id, BatchState.DISPATCHED_WITH_OVERRIDE, user)
        decision_id = self._record(batch_id, latest, Decision.OVERRIDE, user, reason, covered)
        incident = None
        if unopened:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO incident (batch_id, missing, suspects, decision_id, state)"
                    " VALUES (?, ?, ?, ?, 'open')",
                    (
                        batch_id,
                        json.dumps(list(latest.outstanding)),
                        json.dumps(unopened),
                        decision_id,
                    ),
                )
            incident = cur.lastrowid
        self._write_log(batch_id, latest, "dispatched_with_override", incident=incident)
        messages = [f"batch {batch_id} dispatched with override by {user.name}: {reason}"]
        if incident is not None:
            messages.append(
                f"INCIDENT {incident}: disclosure risk; suspect capture(s) {unopened} left sealed"
            )
        return messages

    def _gate_facts(self, batch_id: str, latest: Reconciliation) -> GateFacts:
        batch = self._batches.get(batch_id)
        sealed = set(self._station.sealed(batch_id))
        return GateFacts(
            completion_declared=self._completed(batch_id),
            cites_latest_reconciliation=True,  # checked before the gate runs
            outstanding=len(latest.outstanding),
            unopened_suspects=len([c for c in latest.suspect_captures if c in sealed]),
            open_exceptions=len(latest.open_exceptions),
            verified=batch.has_list,
        )

    def _completed(self, batch_id: str) -> bool:
        row = self._conn.execute(
            "SELECT completed_by FROM batch WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        return row is not None and row["completed_by"] is not None

    def _record(
        self,
        batch_id: str,
        latest: Reconciliation,
        decision: Decision,
        user: Actor,
        reason: str | None,
        covered: dict[str, Any],
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO decision"
                " (batch_id, recon_version, decision, user, reason, ts, covered)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    latest.version,
                    decision.value,
                    user.name,
                    reason,
                    self._clock().isoformat(),
                    json.dumps(covered),
                ),
            )
        assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it after INSERT
        return cur.lastrowid

    def _write_log(
        self, batch_id: str, latest: Reconciliation, outcome: str, incident: int | None
    ) -> None:
        """FR-14: one log row per recipient; an override shows on each affected one (NFR-21)."""
        entries = {e.applicant_ref: e for e in self._batches.expected_entries(batch_id)}
        suspect_refs = self._refs_in(batch_id, latest.suspect_captures)
        today = self._clock().date().isoformat()
        evidence = self._evidence(batch_id)
        rows: list[tuple[str, str, str, str, str, int | None, int | None]] = []
        for ref in latest.accounted:
            linked = incident if ref in suspect_refs else None
            rows.append((ref, entries[ref].name, batch_id, today, outcome, linked, evidence[ref]))
        for ref in latest.outstanding:
            missed = "not_mailed_" + outcome
            rows.append((ref, entries[ref].name, batch_id, today, missed, incident, None))
        with self._conn:
            self._conn.executemany(
                "INSERT INTO mailed_log (applicant_ref, name, batch_id, dispatch_date, outcome,"
                " incident_id, capture_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )

    def _evidence(self, batch_id: str) -> dict[str, int]:
        """NFR-06: the capture behind each accounted recipient (its validated or corrected item)."""
        rows = self._conn.execute(
            "SELECT i.matched_entry, c.capture_id FROM item i JOIN capture c"
            " ON c.capture_id = i.capture_id WHERE c.batch_id = ? AND i.status IN (?, ?)",
            (batch_id, ItemStatus.VALIDATED.value, ItemStatus.CORRECTED.value),
        ).fetchall()
        return {r["matched_entry"]: int(r["capture_id"]) for r in rows}

    def _refs_in(self, batch_id: str, capture_nos: list[int]) -> set[str]:
        """Applicants whose letters were read from these captures (the concealing envelopes)."""
        if not capture_nos:
            return set()
        rows = self._conn.execute(
            "SELECT c.capture_no, i.matched_entry FROM capture c JOIN item i"
            " ON i.capture_id = c.capture_id WHERE c.batch_id = ?",
            (batch_id,),
        ).fetchall()
        wanted = set(capture_nos)
        return {
            r["matched_entry"] for r in rows if r["capture_no"] in wanted and r["matched_entry"]
        }


def _comparable(recon: Reconciliation) -> tuple[Any, ...]:
    suspects = tuple((s.applicant_ref, str(s.case), tuple(s.captures)) for s in recon.suspects)
    return (recon.accounted, recon.outstanding, suspects, recon.open_exceptions)


def _require_supervisor(role: str) -> None:
    if role != SUPERVISOR_ROLE:
        raise AuthorizationError(
            "only the Mailroom Supervisor may decide dispatch (NFR-04, NFR-21)"
        )


def _payload(recon: Reconciliation) -> dict[str, Any]:
    return {
        "accounted": list(recon.accounted),
        "outstanding": list(recon.outstanding),
        "suspects": [
            {"applicant_ref": s.applicant_ref, "case": s.case, "captures": list(s.captures)}
            for s in recon.suspects
        ],
        "open_exceptions": list(recon.open_exceptions),
        "order_disturbed_at": recon.order_disturbed_at,
    }
