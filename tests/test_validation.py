"""Normalization N() and rules R1-R5 (report §7.3)."""

from __future__ import annotations

import pytest

from sealcheck.core.normalize import match_key, normalize_text, street_number, zip5
from sealcheck.core.validation import Candidate, validate
from sealcheck.models import ExceptionType, ExpectedEntry

ANA = ExpectedEntry(1, "A-001", "Ana Ortiz", "4202 E Fowler Ave", "Tampa", "FL", "33620")
BEN = ExpectedEntry(2, "A-002", "Ben Okafor", "12 Bay St", "Sarasota", "FL", "34236")
APPROVED = {("tesseract", "5.4.0", "-")}


def _read(
    name: str = "Ana Ortiz",
    street: str = "4202 E Fowler Ave",
    zip_code: str = "33620",
    *,
    confidence: float | None = 95.0,
    engine: str = "tesseract",
) -> Candidate:
    return Candidate(
        engine, "5.4.0", "-", name, street, zip_code, legible=True, confidence=confidence
    )


def test_normalization_strips_case_accents_punctuation_and_abbreviates() -> None:
    assert normalize_text("  José  O'Neil-Smith ") == "JOSE O NEIL SMITH"
    assert normalize_text("4202 East Fowler Avenue") == "4202 E FOWLER AVE"
    assert street_number("4202-B E Fowler Ave") == "4202"
    assert zip5("33620-1234") == "33620"
    assert zip5("3362") is None
    assert match_key("Ana Ortiz", "Fowler Ave", "33620") is None


def test_clean_read_validates_against_its_entry() -> None:
    verdict = validate(
        _read(street="4202 East Fowler Avenue"), [ANA, BEN], set(), APPROVED, traceable=True
    )

    assert verdict.is_valid and verdict.entry == ANA


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        (_read(name=" "), ExceptionType.UNREADABLE),
        (_read(confidence=79.9), ExceptionType.UNREADABLE),
        (_read(zip_code="33612"), ExceptionType.NO_MATCH),
        (_read(engine="unknown-engine"), ExceptionType.UNAPPROVED_ENGINE),
    ],
)
def test_each_failed_rule_is_named(candidate: Candidate, expected: ExceptionType) -> None:
    verdict = validate(
        candidate, [ANA, BEN], set(), APPROVED | {("unknown", "", "")}, traceable=True
    )

    assert verdict.failed is expected


def test_llm_read_is_judged_by_its_legibility_flag_not_a_confidence() -> None:
    illegible = Candidate(
        "gemini", "v", "p1", "Ana Ortiz", "4202 E Fowler Ave", "33620", legible=False
    )

    assert validate(illegible, [ANA], set(), {("gemini", "v", "p1")}, traceable=True).failed is (
        ExceptionType.UNREADABLE
    )


def test_two_entries_with_the_same_key_are_ambiguous() -> None:
    twin = ExpectedEntry(3, "A-003", "Ana Ortiz", "4202 E Fowler Ave", "Tampa", "FL", "33620")

    assert validate(_read(), [ANA, twin], set(), APPROVED, traceable=True).failed is (
        ExceptionType.AMBIGUOUS
    )


def test_entry_already_accounted_for_is_a_duplicate() -> None:
    assert validate(_read(), [ANA], {"A-001"}, APPROVED, traceable=True).failed is (
        ExceptionType.DUPLICATE
    )


def test_candidate_without_a_stored_crop_is_untraceable() -> None:
    assert validate(_read(), [ANA], set(), APPROVED, traceable=False).failed is (
        ExceptionType.UNTRACEABLE
    )


def test_timed_out_reading_is_an_exception_even_if_it_would_match() -> None:
    late = Candidate(
        "tesseract",
        "5.4.0",
        "-",
        "Ana Ortiz",
        "4202 E Fowler Ave",
        "33620",
        legible=True,
        confidence=99.0,
        timed_out=True,
    )

    assert (
        validate(late, [ANA], set(), APPROVED, traceable=True).failed
        is ExceptionType.ENGINE_TIMEOUT
    )
