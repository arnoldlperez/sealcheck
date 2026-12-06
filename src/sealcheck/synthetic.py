"""Synthetic applicants (NFR-01). Every name and address here is generated and fictitious.

Seeded, so the same seed always gives the same recipients on any machine.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from sealcheck.models import ExpectedEntry

FIRST = [
    "Ana",
    "Ben",
    "Chen",
    "Dana",
    "Eli",
    "Fatima",
    "Gus",
    "Hana",
    "Ivan",
    "Jada",
    "Kofi",
    "Lena",
    "Marco",
    "Nia",
    "Omar",
    "Priya",
    "Quinn",
    "Rosa",
    "Sam",
    "Tariq",
    "Uma",
    "Vic",
    "Wen",
    "Ximena",
    "Yusuf",
    "Zoe",
    "José",
    "Mei",
    "Luis",
    "Amara",
]
LAST = [
    "Ortiz",
    "Okafor",
    "Wu",
    "Rivera",
    "Novak",
    "Haddad",
    "Park",
    "Silva",
    "Kowalski",
    "Mensah",
    "Ibarra",
    "Lindqvist",
    "Nguyen",
    "Ferreira",
    "Abebe",
    "Moreau",
    "Tanaka",
    "Castillo",
    "Brennan",
    "Osei",
    "Duarte",
    "Patel",
    "Kim",
    "Romero",
    "Ahmed",
    "Vasquez",
]
STREETS = [
    "Main St",
    "Bay St",
    "Palm Dr",
    "Fowler Ave",
    "Oak Ln",
    "Bayshore Blvd",
    "Cedar Ct",
    "Harbor Rd",
    "Magnolia Way",
    "Sunset Pl",
    "Lake Ter",
    "Pine Cir",
]
CITIES = [
    ("Tampa", "33620"),
    ("Sarasota", "34236"),
    ("Orlando", "32801"),
    ("Miami", "33130"),
    ("Gainesville", "32601"),
    ("Lakeland", "33801"),
    ("Naples", "34102"),
    ("Clearwater", "33755"),
    ("Tallahassee", "32301"),
    ("Fort Myers", "33901"),
]


@dataclass(frozen=True)
class Letter:
    """One printed letter. `degraded` marks a sheet whose address block will not read cleanly."""

    entry: ExpectedEntry
    degraded: bool = False


def recipients(count: int, *, seed: int = 2026, with_sequence: bool = True) -> list[ExpectedEntry]:
    """`count` distinct synthetic recipients, in print-sequence order."""
    rng = random.Random(seed)  # noqa: S311 - test data, not security
    used: set[str] = set()
    entries: list[ExpectedEntry] = []
    while len(entries) < count:
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if name in used:
            continue
        used.add(name)
        city, zip_code = rng.choice(CITIES)
        seq = len(entries) + 1
        entries.append(
            ExpectedEntry(
                seq=seq if with_sequence else None,
                applicant_ref=f"SYN-{seed}-{seq:04}",
                name=name,
                street=f"{rng.randint(10, 9999)} {rng.choice(STREETS)}",
                city=city,
                state="FL",
                zip5=zip_code,
            )
        )
    return entries


def to_csv(entries: list[ExpectedEntry]) -> str:
    """The I1 CSV for these recipients (with a `seq` column only when they have one)."""
    has_seq = entries and entries[0].seq is not None
    header = ("seq," if has_seq else "") + "applicant_ref,name,street,city,state,zip"
    rows = [
        (f"{e.seq}," if has_seq else "") + f"{e.applicant_ref},{e.name},{e.street},{e.city},"
        f"{e.state},{e.zip5}"
        for e in entries
    ]
    return "\n".join([header, *rows]) + "\n"
