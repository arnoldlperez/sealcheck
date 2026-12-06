"""Parses and validates an expected recipient list from Admissions (C1, interface I1).

Pure: takes the header values and CSV text, returns a RecipientList or raises IntakeError
listing every problem found, with row numbers, so Admissions can fix the file in one pass.

Columns are an allow-list. A list that carries anything beyond the name and mailing address
(a decision, a residency code) is refused, because SealCheck must never hold more about an
applicant than the envelope window shows (NFR-26).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime

from sealcheck.errors import IntakeError
from sealcheck.models import ExpectedEntry

REQUIRED_COLUMNS = ("applicant_ref", "name", "street", "city", "state", "zip")
SEQ_COLUMN = "seq"
MAX_ROWS = 5000  # well above the recalled 30-200 letters a day; guards against a wrong file
MAX_FIELD_LENGTH = 120

_BATCH_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_STATE = re.compile(r"[A-Z]{2}")
_ZIP = re.compile(r"(\d{5})(-\d{4})?")


@dataclass(frozen=True)
class ListHeader:
    """The I1 header: which batch, which version of its list, and when it was released."""

    batch_id: str
    list_version: int
    release_ts: datetime
    is_synthetic: bool


@dataclass(frozen=True)
class RecipientList:
    """A validated list, ready to register."""

    header: ListHeader
    entries: tuple[ExpectedEntry, ...]
    has_sequence: bool


def parse_header(
    batch_id: str, list_version: int, release_ts: str, *, is_synthetic: bool
) -> ListHeader:
    """Validate the I1 header fields. `release_ts` is ISO 8601 with a UTC offset."""
    problems: list[str] = []
    if not _BATCH_ID.fullmatch(batch_id):
        problems.append(f"batch_id {batch_id!r}: use 1-64 letters, digits, '.', '_' or '-'")
    if list_version < 1:
        problems.append(f"list_version {list_version}: must be 1 or more")
    released: datetime | None = None
    try:
        released = datetime.fromisoformat(release_ts)
    except ValueError:
        problems.append(f"release_ts {release_ts!r}: not an ISO 8601 timestamp")
    if released is not None and released.utcoffset() is None:
        problems.append(f"release_ts {release_ts!r}: needs a UTC offset, e.g. +00:00")
    if not is_synthetic:
        problems.append("this prototype accepts synthetic lists only (NFR-01)")
    if problems:
        raise IntakeError(problems)
    assert released is not None  # noqa: S101 - every failure path above has raised
    return ListHeader(batch_id, list_version, released, is_synthetic)


def parse_recipient_list(header: ListHeader, csv_text: str) -> RecipientList:
    """Validate the CSV rows (I1). A missing `seq` column means a sequence-less list."""
    reader = csv.DictReader(io.StringIO(csv_text.removeprefix("﻿")))
    columns = [c.strip() for c in reader.fieldnames or []]
    problems = _check_columns(columns)
    if problems:
        raise IntakeError(problems)
    has_sequence = SEQ_COLUMN in columns

    entries: list[ExpectedEntry] = []
    for line_no, raw in enumerate(reader, start=2):
        if len(entries) >= MAX_ROWS:
            raise IntakeError([f"more than {MAX_ROWS} rows; is this the right file?"])
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k is not None}
        if None in raw:
            problems.append(f"line {line_no}: more values than columns")
            continue
        entry, row_problems = _parse_row(row, has_sequence)
        problems += [f"line {line_no}: {p}" for p in row_problems]
        if entry is not None:
            entries.append(entry)

    if not entries and not problems:
        problems.append("the list has no rows")
    problems += _check_unique(entries)
    if problems:
        raise IntakeError(problems)
    return RecipientList(header, tuple(entries), has_sequence)


def _check_columns(columns: list[str]) -> list[str]:
    allowed = {*REQUIRED_COLUMNS, SEQ_COLUMN}
    problems = [f"missing column {c!r}" for c in REQUIRED_COLUMNS if c not in columns]
    problems += [f"column {c!r} is not accepted" for c in columns if c not in allowed]
    if len(set(columns)) != len(columns):
        problems.append("a column name appears twice")
    return problems


def _parse_row(row: dict[str, str], has_sequence: bool) -> tuple[ExpectedEntry | None, list[str]]:
    problems = [f"{c} is empty" for c in REQUIRED_COLUMNS if not row.get(c)]
    problems += [
        f"{c} is longer than {MAX_FIELD_LENGTH} characters"
        for c, v in row.items()
        if len(v) > MAX_FIELD_LENGTH
    ]
    seq: int | None = None
    if has_sequence:
        raw_seq = row.get(SEQ_COLUMN, "")
        if raw_seq.isascii() and raw_seq.isdigit() and int(raw_seq) >= 1:
            seq = int(raw_seq)
        else:
            problems.append(f"seq {raw_seq!r} is not a whole number of 1 or more")
    state = row.get("state", "").upper()
    if state and not _STATE.fullmatch(state):
        problems.append(f"state {row['state']!r} is not a two-letter code")
    zip_match = _ZIP.fullmatch(row.get("zip", ""))
    if row.get("zip") and zip_match is None:
        problems.append(f"zip {row['zip']!r} is not 5 digits or ZIP+4")
    if problems or zip_match is None:
        return None, problems
    return (
        ExpectedEntry(
            seq=seq,
            applicant_ref=row["applicant_ref"],
            name=row["name"],
            street=row["street"],
            city=row["city"],
            state=state,
            zip5=zip_match.group(1),
        ),
        [],
    )


def _check_unique(entries: list[ExpectedEntry]) -> list[str]:
    problems: list[str] = []
    refs = [e.applicant_ref for e in entries]
    problems += [f"applicant_ref {r!r} appears more than once" for r in _repeated(refs)]
    seqs = [str(e.seq) for e in entries if e.seq is not None]
    problems += [f"seq {s} appears more than once" for s in _repeated(seqs)]
    return problems


def _repeated(values: list[str]) -> list[str]:
    seen: set[str] = set()
    repeated: list[str] = []
    for value in values:
        if value in seen and value not in repeated:
            repeated.append(value)
        seen.add(value)
    return repeated
