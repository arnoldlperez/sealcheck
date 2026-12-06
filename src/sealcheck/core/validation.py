"""Validation rules R1-R5 (CP2, FR-06, report §7.3). Pure: candidate in, verdict out.

An item is validated only if every rule holds. A model's confidence plays no part beyond R1's
legibility floor for OCR.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sealcheck.core.normalize import match_key
from sealcheck.models import ExceptionType, ExpectedEntry

# R1 floor on Tesseract's 0-100 mean word confidence. Initial value from §7.3; the NFR-18
# evaluation reports how many items it sends to review.
OCR_CONFIDENCE_FLOOR = 80.0

EngineId = tuple[str, str, str]  # (engine, engine_version, prompt_version)


@dataclass(frozen=True)
class Candidate:
    """What one engine read from one crop (§7.4). `confidence` is set by OCR only."""

    engine: str
    engine_version: str
    prompt_version: str
    name: str
    street: str
    zip_code: str
    legible: bool
    confidence: float | None = None
    timed_out: bool = False  # the engine exceeded its NFR-12 time share

    @property
    def engine_id(self) -> EngineId:
        return (self.engine, self.engine_version, self.prompt_version)


@dataclass(frozen=True)
class Verdict:
    """Either the entry the candidate matched, or the first rule it failed."""

    entry: ExpectedEntry | None
    failed: ExceptionType | None

    @property
    def is_valid(self) -> bool:
        return self.failed is None


def validate(
    candidate: Candidate,
    entries: Sequence[ExpectedEntry],
    accounted_refs: Collection[str],
    approved_engines: Collection[EngineId],
    *,
    traceable: bool,
    confidence_floor: float = OCR_CONFIDENCE_FLOOR,
) -> Verdict:
    """Apply R1-R5 in order and return the first failure, or the matched entry.

    A reading that took longer than its engine's time share is an exception before any rule
    is applied (NFR-12): a late answer is never a pass.
    """
    if candidate.timed_out:
        return Verdict(None, ExceptionType.ENGINE_TIMEOUT)
    if not _is_legible(candidate, confidence_floor):
        return Verdict(None, ExceptionType.UNREADABLE)  # R1
    key = match_key(candidate.name, candidate.street, candidate.zip_code)
    matches = [e for e in entries if key is not None and match_key(e.name, e.street, e.zip5) == key]
    if not matches:
        return Verdict(None, ExceptionType.NO_MATCH)  # R2, zero entries
    if len(matches) > 1:
        return Verdict(None, ExceptionType.AMBIGUOUS)  # R2, more than one entry
    entry = matches[0]
    if entry.applicant_ref in accounted_refs:
        return Verdict(entry, ExceptionType.DUPLICATE)  # R3
    if candidate.engine_id not in approved_engines:
        return Verdict(entry, ExceptionType.UNAPPROVED_ENGINE)  # R4
    if not traceable:
        return Verdict(entry, ExceptionType.UNTRACEABLE)  # R5
    return Verdict(entry, None)


def _is_legible(candidate: Candidate, floor: float) -> bool:
    fields = (candidate.name, candidate.street, candidate.zip_code)
    if not all(f.strip() for f in fields):
        return False
    if candidate.confidence is not None:
        return candidate.confidence >= floor
    return candidate.legible
