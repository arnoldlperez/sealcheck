"""Every status change is checked against Figures 3 and 4, and against who is making it."""

from __future__ import annotations

import itertools

import pytest

from sealcheck.core.transitions import require_batch_transition, require_item_transition
from sealcheck.errors import IllegalTransitionError
from sealcheck.models import BATCH_TRANSITIONS, ITEM_TRANSITIONS, BatchState, ItemStatus
from tests.conftest import RULES, SUPERVISOR


@pytest.mark.parametrize(("current", "target"), list(itertools.product(ItemStatus, ItemStatus)))
def test_person_may_make_exactly_the_item_transitions_in_figure_3(
    current: ItemStatus, target: ItemStatus
) -> None:
    if target in ITEM_TRANSITIONS[current]:
        require_item_transition(current, target, SUPERVISOR)
    else:
        with pytest.raises(IllegalTransitionError):
            require_item_transition(current, target, SUPERVISOR)


@pytest.mark.parametrize(("current", "target"), list(itertools.product(BatchState, BatchState)))
def test_person_may_make_exactly_the_batch_transitions_in_figure_4(
    current: BatchState, target: BatchState
) -> None:
    if target in BATCH_TRANSITIONS[current]:
        require_batch_transition(current, target, SUPERVISOR)
    else:
        with pytest.raises(IllegalTransitionError):
            require_batch_transition(current, target, SUPERVISOR)


@pytest.mark.parametrize("target", [ItemStatus.VALIDATED, ItemStatus.EXCEPTION])
def test_rules_may_validate_or_raise_an_exception(target: ItemStatus) -> None:
    require_item_transition(ItemStatus.CANDIDATE, target, RULES)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ItemStatus.EXCEPTION, ItemStatus.CORRECTED),
        (ItemStatus.VALIDATED, ItemStatus.SUPERSEDED),
        (ItemStatus.EXCEPTION, ItemStatus.SUPERSEDED),
    ],
)
def test_rules_cannot_correct_or_supersede(current: ItemStatus, target: ItemStatus) -> None:
    with pytest.raises(IllegalTransitionError, match="named person"):
        require_item_transition(current, target, RULES)


def test_rules_cannot_change_batch_state_even_when_figure_4_allows_it() -> None:
    with pytest.raises(IllegalTransitionError, match="named person"):
        require_batch_transition(BatchState.OPEN, BatchState.COMPLETION_DECLARED, RULES)
