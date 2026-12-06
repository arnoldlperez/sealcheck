"""Seeded acceptance scenarios S1-S6 (report §4.1), run end to end through the real services.

Each scenario prints what the station and the supervisor would see, and returns the facts its
acceptance criterion checks. The reader is pluggable: the default oracle returns each letter's
ground truth, and the evaluation plugs in recorded OCR and vision-LLM readings instead.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchStore
from sealcheck.adapters.db import Clock, connect, utc_now
from sealcheck.adapters.engines import RecordedReader
from sealcheck.adapters.ledger import ItemLedger
from sealcheck.adapters.reconcile import SUPERVISOR_ROLE, Decision, Reconciler, Reconciliation
from sealcheck.adapters.station import Station, StationConfig
from sealcheck.core.intake import parse_header, parse_recipient_list
from sealcheck.core.validation import Candidate, EngineId
from sealcheck.errors import SealCheckError, StationError
from sealcheck.models import Actor, ExpectedEntry
from sealcheck.render import load_manifest
from sealcheck.synthetic import Letter, recipients, to_csv

ORACLE: EngineId = ("oracle", "ground-truth", "-")
ASSISTANT = Actor.user("assistant.demo")
SUPERVISOR = Actor.user("supervisor.demo")
ADMISSIONS = Actor.user("admissions.demo")


@dataclass(frozen=True)
class Reading:
    """What the station gets for one inserted letter: its stored crop and the engine readings."""

    crop_ref: str
    crop_sha256: str
    candidates: Iterable[Candidate]


Reader = Callable[[Letter], Reading]


def oracle_reader(letter: Letter) -> Reading:
    """Ground truth, or an unreadable street line for a degraded sheet."""
    e = letter.entry
    street = "" if letter.degraded else e.street
    ref = f"synthetic:{e.applicant_ref}"
    candidate = Candidate(*ORACLE, e.name, street, e.zip5, legible=not letter.degraded)
    return Reading(ref, hashlib.sha256(ref.encode()).hexdigest(), [candidate])


def crop_reader(recorded: RecordedReader, evalset_dir: Path, variant: str = "clean") -> Reader:
    """Read each letter from its frozen crop in `variant`, through the recorded engines."""
    crops = {r.applicant_ref: r for r in load_manifest(evalset_dir) if r.variant == variant}

    def read(letter: Letter) -> Reading:
        record = crops.get(letter.entry.applicant_ref)
        if record is None:
            raise StationError(f"no frozen crop for {letter.entry.applicant_ref}")
        png = (evalset_dir / record.file).read_bytes()
        return Reading(f"evalset/{record.file}", record.sha256, recorded.candidates(png))

    return read


class Run:
    """One database and the services over it, plus the lines a person would see."""

    def __init__(
        self,
        db: str = ":memory:",
        reader: Reader = oracle_reader,
        approved: frozenset[EngineId] = frozenset({ORACLE}),
        clock: Clock = utc_now,
    ) -> None:
        self.conn = connect(db)
        self.audit = AuditTrail(self.conn, clock)
        self.ledger = ItemLedger(self.conn, self.audit, clock)
        self.batches = BatchStore(self.conn, self.audit, clock)
        self.station = Station(
            self.conn, self.audit, self.ledger, self.batches, StationConfig(approved), clock
        )
        self.reconciler = Reconciler(self.conn, self.audit, self.batches, self.station, clock)
        self.reader = reader
        self.lines: list[str] = []
        self._next: dict[str, int] = {}
        self.contents: dict[tuple[str, int], list[Letter]] = {}

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Run:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def say(self, *lines: str) -> None:
        self.lines.extend(lines)

    def open_batch(self, batch_id: str, entries: list[ExpectedEntry]) -> None:
        header = parse_header(batch_id, 1, "2026-12-05T08:00:00-05:00", is_synthetic=True)
        batch = self.batches.register_list(
            parse_recipient_list(header, to_csv(entries)), ADMISSIONS
        )
        kind = "with sequence numbers" if batch.has_sequence else "WITHOUT sequence numbers"
        self.say(f"[admissions] batch {batch_id}: {batch.expected_count} recipients, {kind}")

    def insert(self, batch_id: str, letters: list[Letter]) -> int:
        """Fold `letters` into one envelope. Only the top letter's window is captured."""
        capture_no = self._next.get(batch_id, 0) + 1
        self._next[batch_id] = capture_no
        self.contents[(batch_id, capture_no)] = letters
        reading = self.reader(letters[0])
        self.station.capture(batch_id, capture_no, reading.crop_ref, reading.crop_sha256)
        messages = self.station.submit(batch_id, capture_no, reading.candidates)
        self.say(*(f"[station] {m}" for m in messages))
        if any(m.startswith("PROMPT") for m in messages):
            self.say(*(f"[station] {m}" for m in self.station.band(batch_id, ASSISTANT)))
        return capture_no

    def recover(self, batch_id: str, capture_no: int) -> list[Letter]:
        """Open a suspect envelope and re-insert each letter found inside, one per envelope."""
        self.say(
            *(f"[station] {m}" for m in self.station.open_suspect(batch_id, capture_no, ASSISTANT))
        )
        found = self.contents[(batch_id, capture_no)]
        for letter in found:
            self.insert(batch_id, [letter])
        self.say(*(f"[station] {m}" for m in self.station.recovery_done(batch_id, ASSISTANT)))
        return found

    def resolve_exceptions(self, batch_id: str) -> None:
        """The assistant reads each excepted letter in hand and corrects its fields (FR-10)."""
        for capture_no in self.station.open_exceptions(batch_id):
            e = self.contents[(batch_id, capture_no)][0].entry
            fields = {"name": e.name, "street": e.street, "zip5": e.zip5}
            try:
                messages = self.station.correct(batch_id, capture_no, ASSISTANT, fields)
            except SealCheckError as err:
                messages = [f"capture {capture_no}: correction refused ({err})"]
            self.say(*(f"[station] {m}" for m in messages))

    def complete(self, batch_id: str) -> None:
        self.say(*(f"[station] {m}" for m in self.station.declare_complete(batch_id, ASSISTANT)))

    def reconcile(self, batch_id: str) -> Reconciliation:
        recon = self.reconciler.reconcile(batch_id, ASSISTANT)
        listed = f"list v{recon.list_version}" if recon.list_version else "no list"
        self.say(
            f"[reconciliation v{recon.version}] {listed}: "
            f"{len(recon.accounted)} accounted, {len(recon.outstanding)} outstanding, "
            f"{len(recon.open_exceptions)} open exception(s)"
        )
        for s in recon.suspects:
            self.say(
                f"[reconciliation v{recon.version}]   {s.applicant_ref} missing; "
                f"suspects ({s.case}, {len(s.captures)}): {list(s.captures)}"
            )
        return recon

    def decide(
        self, batch_id: str, recon: Reconciliation, decision: Decision, reason: str | None = None
    ) -> bool:
        """A supervisor decision. Returns False (and shows why) if it was refused."""
        try:
            messages = self.reconciler.decide(
                batch_id, recon.version, decision, SUPERVISOR, role=SUPERVISOR_ROLE, reason=reason
            )
        except SealCheckError as e:
            self.say(f"[supervisor] {decision} REFUSED: {e}")
            return False
        self.say(*(f"[supervisor] {m}" for m in messages))
        return True


