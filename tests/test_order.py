"""Sequence gaps and disturbed stack order (FR-19, CH-10), including the k/w boundaries."""

from __future__ import annotations

from sealcheck.core.order import Direction, OrderState, Placement, analyze_order


def _run(
    seqs: list[int | None], expected: int = 30, recovery: dict[int, int] | None = None
) -> OrderState:
    """Captures numbered from 1 in the order given; `recovery` maps extra seqs to append."""
    placements = [Placement(i, s) for i, s in enumerate(seqs, start=1)]
    for offset, seq in enumerate((recovery or {}).values(), start=len(seqs) + 1):
        placements.append(Placement(offset, seq, is_recovery=True))
    return analyze_order(placements, range(1, expected + 1))


def test_in_order_stack_has_no_gaps_and_is_in_order_throughout() -> None:
    state = _run([1, 2, 3, 4, 5], expected=5)

    assert (state.direction, state.open_gaps, state.disturbed_at, state.last_in_order) == (
        Direction.ASCENDING,
        [],
        None,
        5,
    )


def test_double_insertion_raises_a_gap_naming_the_two_neighbors() -> None:
    state = _run([*range(1, 19), 20])  # letter 19 hidden inside capture 18's envelope

    [gap] = state.open_gaps
    assert (gap.seq, gap.raised_at, gap.suspects) == (19, 19, (18, 19))


def test_slipped_sheet_within_tolerance_closes_its_own_gap() -> None:
    state = _run([1, 2, 3, 5, 4, 6], expected=6)

    assert state.open_gaps == [] and state.gaps[4].closed_by == 5
    assert (state.late, state.disturbed_at) == ([(5, 1)], None)


def test_two_late_captures_are_tolerated_and_the_third_disturbs_order() -> None:
    tolerated = _run([1, 2, 3, 5, 4, 7, 6, 8])
    disturbed = _run([1, 2, 3, 5, 4, 7, 6, 9, 8])

    assert (len(tolerated.late), tolerated.disturbed_at) == (2, None)
    assert disturbed.disturbed_at == 9
    assert "late capture number 3" in (disturbed.disturbed_reason or "")


def test_displacement_three_is_tolerated_and_four_disturbs_order() -> None:
    assert _run([1, 2, 3, 4, 8, 5]).disturbed_at is None
    assert _run([1, 2, 3, 4, 9, 5]).disturbed_at == 6


def test_unfixable_direction_disturbs_order_at_the_third_capture() -> None:
    state = _run([1, 3, 2])

    assert (state.direction_undetermined, state.disturbed_at) == (True, 3)


def test_descending_stack_is_judged_in_its_own_direction() -> None:
    state = _run([10, 9, 8, 6, 5], expected=10)

    assert state.direction is Direction.DESCENDING
    assert [(g.seq, g.suspects) for g in state.open_gaps] == [(7, (3, 4))]


def test_direction_is_pending_until_three_captures() -> None:
    state = _run([1, 3])

    assert (state.direction, state.gaps) == (None, {})


def test_recovered_letters_close_the_gap_and_are_not_counted_late() -> None:
    first_recovery = _run([*range(1, 19), 20, 21], recovery={1: 18, 2: 19})
    second_recovery = _run([*range(1, 19), 20, 21, 23, 24], recovery={1: 18, 2: 19, 3: 21, 4: 22})

    assert first_recovery.open_gaps == [] and first_recovery.late == []
    assert second_recovery.disturbed_at is None and second_recovery.late == []


def test_after_disturbance_gaps_name_the_applicant_but_no_neighbors() -> None:
    state = _run([1, 2, 3, 4, 9, 5, 6, 7, 8, 11])

    assert state.disturbed_at == 6
    assert state.gaps[10].suspects == ()


def test_last_in_order_point_is_the_last_gap_free_capture_before_the_first_late_one() -> None:
    # 1-4 in order; 6 opens gap 5 at capture 5; capture 6 (seq 5) is the first late one.
    state = _run([1, 2, 3, 4, 6, 5, 9, 7, 8, 10])

    assert state.last_in_order == 4


def test_gap_suspects_span_back_over_an_exception_to_the_last_validated_capture() -> None:
    # Letter 19 hides in capture 18; letter 20 at capture 19 is an exception (no sequence),
    # so the gap fires at capture 20 and must still name capture 18 (CH-15).
    state = _run([*range(1, 19), None, 21])

    assert state.gaps[19].suspects == (18, 19, 20)
