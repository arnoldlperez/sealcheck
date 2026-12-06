"""Normalization N() for rule R2 (report §7.3). Deterministic; no fuzzy matching.

A near-match is an exception for a person to resolve, not a judgment for the system to make.
"""

from __future__ import annotations

import re
import unicodedata

# Standard USPS abbreviations (Publication 28) for the words most common on a street line.
USPS_ABBREVIATIONS = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "ROAD": "RD",
    "DRIVE": "DR",
    "BOULEVARD": "BLVD",
    "LANE": "LN",
    "COURT": "CT",
    "PLACE": "PL",
    "TERRACE": "TER",
    "CIRCLE": "CIR",
    "PARKWAY": "PKWY",
    "HIGHWAY": "HWY",
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
}

_NON_ALNUM = re.compile(r"[^A-Z0-9]+")
_LEADING_DIGITS = re.compile(r"\d+")
_ZIP5 = re.compile(r"(\d{5})(?:\D?\d{4})?")

MatchKey = tuple[str, str, str]


def normalize_text(value: str) -> str:
    """Uppercase, strip diacritics and punctuation, collapse spaces, abbreviate USPS words."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    tokens = _NON_ALNUM.sub(" ", ascii_only.upper()).split()
    return " ".join(USPS_ABBREVIATIONS.get(t, t) for t in tokens)


def street_number(street: str) -> str | None:
    """The leading numeric token of a street line ("4202 E Fowler Ave" -> "4202")."""
    tokens = normalize_text(street).split()
    if not tokens:
        return None
    match = _LEADING_DIGITS.match(tokens[0])
    return match.group(0) if match else None


def zip5(value: str) -> str | None:
    """Five-digit ZIP from a ZIP or ZIP+4 string; None if it is not one."""
    match = _ZIP5.fullmatch(value.strip())
    return match.group(1) if match else None


def match_key(name: str, street: str, zip_code: str) -> MatchKey | None:
    """The R2 key (N(name), street number, ZIP5), or None if any part is missing."""
    norm_name = normalize_text(name)
    number = street_number(street)
    five = zip5(zip_code)
    if not norm_name or number is None or five is None:
        return None
    return (norm_name, number, five)