def _letters(entries: list[ExpectedEntry]) -> list[Letter]:
    return [Letter(e) for e in entries]


def s1_clean(run: Run) -> dict[str, Any]:
    """S1: every item validates; zero outstanding, zero suspects; dispatch passes CP3."""
    entries = recipients(30, seed=101)
    run.open_batch("S1", entries)
    for letter in _letters(entries):
        run.insert("S1", [letter])
    run.complete("S1")
    recon = run.reconcile("S1")
    dispatched = run.decide("S1", recon, Decision.DISPATCH)
    return {"outstanding": recon.outstanding, "suspects": recon.suspects, "dispatched": dispatched}


def _double_insertion(run: Run, batch_id: str, *, recover: bool) -> dict[str, Any]:
    entries = recipients(30, seed=102)
    run.open_batch(batch_id, entries)
    letters = _letters(entries)
    concealing = 0
    opened = False
    i = 0
    while i < len(letters):
        if letters[i].entry.seq == 18:  # sheets 18 and 19 stuck together
            concealing = run.insert(batch_id, [letters[i], letters[i + 1]])
            i += 2
            continue
        run.insert(batch_id, [letters[i]])
        gap = run.station.order_state(batch_id).gaps.get(19)
        if recover and gap is not None and gap.is_open and not opened:
            # The assistant opens the envelopes the gap message names, in order, until the
            # missing letter turns up.
            for capture_no in gap.suspects:
                run.say(f"[assistant] opening capture {capture_no}, named in the gap message")
                if any(letter.entry.seq == 19 for letter in run.recover(batch_id, capture_no)):
                    break
            opened = True
        i += 1
    return {"entries": entries, "concealing": concealing}


