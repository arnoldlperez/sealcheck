"""Item Ledger (C5): one status per item, every change audited, illegal changes refused."""

from __future__ import annotations

import sqlite3

import pytest

from sealcheck.adapters.audit import AuditTrail
from sealcheck.adapters.ledger import ItemLedger, ItemNotFoundError, item_ref
from sealcheck.errors import IllegalTransitionError
from sealcheck.models import ExceptionType, ItemStatus
from tests.conftest import ASSISTANT, RULES, insert_batch, insert_capture


@pytest.fixture
def item_id(conn: sqlite3.Connection, ledger: ItemLedger) -> int:
    insert_batch(conn)
    return ledger.open_item(insert_capture(conn), RULES)


def _raise_no_match(ledger: ItemLedger, item_id: int) -> None:
    ledger.transition(item_id, ItemStatus.EXCEPTION, RULES, failed_rule=ExceptionType.NO_MATCH)


def test_new_item_is_a_candidate_and_its_creation_is_audited(
    ledger: ItemLedger, audit: AuditTrail, item_id: int
) -> None:
    assert ledger.get(item_id).status is ItemStatus.CANDIDATE
    [event] = audit.events_for(item_ref(item_id))
    assert (event.from_state, event.to_state, event.actor) == (None, "candidate", RULES)


def test_rules_validate_an_item_and_record_the_rules_version(
    ledger: ItemLedger, item_id: int
) -> None:
    item = ledger.transition(item_id, ItemStatus.VALIDATED, RULES, matched_entry="A-001")

    assert (item.status, item.matched_entry, item.decided_by) == (
        ItemStatus.VALIDATED,
        "A-001",
        RULES,
    )


def test_illegal_transition_changes_neither_the_item_nor_the_audit_trail(
    ledger: ItemLedger, audit: AuditTrail, item_id: int
) -> None:
    with pytest.raises(IllegalTransitionError):
        ledger.transition(item_id, ItemStatus.CORRECTED, ASSISTANT, matched_entry="A-001")

    assert ledger.get(item_id).status is ItemStatus.CANDIDATE
    assert len(audit.events_for(item_ref(item_id))) == 1


def test_validated_item_must_name_its_match(ledger: ItemLedger, item_id: int) -> None:
    with pytest.raises(IllegalTransitionError, match="matched entry"):
        ledger.transition(item_id, ItemStatus.VALIDATED, RULES)


def test_exception_must_name_its_rule(ledger: ItemLedger, item_id: int) -> None:
    with pytest.raises(IllegalTransitionError, match="rule"):
        ledger.transition(item_id, ItemStatus.EXCEPTION, RULES)


def test_correction_records_each_field_and_keeps_the_failed_rule(
    ledger: ItemLedger, item_id: int
) -> None:
    _raise_no_match(ledger, item_id)

    item = ledger.correct(
        item_id,
        ASSISTANT,
        {"zip5": ("33602", "33620"), "street": ("4202 E Fowlr Ave", "4202 E Fowler Ave")},
        matched_entry="A-001",
    )

    assert (item.status, item.failed_rule, item.decided_by) == (
        ItemStatus.CORRECTED,
        ExceptionType.NO_MATCH,
        ASSISTANT,
    )
    fixes = {
        (c.field, c.original_value, c.corrected_value, c.user) for c in ledger.corrections(item_id)
    }
    assert fixes == {
        ("zip5", "33602", "33620", "assistant.demo"),
        ("street", "4202 E Fowlr Ave", "4202 E Fowler Ave", "assistant.demo"),
    }


def test_rules_cannot_correct_an_item(ledger: ItemLedger, item_id: int) -> None:
    _raise_no_match(ledger, item_id)

    with pytest.raises(IllegalTransitionError, match="named person"):
        ledger.correct(item_id, RULES, {"zip5": ("1", "2")}, matched_entry="A-001")


def test_correction_of_an_unknown_field_is_refused(ledger: ItemLedger, item_id: int) -> None:
    _raise_no_match(ledger, item_id)

    with pytest.raises(IllegalTransitionError, match="corrections must change"):
        ledger.correct(item_id, ASSISTANT, {"decision": ("x", "y")}, matched_entry="A-001")


def test_corrections_cannot_be_overwritten(
    conn: sqlite3.Connection, ledger: ItemLedger, item_id: int
) -> None:
    _raise_no_match(ledger, item_id)
    ledger.correct(item_id, ASSISTANT, {"zip5": ("33602", "33620")}, matched_entry="A-001")

    with pytest.raises(sqlite3.DatabaseError, match="append-only"), conn:
        conn.execute("UPDATE correction SET corrected_value = '00000'")


def test_superseded_item_keeps_its_match_and_is_terminal(ledger: ItemLedger, item_id: int) -> None:
    ledger.transition(item_id, ItemStatus.VALIDATED, RULES, matched_entry="A-001")

    item = ledger.transition(item_id, ItemStatus.SUPERSEDED, ASSISTANT)

    assert (item.status, item.matched_entry) == (ItemStatus.SUPERSEDED, "A-001")
    with pytest.raises(IllegalTransitionError):
        ledger.transition(item_id, ItemStatus.VALIDATED, RULES, matched_entry="A-001")


def test_unknown_item_is_reported(ledger: ItemLedger) -> None:
    with pytest.raises(ItemNotFoundError):
        ledger.get(999)
