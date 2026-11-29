"""Registering recipient lists as batches (C1, FR-01, FR-02, NFR-07)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.batches import BatchStore, batch_ref, list_ref
from sealcheck.core.intake import RecipientList, parse_header, parse_recipient_list
from sealcheck.errors import IllegalTransitionError, IntakeError
from sealcheck.models import BatchState
from tests.conftest import ADMISSIONS, ASSISTANT, RULES

ROWS = """seq,applicant_ref,name,street,city,state,zip
1,A-001,Ana Ortiz,4202 E Fowler Ave,Tampa,FL,33620
2,A-002,Ben Okafor,12 Bay St,Sarasota,FL,34236
3,A-003,Chen Wu,9 Palm Dr,Orlando,FL,32801
"""


def _list(csv_text: str = ROWS, version: int = 1) -> RecipientList:
    header = parse_header("B1", version, "2026-11-29T08:00:00+00:00", is_synthetic=True)
    return parse_recipient_list(header, csv_text)


def test_sequenced_list_registers_every_fr01_field(batches: BatchStore, audit: AuditTrail) -> None:
    batches.register_list(_list(), ADMISSIONS)

    batch = batches.get("B1")
    assert (batch.list_version, batch.release_ts, batch.expected_count) == (
        1,
        datetime(2026, 11, 29, 8, tzinfo=UTC),
        3,
    )
    assert (batch.state, batch.has_list, batch.has_sequence, batch.is_synthetic) == (
        BatchState.OPEN,
        True,
        True,
        True,
    )
    assert [e.seq for e in batches.expected_entries("B1")] == [1, 2, 3]
    assert [e.to_state for e in audit.events_for(batch_ref("B1"))] == ["open"]
    assert [e.to_state for e in audit.events_for(list_ref("B1"))] == ["v1"]


def test_sequence_less_list_registers_and_is_flagged(batches: BatchStore) -> None:
    sequence_less = "\n".join(line.split(",", 1)[1] for line in ROWS.splitlines())

    batch = batches.register_list(_list(sequence_less), ADMISSIONS)

    assert not batch.has_sequence
    assert {e.seq for e in batches.expected_entries("B1")} == {None}


def test_newer_list_supersedes_while_open_and_old_version_is_kept(
    batches: BatchStore, audit: AuditTrail
) -> None:
    batches.register_list(_list(), ADMISSIONS)
    two_rows = "\n".join(ROWS.splitlines()[:3])

    batch = batches.register_list(_list(two_rows, version=2), ADMISSIONS)

    assert (batch.list_version, batch.expected_count) == (2, 2)
    assert [e.applicant_ref for e in batches.expected_entries("B1")] == ["A-001", "A-002"]
    [_, second] = audit.events_for(list_ref("B1"))
    assert (second.from_state, second.to_state) == ("v1", "v2")


@pytest.mark.parametrize("version", [1, 2])
def test_same_or_older_list_version_is_refused(batches: BatchStore, version: int) -> None:
    batches.register_list(_list(version=2), ADMISSIONS)

    with pytest.raises(IntakeError, match="not newer"):
        batches.register_list(_list(version=version), ADMISSIONS)
    assert batches.get("B1").list_version == 2


def test_list_cannot_change_after_completion_is_declared(
    batches: BatchStore, audit: AuditTrail
) -> None:
    batches.register_list(_list(), ADMISSIONS)
    batches.set_state("B1", BatchState.COMPLETION_DECLARED, ASSISTANT)

    with pytest.raises(IntakeError, match="only while open"):
        batches.register_list(_list(version=2), ADMISSIONS)
    assert batches.get("B1").list_version == 1
    assert len(audit.events_for(list_ref("B1"))) == 1


def test_batch_without_a_list_is_unverified_with_its_reason(batches: BatchStore) -> None:
    batch = batches.open_without_list("B1", "Admissions list not sent", ASSISTANT)

    assert (batch.has_list, batch.verified, batch.unverified_reason) == (
        False,
        False,
        "Admissions list not sent",
    )
    assert batches.expected_entries("B1") == []


def test_batch_without_a_list_needs_a_reason(batches: BatchStore) -> None:
    with pytest.raises(IntakeError, match="stated reason"):
        batches.open_without_list("B1", "  ", ASSISTANT)


def test_list_arriving_later_clears_the_unverified_reason(batches: BatchStore) -> None:
    batches.open_without_list("B1", "Admissions list not sent", ASSISTANT)

    batch = batches.register_list(_list(), ADMISSIONS)

    assert (batch.has_list, batch.unverified_reason, batch.expected_count) == (True, None, 3)


def test_batch_cannot_be_opened_twice_without_a_list(batches: BatchStore) -> None:
    batches.open_without_list("B1", "list late", ASSISTANT)

    with pytest.raises(IntakeError, match="already exists"):
        batches.open_without_list("B1", "list late", ASSISTANT)


def test_rules_cannot_register_a_batch(batches: BatchStore) -> None:
    with pytest.raises(IllegalTransitionError, match="named person"):
        batches.register_list(_list(), RULES)