def s2_double_insertion_recovered(run: Run) -> dict[str, Any]:
    """S2: the gap names the two neighbors, the suspect is opened mid-batch, the batch clears."""
    facts = _double_insertion(run, "S2", recover=True)
    run.resolve_exceptions("S2")
    run.complete("S2")
    recon = run.reconcile("S2")
    dispatched = run.decide("S2", recon, Decision.DISPATCH)
    gap_lines = [line for line in run.lines if "SEQUENCE_GAP" in line]
    return {
        **facts,
        "gap_lines": gap_lines,
        "outstanding": recon.outstanding,
        "dispatched": dispatched,
    }


def s3_unreadable_then_corrected(run: Run) -> dict[str, Any]:
    """S3: a degraded capture becomes a named exception; the assistant's correction is kept."""
    entries = recipients(10, seed=103)
    run.open_batch("S3", entries)
    for e in entries:
        run.insert("S3", [Letter(e, degraded=e.seq == 5)])
    run.say(
        *(
            f"[station] {m}"
            for m in run.station.correct("S3", 5, ASSISTANT, {"street": entries[4].street})
        )
    )
    item = run.ledger.get(run.station.item_id("S3", 5))
    run.complete("S3")
    recon = run.reconcile("S3")
    dispatched = run.decide("S3", recon, Decision.DISPATCH)
    return {
        "item": item,
        "corrections": run.ledger.corrections(item.item_id),
        "dispatched": dispatched,
    }


def s4_missing_or_sequence_less_list(run: Run) -> dict[str, Any]:
    """S4: no list -> never verified; no sequence numbers -> every envelope is a suspect."""
    opened = run.batches.open_without_list("S4a", "Admissions list not sent", ASSISTANT)
    run.say(f"[station] batch S4a opened WITHOUT a list: {opened.unverified_reason}")
    for letter in _letters(recipients(5, seed=104)):
        run.insert("S4a", [letter])
    run.complete("S4a")
    no_list = run.reconcile("S4a")
    no_list_dispatched = run.decide("S4a", no_list, Decision.DISPATCH)

    entries = recipients(30, seed=105, with_sequence=False)
    run.open_batch("S4b", entries)
    letters = _letters(entries)
    for i, letter in enumerate(letters):
        if i == 8:
            continue  # sheet 9 is stuck behind sheet 8
        run.insert("S4b", [letter, letters[8]] if i == 7 else [letter])
    run.complete("S4b")
    seq_less = run.reconcile("S4b")
    return {
        "no_list_dispatched": no_list_dispatched,
        "suspects": seq_less.suspects,
        "captures": len(run.station.sealed("S4b")),
    }


