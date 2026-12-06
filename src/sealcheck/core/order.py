"""Sequence gaps and disturbed stack order (FR-19, CH-10, report §7.3).

`analyze_order` recomputes the whole picture from the batch's captures, in capture order, every
time it is called. Keeping no hidden running state makes each rule a pure function of the
history, so the station shows exactly what the reconciliation will later use.

Until three validated captures fix the stack direction, no gap or late capture is judged; once
the direction is fixed, the earlier captures are judged retroactively.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import pairwise

SLIP_LIMIT = 2  # k: late captures tolerated per batch
SLIP_WINDOW = 3  # w: largest displacement tolerated for one late capture
DIRECTION_SAMPLE = 3  # validated captures that fix the direction


class Direction(StrEnum):
    ASCENDING = "ascending"
    DESCENDING = "descending"


@dataclass(frozen=True)
class Placement:
    """One capture as the order check sees it. `seq` is None while the item has no match."""

    capture_no: int
    seq: int | None
    is_recovery: bool = False


@dataclass
class Gap:
    """A skipped print-sequence number (FR-19). No suspects once order is disturbed."""

    seq: int
    raised_at: int
    suspects: tuple[int, ...]
    closed_by: int | None = None

    @property
    def is_open(self) -> bool:
        return self.closed_by is None


@dataclass
class OrderState:
    """Everything the order check concluded from the captures so far."""

    direction: Direction | None = None
    direction_undetermined: bool = False
    late: list[tuple[int, int]] = field(default_factory=list)  # (capture_no, displacement)
    disturbed_at: int | None = None
    disturbed_reason: str | None = None
    last_in_order: int | None = None  # None means the start of the batch
    gaps: dict[int, Gap] = field(default_factory=dict)

    @property
    def open_gaps(self) -> list[Gap]:
        return [g for g in self.gaps.values() if g.is_open]


def analyze_order(
    placements: Sequence[Placement],
    expected_seqs: Collection[int],
    *,
    slip_limit: int = SLIP_LIMIT,
    slip_window: int = SLIP_WINDOW,
) -> OrderState:
    """Judge gaps, late captures, and ORDER_DISTURBED from the captures in capture order."""
    state = OrderState()
    ordered = [p for p in placements if p.seq is not None and not p.is_recovery]
    sample = [p.seq for p in ordered[:DIRECTION_SAMPLE] if p.seq is not None]
    if len(sample) < DIRECTION_SAMPLE:
        return state  # direction pending: nothing can be judged yet
    if all(a < b for a, b in pairwise(sample)):
        state.direction = Direction.ASCENDING
    elif all(a > b for a, b in pairwise(sample)):
        state.direction = Direction.DESCENDING
    else:
        state.direction_undetermined = True
        state.disturbed_at = ordered[DIRECTION_SAMPLE - 1].capture_no
        state.disturbed_reason = "the stack direction could not be fixed"
        return state

    sign = 1 if state.direction is Direction.ASCENDING else -1
    accounted: set[int] = set()
    furthest: int | None = None  # h, in direction terms
    # Captures since (and including) the last validated one: the envelopes a skipped letter
    # can hide in, including any exception items between the two neighbors (CH-15).
    since_validated: list[int] = []

    for placement in placements:
        if placement.seq is not None:
            accounted.add(placement.seq)
            gap = state.gaps.get(placement.seq)
            if gap is not None and gap.is_open:
                gap.closed_by = placement.capture_no
            if not placement.is_recovery:
                position = sign * placement.seq
                if furthest is not None and position < furthest:
                    _record_late(
                        state, placement.capture_no, furthest - position, slip_limit, slip_window
                    )
                else:
                    window = (*since_validated, placement.capture_no)
                    _raise_gaps(state, placement, window, furthest, sign, expected_seqs, accounted)
                    furthest = position
                since_validated = [placement.capture_no]
        elif not placement.is_recovery:
            since_validated.append(placement.capture_no)  # an exception item, no sequence yet
        if not state.late and not state.open_gaps:
            state.last_in_order = placement.capture_no
    return state


def _record_late(
    state: OrderState, capture_no: int, displacement: int, slip_limit: int, slip_window: int
) -> None:
    state.late.append((capture_no, displacement))
    if state.disturbed_at is not None:
        return
    if len(state.late) > slip_limit:
        state.disturbed_at = capture_no
        state.disturbed_reason = f"late capture number {len(state.late)} (tolerance {slip_limit})"
    elif displacement > slip_window:
        state.disturbed_at = capture_no
        state.disturbed_reason = f"displacement {displacement} (tolerance {slip_window})"


def _raise_gaps(
    state: OrderState,
    placement: Placement,
    window: tuple[int, ...],
    furthest: int | None,
    sign: int,
    expected_seqs: Collection[int],
    accounted: set[int],
) -> None:
    assert placement.seq is not None  # noqa: S101 - caller checked
    position = sign * placement.seq
    suspects: tuple[int, ...] = ()
    if state.disturbed_at is None:
        suspects = window
    skipped = sorted(
        (s for s in expected_seqs if s not in accounted and s not in state.gaps),
        key=lambda s: sign * s,
    )
    for seq in skipped:
        if (furthest is None or sign * seq > furthest) and sign * seq < position:
            state.gaps[seq] = Gap(seq=seq, raised_at=placement.capture_no, suspects=suspects)
