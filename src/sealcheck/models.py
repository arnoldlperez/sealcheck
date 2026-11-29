"""Shared enums and the allowed status transitions (report §7.4, Figures 3 and 4).

The transition tables are the single source of truth: the Item Ledger (C5) and the batch
service refuse any change not listed here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ActorKind(StrEnum):
    """Who made a change (NFR-20): a named person, or the rule set that made it automatically."""

    USER = "user"
    RULES = "rules"


@dataclass(frozen=True)
class Actor:
    """The actor recorded on every audit event. `name` is a user name or a rules version."""

    kind: ActorKind
    name: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("an actor needs a non-empty name or rules version")

    @classmethod
    def user(cls, name: str) -> Actor:
        """A named person (assistant, supervisor, or Admissions staff)."""
        return cls(ActorKind.USER, name)

    @classmethod
    def rules(cls, version: str) -> Actor:
        """The rule set that made an automatic item transition (deviation D1)."""
        return cls(ActorKind.RULES, version)

    @property
    def is_human(self) -> bool:
        """True when a named person, not the rule set, made the change."""
        return self.kind is ActorKind.USER

    def __str__(self) -> str:
        return f"{self.kind}:{self.name}"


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


@dataclass(frozen=True)
class AuditEvent:
    """One append-only audit record (C10, §7.4)."""

    event_id: int
    object_ref: str
    from_state: str | None
    to_state: str
    actor: Actor
    ts: datetime


@dataclass(frozen=True)
class Item:
    """An item's current ledger row (C5, §7.4). Exactly one status at a time (NFR-08)."""

    item_id: int
    capture_id: int
    status: ItemStatus
    matched_entry: str | None
    failed_rule: ExceptionType | None
    decided_by: Actor


@dataclass(frozen=True)
class Correction:
    """A human correction to one extracted field (NFR-09). Never overwritten."""

    item_id: int
    user: str
    field: str
    original_value: str
    corrected_value: str
    ts: datetime


@dataclass(frozen=True)
class ExpectedEntry:
    """One recipient on an expected list (I1, §7.4). `seq` is None on a sequence-less list."""

    seq: int | None
    applicant_ref: str
    name: str
    street: str
    city: str
    state: str
    zip5: str


@dataclass(frozen=True)
class Batch:
    """A batch's registration fields (FR-01, FR-02). Order-check fields arrive with C6."""

    batch_id: str
    list_version: int | None
    release_ts: datetime | None
    expected_count: int
    has_list: bool
    has_sequence: bool
    is_synthetic: bool
    state: BatchState
    verified: bool
    unverified_reason: str | None