def s5_override_with_unopened_suspect(run: Run) -> dict[str, Any]:
    """S5: override records an incident visible in the log; a reprint does not close it."""
    facts = _double_insertion(run, "S5", recover=False)
    run.resolve_exceptions("S5")
    run.complete("S5")
    recon = run.reconcile("S5")
    refused = not run.decide("S5", recon, Decision.DISPATCH)
    run.decide("S5", recon, Decision.OVERRIDE, reason="truck leaving; deadline mailing")
    missing = facts["entries"][18]  # seq 19
    concealer = facts["entries"][17]  # seq 18, whose envelope holds the missing letter
    answers = {e.name: run.reconciler.inquire(e.name, SUPERVISOR) for e in (missing, concealer)}
    for name, rows in answers.items():
        run.say(
            f"[inquiry] {name}: "
            + "; ".join(f"{r.outcome}, incident {r.incident_id}" for r in rows)
        )
    run.say(
        *(
            f"[supervisor] {m}"
            for m in run.reconciler.reprint(
                "S5",
                missing.applicant_ref,
                SUPERVISOR,
                role=SUPERVISOR_ROLE,
                reason="original left sealed in another applicant's envelope",
            )
        )
    )
    incident = next(r.incident_id for r in answers[missing.name] if r.incident_id)
    return {
        "refused": refused,
        "answers": answers,
        "incident_state": run.reconciler.incident_state(incident),
    }


def s6_disturbed_order(run: Run) -> dict[str, Any]:
    """S6: a slip within tolerance closes itself; a re-stacked segment raises ORDER_DISTURBED."""
    slipped = recipients(20, seed=106)
    run.open_batch("S6a", slipped)
    order = [*range(1, 11), 12, 11, *range(13, 21)]
    for seq in order:
        run.insert("S6a", [Letter(slipped[seq - 1])])
    slip_state = run.station.order_state("S6a")

    entries = recipients(30, seed=107)
    run.open_batch("S6b", entries)
    by_seq = {e.seq: Letter(e) for e in entries}
    concealing = 0
    for seq in [*range(1, 11), 15, 11, 12, 13, 14, 16, *range(18, 31)]:
        if seq == 16:  # dropped segment re-stacked; sheet 17 stuck behind 16
            concealing = run.insert("S6b", [by_seq[16], by_seq[17]])
        else:
            run.insert("S6b", [by_seq[seq]])
    run.complete("S6b")
    recon = run.reconcile("S6b")
    whole_batch = len(run.station.sealed("S6b"))
    run.decide("S6b", recon, Decision.HOLD, reason="open the suspects")
    [suspect_set] = recon.suspects
    for capture_no in suspect_set.captures[:3]:
        where, window = run.station.locate("S6b", capture_no)
        run.say(
            f"[station] capture {capture_no} -> {where.describe()}; window should read {window}"
        )
    opened = 0
    for capture_no in suspect_set.captures:
        opened += 1
        found = run.recover("S6b", capture_no)
        if any(letter.entry.seq == 17 for letter in found):
            break
    final = run.reconcile("S6b")
    dispatched = run.decide("S6b", final, Decision.DISPATCH)
    run.say(
        f"[summary] suspects {len(suspect_set.captures)} of {whole_batch} envelopes; "
        f"opened {opened} to recover the letter"
    )
    return {
        "slip_state": slip_state,
        "suspect_set": suspect_set,
        "concealing": concealing,
        "disturbed_at": recon.order_disturbed_at,
        "opened": opened,
        "dispatched": dispatched,
        "whole_batch": whole_batch,
    }


SCENARIOS: dict[str, Callable[[Run], dict[str, Any]]] = {
    "S1": s1_clean,
    "S2": s2_double_insertion_recovered,
    "S3": s3_unreadable_then_corrected,
    "S4": s4_missing_or_sequence_less_list,
    "S5": s5_override_with_unopened_suspect,
    "S6": s6_disturbed_order,
}
