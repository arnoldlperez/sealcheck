"""The transition tables match Figures 3 and 4 of the report."""

import pytest

from sealcheck.models import (
    BATCH_TRANSITIONS,
    ITEM_TRANSITIONS,
    Actor,
    BatchState,
    ItemStatus,
)


def test_every_state_has_a_transition_entry() -> None:
    assert set(ITEM_TRANSITIONS) == set(ItemStatus)
    assert set(BATCH_TRANSITIONS) == set(BatchState)


def test_superseded_and_dispatched_are_terminal() -> None:
    assert ITEM_TRANSITIONS[ItemStatus.SUPERSEDED] == frozenset()
    assert BATCH_TRANSITIONS[BatchState.DISPATCHED] == frozenset()


def test_validated_item_can_only_be_superseded() -> None:
    # Opening a suspect envelope supersedes even a validated item (FR-17).
    assert ITEM_TRANSITIONS[ItemStatus.VALIDATED] == {ItemStatus.SUPERSEDED}


def test_held_batch_cannot_dispatch_without_override() -> None:
    assert BatchState.DISPATCHED not in BATCH_TRANSITIONS[BatchState.HELD]


def test_actor_needs_a_name() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        Actor.user("  ")
