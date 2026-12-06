"""Suspect sets (FR-18), the envelope locator (FR-21), and the dispatch gate (CP3)."""

from __future__ import annotations

from dataclasses import replace

from sealcheck.core.gate import GateFacts, unmet_conditions
from sealcheck.core.locator import BUNDLE_SIZE, TrayEnvelope, due_for_banding, locate
from sealcheck.core.order import Placement, analyze_order
from sealcheck.core.suspects import SuspectCase, SuspectSet, suspects_for
from sealcheck.models import ExpectedEntry


def _entry(seq: int) -> ExpectedEntry:
    return ExpectedEntry(
        seq, f"A-{seq:03}", f"Person {seq}", f"{seq} Main St", "Tampa", "FL", "33620"
    )


def _suspects(
    seqs: list[int], missing: int, *, has_sequence: bool = True, sealed: set[int] | None = None
) -> SuspectSet:
    placements = [Placement(i, s) for i, s in enumerate(seqs, start=1)]
    order = analyze_order(placements, range(1, max(seqs) + 2))
    in_tray = sealed if sealed is not None else {p.capture_no for p in placements}
    [result] = suspects_for(
        [_entry(missing)], placements, order, has_sequence=has_sequence, sealed=in_tray
    )
    return result


def test_in_order_stack_names_the_two_neighbors() -> None:
    result = _suspects([*range(1, 19), 20, 21], missing=19)

    assert (result.case, result.captures) == (SuspectCase.NEIGHBORS, (18, 19))


def test_letter_missing_from_the_end_points_at_the_last_envelope() -> None:
    result = _suspects([1, 2, 3, 4], missing=5)

    assert result.captures == (4,)


def test_sequence_less_list_makes_every_envelope_a_suspect() -> None:
    result = _suspects([1, 2, 3, 5], missing=4, has_sequence=False)

    assert (result.case, result.captures) == (SuspectCase.WHOLE_BATCH, (1, 2, 3, 4))


def test_disturbed_order_names_every_envelope_from_the_last_in_order_point() -> None:
    result = _suspects([1, 2, 3, 4, 9, 5, 6, 8, 10], missing=7)

    assert result.case is SuspectCase.FROM_LAST_IN_ORDER
    assert result.captures == (4, 5, 6, 7, 8, 9)


def test_opened_envelopes_are_not_suspects() -> None:
    result = _suspects([*range(1, 19), 20, 21], missing=19, sealed={*range(1, 18), 19, 20})

    assert result.captures == (19,)


def _tray(n: int, banded_bundles: int) -> list[TrayEnvelope]:
    return [
        TrayEnvelope(
            c, (c - 1) // BUNDLE_SIZE + 1 if (c - 1) // BUNDLE_SIZE < banded_bundles else None
        )
        for c in range(1, n + 1)
    ]


def test_location_matches_the_formula_when_nothing_was_removed() -> None:
    assert locate(57, _tray(75, banded_bundles=3)).describe() == "bundle 3, envelope 7"


def test_location_stays_right_after_an_envelope_is_set_aside() -> None:
    tray = _tray(75, banded_bundles=3)
    tray[51] = replace(tray[51], set_aside=True)  # capture 52

    assert locate(57, tray).describe() == "bundle 3, envelope 6"
    assert locate(52, tray).describe() == "set-aside tray"


def test_unbanded_envelopes_are_located_in_the_open_bundle() -> None:
    assert locate(30, _tray(30, banded_bundles=1)).describe() == "unbanded envelopes, envelope 5"


def test_banding_is_prompted_at_twenty_five_envelopes() -> None:
    assert due_for_banding(_tray(24, banded_bundles=0)) == []
    assert due_for_banding(_tray(25, banded_bundles=0)) == list(range(1, 26))


CLEAN = GateFacts(True, True, 0, 0, 0, True)


def test_gate_passes_a_clean_reconciled_batch() -> None:
    assert unmet_conditions(CLEAN) == []


def test_gate_names_every_unmet_condition() -> None:
    blocked = GateFacts(False, False, 1, 2, 3, False)

    assert len(unmet_conditions(blocked)) == 6
    assert "2 suspect envelope(s) unopened" in unmet_conditions(blocked)
