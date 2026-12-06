"""Acceptance scenarios S1-S6 end to end (report §4.1), plus the refusals around them."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from sealcheck.adapters.reconcile import SUPERVISOR_ROLE, Decision
from sealcheck.core.suspects import SuspectCase
from sealcheck.errors import AuthorizationError, IllegalTransitionError, StationError
from sealcheck.main import main
from sealcheck.models import ExceptionType, ItemStatus
from sealcheck.scenarios import (
    ASSISTANT,
    SUPERVISOR,
    Run,
    s1_clean,
    s2_double_insertion_recovered,
    s3_unreadable_then_corrected,
    s4_missing_or_sequence_less_list,
    s5_override_with_unopened_suspect,
    s6_disturbed_order,
)
from sealcheck.synthetic import Letter, recipients


@pytest.fixture
def run() -> Iterator[Run]:
    with Run() as scenario_run:
        yield scenario_run


def test_s1_clean_batch_reconciles_and_dispatches(run: Run) -> None:
    facts = s1_clean(run)

    assert (facts["outstanding"], facts["suspects"], facts["dispatched"]) == ((), (), True)


def test_s2_gap_names_the_neighbors_and_recovery_clears_the_batch(run: Run) -> None:
    facts = s2_double_insertion_recovered(run)

    [gap] = facts["gap_lines"]
    assert "(seq 19) missing" in gap and "capture 18" in gap and "capture 19" in gap
    assert (facts["outstanding"], facts["dispatched"]) == ((), True)


def test_s3_unreadable_capture_is_named_and_the_correction_is_kept(run: Run) -> None:
    facts = s3_unreadable_then_corrected(run)

    assert (facts["item"].status, facts["item"].failed_rule) == (
        ItemStatus.CORRECTED,
        ExceptionType.UNREADABLE,
    )
    [fix] = facts["corrections"]
    assert (fix.field, fix.original_value, fix.user) == ("street", "", "assistant.demo")
    assert facts["dispatched"]
    assert any("EXCEPTION UNREADABLE" in line for line in run.lines)


def test_s4_no_list_is_never_verified_and_no_sequence_means_whole_batch(run: Run) -> None:
    facts = s4_missing_or_sequence_less_list(run)

    assert facts["no_list_dispatched"] is False
    [suspects] = facts["suspects"]
    assert suspects.case is SuspectCase.WHOLE_BATCH
    assert len(suspects.captures) == facts["captures"] == 29


def test_s5_override_creates_an_incident_that_a_reprint_does_not_close(run: Run) -> None:
    facts = s5_override_with_unopened_suspect(run)

    assert facts["refused"]
    for rows in facts["answers"].values():
        assert any(r.incident_id is not None for r in rows)
    assert facts["incident_state"] == "open"


def test_s6_slip_is_tolerated_and_disturbed_segment_is_suspected_and_recovered(run: Run) -> None:
    facts = s6_disturbed_order(run)

    slip = facts["slip_state"]
    assert (slip.disturbed_at, slip.open_gaps, len(slip.late)) == (None, [], 1)
    suspects = facts["suspect_set"]
    assert suspects.case is SuspectCase.FROM_LAST_IN_ORDER
    assert facts["concealing"] in suspects.captures
    assert min(suspects.captures) == 10  # captures before the last in-order point are clear
    assert len(suspects.captures) < facts["whole_batch"]
    assert facts["dispatched"]


def _reconciled(run: Run) -> Run:
    s5_entries = recipients(5, seed=9)
    run.open_batch("B", s5_entries)
    for e in s5_entries:
        run.insert("B", [Letter(e)])
    run.complete("B")
    run.reconcile("B")
    return run


def test_only_a_supervisor_may_decide_dispatch(run: Run) -> None:
    _reconciled(run)

    with pytest.raises(AuthorizationError):
        run.reconciler.decide("B", 1, Decision.DISPATCH, ASSISTANT, role="assistant")


def test_decision_on_a_stale_reconciliation_is_refused(run: Run) -> None:
    _reconciled(run)
    run.reconcile("B")

    with pytest.raises(StationError, match="not the latest"):
        run.reconciler.decide("B", 1, Decision.DISPATCH, SUPERVISOR, role=SUPERVISOR_ROLE)


def test_override_needs_a_reason(run: Run) -> None:
    _reconciled(run)

    with pytest.raises(StationError, match="reason"):
        run.reconciler.decide("B", 1, Decision.OVERRIDE, SUPERVISOR, role=SUPERVISOR_ROLE)


def test_capture_is_idempotent_and_refused_once_the_batch_is_closed(run: Run) -> None:
    _reconciled(run)

    original = run.conn.execute(
        "SELECT capture_id, crop_ref, crop_sha256 FROM capture WHERE capture_no = 1"
    ).fetchone()
    resent = run.station.capture("B", 1, original["crop_ref"], original["crop_sha256"])

    assert resent == original["capture_id"]
    with pytest.raises(StationError, match="different crop"):
        run.station.capture("B", 1, "x", "sha-new")
    with pytest.raises(StationError, match="not open"):
        run.station.capture("B", 99, "x", "sha")


def test_completion_is_refused_while_a_recovery_is_open(run: Run) -> None:
    entries = recipients(5, seed=10)
    run.open_batch("B", entries)
    run.insert("B", [Letter(entries[0])])
    run.station.open_suspect("B", 1, ASSISTANT)

    with pytest.raises(StationError, match="recovery is still open"):
        run.station.declare_complete("B", ASSISTANT)


def test_inquiry_for_an_unknown_name_returns_nothing_and_is_audited(run: Run) -> None:

    assert run.reconciler.inquire("Nobody Here", SUPERVISOR) == []
    assert len(run.audit.events_for("log:query")) == 1


def test_demo_command_runs_every_scenario(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["demo", "all"]) == 0
    out = capsys.readouterr().out
    assert out.count("===") == 6 and "ORDER_DISTURBED" in out


def test_refused_state_change_leaves_no_decision_record(run: Run) -> None:
    _reconciled(run)
    run.reconciler.decide("B", 1, Decision.HOLD, SUPERVISOR, role=SUPERVISOR_ROLE, reason="wait")

    with pytest.raises(IllegalTransitionError):
        run.reconciler.decide("B", 1, Decision.HOLD, SUPERVISOR, role=SUPERVISOR_ROLE)
    assert run.conn.execute("SELECT COUNT(*) FROM decision").fetchone()[0] == 1


def test_no_envelope_can_be_opened_after_dispatch(run: Run) -> None:
    s1_clean(run)

    with pytest.raises(StationError, match="dispatched"):
        run.station.open_suspect("S1", 1, ASSISTANT)


def test_every_mailed_entry_resolves_to_its_capture(run: Run) -> None:
    s2_double_insertion_recovered(run)

    rows = run.conn.execute("SELECT capture_id FROM mailed_log WHERE batch_id = 'S2'").fetchall()
    assert len(rows) == 30 and all(r["capture_id"] is not None for r in rows)


def test_s2_on_recorded_readings_opens_the_named_envelope_first() -> None:
    from sealcheck.adapters.engines import APPROVED_ENGINES, RecordedReader, ResponseStore
    from sealcheck.main import EVALSET_DIR, RESPONSES_DIR
    from sealcheck.models import EngineConfig
    from sealcheck.scenarios import crop_reader

    reader = crop_reader(
        RecordedReader(ResponseStore(RESPONSES_DIR), EngineConfig.OCR_THEN_LLM), EVALSET_DIR
    )
    with Run(reader=reader, approved=APPROVED_ENGINES) as run:
        facts = s2_double_insertion_recovered(run)
        opened = [line for line in run.lines if line.startswith("[assistant] opening")]

    assert opened == ["[assistant] opening capture 18, named in the gap message"]
    assert facts["dispatched"]
