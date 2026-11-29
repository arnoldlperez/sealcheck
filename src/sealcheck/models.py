"""Shared enums and the allowed status transitions (report §7.4, Figures 3 and 4).

The transition tables are the single source of truth: the Item Ledger (C5) and the batch
service refuse any change not listed here.
"""

from __future__ import annotations

from enum import StrEnum


class EngineConfig(StrEnum):
    """Extraction configurations compared under NFR-18."""

    OCR = "ocr"
    LLM = "llm"
    OCR_THEN_LLM = "ocr_then_llm"


class ItemStatus(StrEnum):
    """Item states (Figure 3)."""

    CANDIDATE = "candidate"
    VALIDATED = "validated"
    EXCEPTION = "exception"
    CORRECTED = "corrected"
    SUPERSEDED = "superseded"


class BatchState(StrEnum):
    """Batch states (Figure 4)."""

    OPEN = "open"
    COMPLETION_DECLARED = "completion_declared"
    RECONCILED = "reconciled"
    HELD = "held"
    DISPATCHED = "dispatched"
    DISPATCHED_WITH_OVERRIDE = "dispatched_with_override"


class ExceptionType(StrEnum):
    """Named exceptions (report §7.3 rules R1-R5 and §7.6)."""

    UNREADABLE = "UNREADABLE"  # R1
    NO_MATCH = "NO_MATCH"  # R2, zero entries
    AMBIGUOUS = "AMBIGUOUS"  # R2, more than one entry
    DUPLICATE = "DUPLICATE"  # R3
    UNAPPROVED_ENGINE = "UNAPPROVED_ENGINE"  # R4
    UNTRACEABLE = "UNTRACEABLE"  # R5
    ENGINE_TIMEOUT = "ENGINE_TIMEOUT"
    SEQUENCE_GAP = "SEQUENCE_GAP"  # FR-19
    ORDER_DISTURBED = "ORDER_DISTURBED"  # Final Project: disturbed stack order


ITEM_TRANSITIONS: dict[ItemStatus, frozenset[ItemStatus]] = {
    ItemStatus.CANDIDATE: frozenset({ItemStatus.VALIDATED, ItemStatus.EXCEPTION}),
    ItemStatus.EXCEPTION: frozenset({ItemStatus.CORRECTED, ItemStatus.SUPERSEDED}),
    ItemStatus.VALIDATED: frozenset({ItemStatus.SUPERSEDED}),
    ItemStatus.CORRECTED: frozenset({ItemStatus.CORRECTED, ItemStatus.SUPERSEDED}),
    ItemStatus.SUPERSEDED: frozenset(),
}

BATCH_TRANSITIONS: dict[BatchState, frozenset[BatchState]] = {
    BatchState.OPEN: frozenset({BatchState.COMPLETION_DECLARED}),
    BatchState.COMPLETION_DECLARED: frozenset({BatchState.RECONCILED}),
    BatchState.RECONCILED: frozenset(
        {
            BatchState.RECONCILED,
            BatchState.HELD,
            BatchState.DISPATCHED,
            BatchState.DISPATCHED_WITH_OVERRIDE,
        }
    ),
    BatchState.HELD: frozenset({BatchState.RECONCILED, BatchState.DISPATCHED_WITH_OVERRIDE}),
    BatchState.DISPATCHED: frozenset(),
    BatchState.DISPATCHED_WITH_OVERRIDE: frozenset({BatchState.DISPATCHED_WITH_OVERRIDE}),
}
