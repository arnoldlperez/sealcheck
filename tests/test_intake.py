"""Parsing and validating the I1 recipient list (C1). Pure: no database."""

from __future__ import annotations

import pytest

from sealcheck.core import intake
from sealcheck.core.intake import ListHeader, parse_header, parse_recipient_list
from sealcheck.errors import IntakeError
from sealcheck.models import ExpectedEntry

HEADER = parse_header("B-2026-11-29", 1, "2026-11-29T08:00:00-05:00", is_synthetic=True)

SEQUENCED = """﻿seq,applicant_ref,name,street,city,state,zip
1,A-001,Ana Ortiz,4202 E Fowler Ave,Tampa,fl,33620-1234
2,A-002,Ben Okafor,12 Bay St,Sarasota,FL,34236
"""

SEQUENCE_LESS = """applicant_ref,name,street,city,state,zip
A-001,Ana Ortiz,4202 E Fowler Ave,Tampa,FL,33620
"""


def _problems(header: ListHeader, csv_text: str) -> tuple[str, ...]:
    with pytest.raises(IntakeError) as caught:
        parse_recipient_list(header, csv_text)
    return caught.value.problems


def test_sequenced_list_is_parsed_and_normalized() -> None:
    parsed = parse_recipient_list(HEADER, SEQUENCED)

    assert parsed.has_sequence
    assert parsed.entries[0] == ExpectedEntry(
        seq=1,
        applicant_ref="A-001",
        name="Ana Ortiz",
        street="4202 E Fowler Ave",
        city="Tampa",
        state="FL",
        zip5="33620",
    )
    assert [e.seq for e in parsed.entries] == [1, 2]


def test_list_without_seq_column_is_accepted_as_sequence_less() -> None:
    parsed = parse_recipient_list(HEADER, SEQUENCE_LESS)

    assert not parsed.has_sequence
    assert parsed.entries[0].seq is None


def test_missing_required_column_is_refused() -> None:
    problems = _problems(HEADER, "applicant_ref,name,street,city,state\nA-1,X,1 St,Y,FL\n")

    assert problems == ("missing column 'zip'",)


def test_column_beyond_name_and_address_is_refused() -> None:
    problems = _problems(HEADER, SEQUENCE_LESS.replace(",zip\n", ",zip,decision\n", 1))

    assert "column 'decision' is not accepted" in problems


def test_every_row_problem_is_reported_with_its_line() -> None:
    bad = """seq,applicant_ref,name,street,city,state,zip
1,A-001,,4202 E Fowler Ave,Tampa,FL,33620
x,A-002,Ben Okafor,12 Bay St,Sarasota,Florida,3423
"""
    problems = _problems(HEADER, bad)

    assert problems == (
        "line 2: name is empty",
        "line 3: seq 'x' is not a whole number of 1 or more",
        "line 3: state 'Florida' is not a two-letter code",
        "line 3: zip '3423' is not 5 digits or ZIP+4",
    )


def test_repeated_applicant_or_sequence_number_is_refused() -> None:
    repeated = SEQUENCED + "2,A-001,Ana Ortiz,4202 E Fowler Ave,Tampa,FL,33620\n"

    problems = _problems(HEADER, repeated)

    assert problems == (
        "applicant_ref 'A-001' appears more than once",
        "seq 2 appears more than once",
    )


def test_row_with_extra_values_is_refused() -> None:
    problems = _problems(HEADER, SEQUENCE_LESS + "A-002,B,1 St,Y,FL,33620,extra\n")

    assert problems == ("line 3: more values than columns",)


def test_list_with_no_rows_is_refused() -> None:
    assert _problems(HEADER, "applicant_ref,name,street,city,state,zip\n") == (
        "the list has no rows",
    )


def test_oversized_list_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(intake, "MAX_ROWS", 1)

    problems = _problems(HEADER, SEQUENCED)

    assert problems == ("more than 1 rows; is this the right file?",)


@pytest.mark.parametrize(
    ("batch_id", "version", "release_ts", "expected"),
    [
        ("bad id!", 1, "2026-11-29T08:00:00+00:00", "batch_id 'bad id!'"),
        ("B1", 0, "2026-11-29T08:00:00+00:00", "list_version 0"),
        ("B1", 1, "yesterday", "not an ISO 8601 timestamp"),
        ("B1", 1, "2026-11-29T08:00:00", "needs a UTC offset"),
    ],
)
def test_malformed_header_is_refused(
    batch_id: str, version: int, release_ts: str, expected: str
) -> None:
    with pytest.raises(IntakeError, match=expected):
        parse_header(batch_id, version, release_ts, is_synthetic=True)


def test_non_synthetic_list_is_refused() -> None:
    with pytest.raises(IntakeError, match="synthetic lists only"):
        parse_header("B1", 1, "2026-11-29T08:00:00+00:00", is_synthetic=False)


def test_repeated_column_is_refused() -> None:
    problems = _problems(HEADER, SEQUENCE_LESS.replace(",zip\n", ",zip,name\n", 1))

    assert "a column name appears twice" in problems
