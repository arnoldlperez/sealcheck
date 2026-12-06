"""Suspect envelopes for each outstanding recipient at reconciliation (FR-18, CH-11, §7.3).

The first case that holds decides the set, and the case is recorded so the supervisor sees
why a set is large.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sealcheck.core.order import Direction, OrderState, Placement
from sealcheck.models import ExpectedEntry


class SuspectCase(StrEnum):
    WHOLE_BATCH = "whole_batch"  # case 1: no sequence numbers, or no direction
    FROM_LAST_IN_ORDER = "from_last_in_order"  # case 2: ORDER_DISTURBED
    NEIGHBORS = "neighbors"  # case 3: stack in order


@dataclass(frozen=True)
class SuspectSet:
    applicant_ref: str
    case: SuspectCase
    captures: tuple[int, ...]


def suspects_for(
    outstanding: Sequence[ExpectedEntry],
    placements: Sequence[Placement],
    order: OrderState,
    *,
    has_sequence: bool,
    sealed: Collection[int],
) -> list[SuspectSet]:
    """One suspect set per outstanding entry. `sealed` are captures still in an envelope."""
    in_tray = sorted(sealed)
    return [_one(entry, placements, order, has_sequence, in_tray) for entry in outstanding]


def _one(
    entry: ExpectedEntry,
    placements: Sequence[Placement],
    order: OrderState,
    has_sequence: bool,
    in_tray: list[int],
) -> SuspectSet:
    ref = entry.applicant_ref
    if not has_sequence or entry.seq is None or order.direction is None:
        return SuspectSet(ref, SuspectCase.WHOLE_BATCH, tuple(in_tray))
    if order.disturbed_at is not None:
        start = order.last_in_order or 0
        return SuspectSet(
            ref, SuspectCase.FROM_LAST_IN_ORDER, tuple(c for c in in_tray if c >= start)
        )
    sign = 1 if order.direction is Direction.ASCENDING else -1
    target = sign * entry.seq
    validated = [p for p in placements if p.seq is not None and not p.is_recovery]
    before = [p for p in validated if sign * (p.seq or 0) < target]
    after = [p for p in validated if sign * (p.seq or 0) > target]
    low = max(before, key=lambda p: sign * (p.seq or 0)).capture_no if before else None
    high = min(after, key=lambda p: sign * (p.seq or 0)).capture_no if after else None
    # A missing letter at either end of the stack has a neighbor on one side only, so the
    # range runs from that neighbor to the end of the tray on the open side.
    first, last = (in_tray[0], in_tray[-1]) if in_tray else (0, 0)
    bounds = [c for c in (low, high) if c is not None]
    lo = (
        min(bounds) if low is not None and high is not None else (low if low is not None else first)
    )
    hi = (
        max(bounds)
        if low is not None and high is not None
        else (high if high is not None else last)
    )
    return SuspectSet(ref, SuspectCase.NEIGHBORS, tuple(c for c in in_tray if lo <= c <= hi))
