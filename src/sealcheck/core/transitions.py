"""Checks every status change against Figures 3 and 4 before anything is written.

Pure functions: they take states and an actor and either return or raise. The ledger and
batch store call them inside the same transaction that records the change.
"""

from __future__ import annotations

from sealcheck.errors import IllegalTransitionError
from sealcheck.models import (
    BATCH_TRANSITIONS,
    ITEM_TRANSITIONS,
    Actor,
    BatchState,
    ItemStatus,
)

# Only these item transitions may be made by the rule set alone (deviation D1, Figure 3).
# Everything else (a correction, a supersede after opening an envelope) needs a person.
AUTOMATIC_ITEM_TRANSITIONS: frozenset[tuple[ItemStatus, ItemStatus]] = frozenset(
    {
        (ItemStatus.CANDIDATE, ItemStatus.VALIDATED),
        (ItemStatus.CANDIDATE, ItemStatus.EXCEPTION),
    }
)


def require_item_transition(current: ItemStatus, target: ItemStatus, actor: Actor) -> None:
    """Raise IllegalTransitionError unless Figure 3 allows `current` -> `target` for `actor`."""
    if target not in ITEM_TRANSITIONS[current]:
        raise IllegalTransitionError(f"item cannot move from {current} to {target}")
    if not actor.is_human and (current, target) not in AUTOMATIC_ITEM_TRANSITIONS:
        raise IllegalTransitionError(
            f"item {current} -> {target} needs a named person, not {actor}"
        )


def require_batch_transition(current: BatchState, target: BatchState, actor: Actor) -> None:
    """Raise IllegalTransitionError unless Figure 4 allows the change and a person makes it.

    NFR-20: every batch-status transition carries a named human actor.
    """
    if target not in BATCH_TRANSITIONS[current]:
        raise IllegalTransitionError(f"batch cannot move from {current} to {target}")
    if not actor.is_human:
        raise IllegalTransitionError(f"batch {current} -> {target} needs a named person")
