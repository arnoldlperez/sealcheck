"""Dispatch gate CP3 (FR-12, report §7.3). Pure: the facts in, the unmet conditions out."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GateFacts:
    completion_declared: bool
    cites_latest_reconciliation: bool
    outstanding: int
    unopened_suspects: int
    open_exceptions: int
    verified: bool  # a list was supplied (FR-02, NFR-19)


def unmet_conditions(facts: GateFacts) -> list[str]:
    """Every CP3 condition that fails. Dispatch is allowed only when this is empty."""
    checks = [
        (facts.completion_declared, "completion has not been declared"),
        (facts.cites_latest_reconciliation, "the decision does not cite the latest reconciliation"),
        (facts.outstanding == 0, f"{facts.outstanding} recipient(s) outstanding"),
        (facts.unopened_suspects == 0, f"{facts.unopened_suspects} suspect envelope(s) unopened"),
        (facts.open_exceptions == 0, f"{facts.open_exceptions} exception(s) open"),
        (facts.verified, "the batch has no recipient list and cannot be verified"),
    ]
    return [reason for ok, reason in checks if not ok]
