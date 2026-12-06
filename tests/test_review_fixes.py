"""Regression tests for the findings of the Dec 5 code review (one test per finding)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from sealcheck.adapters.reconcile import SUPERVISOR_ROLE, Decision
from sealcheck.core.intake import parse_header, parse_recipient_list
from sealcheck.core.validation import Candidate
from sealcheck.errors import EngineError, IllegalTransitionError, IntakeError, StationError
from sealcheck.main import record_readings
from sealcheck.models import Actor, ExceptionType, ItemStatus
from sealcheck.scenarios import ASSISTANT, ORACLE, SUPERVISOR, Reading, Run, oracle_reader
from sealcheck.synthetic import Letter, recipients, to_csv


@pytest.fixture
def run() -> Iterator[Run]:
    with Run() as scenario_run:
        yield scenario_run


def _batch(run: Run, n: int = 5, *, hide: int | None = None) -> list[Letter]:
    letters = [Letter(e) for e in recipients(n, seed=77)]
    run.open_batch("B", [x.entry for x in letters])
    for i, letter in enumerate(letters):
        if hide is not None and i == hide:
            continue
        run.insert("B", [letter, letters[hide]] if hide is not None and i == hide - 1 else [letter])
    return letters


def _decide(run: Run, version: int, decision: Decision, reason: str | None = None) -> list[str]:
    return run.reconciler.decide(
        "B", version, decision, SUPERVISOR, role=SUPERVISOR_ROLE, reason=reason
    )


def test_1_no_decision_while_a_recovery_is_open_or_after_the_batch_changed(run: Run) -> None:
    _batch(run)
    run.complete("B")
    run.reconcile("B")
    run.station.open_suspect("B", 5, ASSISTANT)  # opened, but its letter is not re-inserted

    with pytest.raises(StationError, match="recovery is still open"):
        _decide(run, 1, Decision.DISPATCH)
    run.station.recovery_done("B", ASSISTANT)
    with pytest.raises(StationError, match="changed after v1"):
        _decide(run, 1, Decision.DISPATCH)


def test_2_a_reconciliation_cannot_be_overridden_twice(run: Run) -> None:
    _batch(run, hide=3)
    run.complete("B")
    run.reconcile("B")
    _decide(run, 1, Decision.OVERRIDE, reason="deadline")

    with pytest.raises(StationError, match="no decision is due"):
        _decide(run, 1, Decision.OVERRIDE, reason="again")
    assert run.conn.execute("SELECT COUNT(*) FROM incident").fetchone()[0] == 1


def test_3_a_match_against_a_superseded_list_does_not_count(run: Run) -> None:
    letters = _batch(run, 3)
    newer = [letters[0].entry, letters[1].entry, recipients(4, seed=78)[3]]
    header = parse_header("B", 2, "2026-12-05T09:00:00+00:00", is_synthetic=True)
    run.batches.register_list(parse_recipient_list(header, to_csv(newer)), Actor.user("adm"))

    assert letters[2].entry.applicant_ref not in run.station.accounted_refs("B")


def test_4_an_engine_failure_becomes_an_exception_and_cannot_be_resubmitted(run: Run) -> None:
    entry = recipients(1, seed=79)[0]
    run.open_batch("B", [entry])
    run.station.capture("B", 1, "crop", "sha")

    def failing() -> Iterator[Candidate]:
        yield Candidate(*ORACLE, "", "", "", legible=False)  # OCR rejected
        raise EngineError("provider unavailable")  # the LLM fallback fails

    run.station.submit("B", 1, failing())

    item = run.ledger.get(run.station.item_id("B", 1))
    assert (item.status, item.failed_rule) == (ItemStatus.EXCEPTION, ExceptionType.ENGINE_TIMEOUT)
    with pytest.raises(StationError, match="already been submitted"):
        run.station.submit(
            "B", 1, [Candidate(*ORACLE, entry.name, entry.street, entry.zip5, legible=True)]
        )


def test_5_a_corrected_item_can_be_corrected_again_to_the_same_recipient() -> None:
    with Run(reader=lambda letter: oracle_reader(Letter(letter.entry, degraded=True))) as run:
        letters = _batch(run, 2)
        e = letters[0].entry
        run.station.correct("B", 1, ASSISTANT, {"street": e.street})

        messages = run.station.correct("B", 1, ASSISTANT, {"street": e.street.upper()})

    assert "corrected" in messages[0]


def test_6_a_right_but_late_reading_can_be_confirmed_as_is() -> None:
    def late(letter: Letter) -> Reading:
        e = letter.entry
        slow = Candidate(*ORACLE, e.name, e.street, e.zip5, legible=True, timed_out=True)
        return Reading("crop", "sha-" + e.applicant_ref, [slow])

    with Run(reader=late) as run:
        letters = _batch(run, 1)
        e = letters[0].entry
        messages = run.station.correct("B", 1, ASSISTANT, {"name": e.name})
        fixes = run.ledger.corrections(run.station.item_id("B", 1))

    assert "confirmed" in messages[0]
    assert all(f.original_value == f.corrected_value for f in fixes) and len(fixes) == 3


def test_7_recording_with_an_unapproved_model_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEALCHECK_LLM_MODEL", "some-other-model")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")

    assert record_readings("llm") == 1


def test_8_a_refused_completion_does_not_change_who_completed(run: Run) -> None:
    _batch(run)
    run.complete("B")
    run.reconcile("B")

    with pytest.raises(IllegalTransitionError):
        run.station.declare_complete("B", Actor.user("someone.else"))
    row = run.conn.execute("SELECT completed_by FROM batch WHERE batch_id = 'B'").fetchone()
    assert row["completed_by"] == ASSISTANT.name


def test_9_a_non_ascii_digit_in_seq_is_refused_not_a_crash() -> None:
    header = parse_header("B", 1, "2026-12-05T09:00:00+00:00", is_synthetic=True)
    bad = "seq,applicant_ref,name,street,city,state,zip\n²,A-1,X Y,1 Main St,Tampa,FL,33620\n"

    with pytest.raises(IntakeError, match="seq"):
        parse_recipient_list(header, bad)


def test_10_an_applicant_is_reprinted_at_most_once(run: Run) -> None:
    letters = _batch(run, hide=3)
    run.complete("B")
    run.reconcile("B")
    _decide(run, 1, Decision.OVERRIDE, reason="deadline")
    missing = letters[3].entry.applicant_ref
    run.reconciler.reprint("B", missing, SUPERVISOR, role=SUPERVISOR_ROLE, reason="sealed")

    with pytest.raises(StationError, match="already been reprinted"):
        run.reconciler.reprint("B", missing, SUPERVISOR, role=SUPERVISOR_ROLE, reason="again")
