"""NFR-18 and NFR-27 evaluation: three extraction configurations on the frozen crop set.

For every configuration and capture condition, a 30-letter batch is run through the real
station and reconciliation, with letter 19 hidden behind letter 18 (the seeded absence).
Readings are replayed from data/responses/, so the numbers reproduce exactly with no key.
"""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sealcheck.adapters.engines import (
    APPROVED_ENGINES,
    LLM_ID,
    OCR_ID,
    TIME_BUDGET_S,
    RecordedReader,
    ResponseStore,
)
from sealcheck.models import EngineConfig, ItemStatus
from sealcheck.render import DEGRADED, EVALSET_SEED, EVALSET_SIZE, VARIANTS, load_manifest
from sealcheck.scenarios import ASSISTANT, Run, crop_reader
from sealcheck.synthetic import Letter, recipients

HIDDEN_SEQ, CONCEALING_SEQ = 19, 18
# Known defect in the frozen set: the renderer's font has no glyph for "é", so letter 20
# ("José Lindqvist") shows an empty box in all four of its crops. Kept and documented
# (decided Dec 5); rates are also reported without it.
DEFECT_REFS = frozenset({"SYN-102-0020"})
CLEAN_CEILING = 0.05  # NFR-18: exception rate on clean captures must not exceed 5%
LLM_MARGIN = 0.05  # NFR-18: an LLM configuration must beat OCR by 5 points on degraded captures


@dataclass(frozen=True)
class Cell:
    """One configuration on one capture condition."""

    config: str
    variant: str
    items: int
    exceptions: int
    wrong_recipient: int
    absence_named: bool
    ocr_reads: int
    llm_reads: int
    defect_items: int = 0
    defect_exceptions: int = 0


@dataclass(frozen=True)
class ConfigResult:
    config: str
    items: int
    exception_rate: float
    clean_rate: float
    degraded_rate: float
    wrong_recipient: int
    absences_named: str
    llm_reads: int
    eligible: bool
    rate_without_defect: float = 0.0


def run_cell(store: ResponseStore, evalset_dir: Path, config: EngineConfig, variant: str) -> Cell:
    reader = crop_reader(RecordedReader(store, config), evalset_dir, variant)
    with Run(reader=reader, approved=APPROVED_ENGINES) as run:
        entries = recipients(EVALSET_SIZE, seed=EVALSET_SEED)
        run.open_batch("E", entries)
        letters = {i: Letter(e) for i, e in enumerate(entries, start=1)}  # seq = position
        concealing = 0
        for seq in sorted(letters):
            if seq == HIDDEN_SEQ:
                continue
            stuck = [letters[seq], letters[HIDDEN_SEQ]] if seq == CONCEALING_SEQ else [letters[seq]]
            capture_no = run.insert("E", stuck)
            concealing = capture_no if seq == CONCEALING_SEQ else concealing
        run.complete("E")
        recon = run.reconciler.reconcile("E", ASSISTANT)
        rows = run.conn.execute(
            "SELECT c.capture_no, i.status, i.matched_entry FROM capture c"
            " JOIN item i ON i.capture_id = c.capture_id WHERE c.batch_id = 'E'"
        ).fetchall()
        truth = {no: inside[0].entry.applicant_ref for (_, no), inside in run.contents.items()}
        accepted = (ItemStatus.VALIDATED.value, ItemStatus.CORRECTED.value)
        hidden_ref = letters[HIDDEN_SEQ].entry.applicant_ref
        named = any(
            s.applicant_ref == hidden_ref and concealing in s.captures for s in recon.suspects
        )
        engines = run.conn.execute("SELECT engine, COUNT(*) AS n FROM candidate GROUP BY engine")
        reads = {r["engine"]: r["n"] for r in engines.fetchall()}
        return Cell(
            config=config.value,
            variant=variant,
            items=len(rows),
            exceptions=sum(r["status"] == ItemStatus.EXCEPTION.value for r in rows),
            defect_items=sum(truth[r["capture_no"]] in DEFECT_REFS for r in rows),
            defect_exceptions=sum(
                truth[r["capture_no"]] in DEFECT_REFS and r["status"] == ItemStatus.EXCEPTION.value
                for r in rows
            ),
            wrong_recipient=sum(
                r["status"] in accepted and r["matched_entry"] != truth[r["capture_no"]]
                for r in rows
            ),
            absence_named=named,
            ocr_reads=reads.get("tesseract", 0),
            llm_reads=reads.get("gemini", 0),
        )


def summarize(cells: list[Cell]) -> list[ConfigResult]:
    results = []
    for config in EngineConfig:
        mine = [c for c in cells if c.config == config.value]
        clean = [c for c in mine if c.variant == "clean"]
        degraded = [c for c in mine if c.variant in DEGRADED]
        named = sum(c.absence_named for c in mine)
        wrong = sum(c.wrong_recipient for c in mine)
        results.append(
            ConfigResult(
                config=config.value,
                items=sum(c.items for c in mine),
                exception_rate=_rate(mine),
                clean_rate=_rate(clean),
                degraded_rate=_rate(degraded),
                wrong_recipient=wrong,
                absences_named=f"{named}/{len(mine)}",
                llm_reads=sum(c.llm_reads for c in mine),
                eligible=named == len(mine) and wrong == 0,
                rate_without_defect=_rate_without_defect(mine),
            )
        )
    return results


def decide(results: list[ConfigResult]) -> tuple[str, list[str]]:
    """Apply the NFR-18 selection rule. Returns the selected configuration and the reasoning."""
    by_name = {r.config: r for r in results}
    ocr = by_name[EngineConfig.OCR.value]
    notes = []
    eligible = [r for r in results if r.eligible and r.clean_rate <= CLEAN_CEILING]
    for r in results:
        if not r.eligible:
            notes.append(
                f"{r.config} is not eligible: seeded absences named {r.absences_named}, "
                f"wrong-recipient validations {r.wrong_recipient}"
            )
        elif r.clean_rate > CLEAN_CEILING:
            notes.append(
                f"{r.config} is eligible but fails the clean-capture ceiling "
                f"({r.clean_rate:.1%} > {CLEAN_CEILING:.0%})"
            )
    if not eligible:
        return "none", [*notes, "no configuration meets NFR-18; none can be released"]
    # Tie-break (decided Dec 5): equal exception rates go to the configuration that sends fewer
    # crops to the external model, for the same reasons NFR-18 prefers OCR (R4, per-call cost).
    best = min(eligible, key=lambda r: (r.exception_rate, r.llm_reads))
    tied = [r for r in eligible if r.exception_rate == best.exception_rate and r is not best]
    if tied:
        notes.append(
            f"{best.config} ties with {', '.join(r.config for r in tied)} at "
            f"{best.exception_rate:.1%}; it sends fewer crops to the external model "
            f"({best.llm_reads} vs {', '.join(str(r.llm_reads) for r in tied)})"
        )
    if best.config != EngineConfig.OCR.value:
        gain = ocr.degraded_rate - best.degraded_rate
        if gain < LLM_MARGIN and ocr in eligible:
            notes.append(
                f"{best.config} lowers degraded exceptions by only {gain:.1%} "
                f"(< {LLM_MARGIN:.0%}); OCR alone is selected"
            )
            return ocr.config, notes
        notes.append(
            f"{best.config} lowers degraded exceptions by {gain:.1%} versus OCR alone "
            f"(margin {LLM_MARGIN:.0%}), so the vision LLM is retained"
        )
    notes.append(
        f"{best.config} has the lowest exception rate among eligible configurations "
        f"({best.exception_rate:.1%})"
    )
    return best.config, notes


def latency(store: ResponseStore, evalset_dir: Path) -> dict[str, dict[str, Any]]:
    """NFR-12 evidence from the recorded calls: per engine, typical and worst time."""
    out = {}
    records = load_manifest(evalset_dir)
    for engine_id in (OCR_ID, LLM_ID):
        times = [raw["elapsed_s"] for r in records if (raw := store.get(engine_id, r.sha256))]
        if not times:
            continue
        budget = TIME_BUDGET_S[engine_id[0]]
        out[engine_id[0]] = {
            "calls": len(times),
            "median_s": round(statistics.median(times), 2),
            "max_s": round(max(times), 2),
            "over_budget": sum(t > budget for t in times),
            "budget_s": budget,
        }
    return out


def evaluate(store: ResponseStore, evalset_dir: Path) -> dict[str, Any]:
    cells = [run_cell(store, evalset_dir, c, v) for c in EngineConfig for v in VARIANTS]
    results = summarize(cells)
    selected, notes = decide(results)
    return {
        "cells": [asdict(c) for c in cells],
        "results": [asdict(r) for r in results],
        "selected": selected,
        "notes": notes,
        "latency": latency(store, evalset_dir),
    }


def _rate_without_defect(cells: list[Cell]) -> float:
    items = sum(c.items - c.defect_items for c in cells)
    exceptions = sum(c.exceptions - c.defect_exceptions for c in cells)
    return exceptions / items if items else 0.0


def _rate(cells: list[Cell]) -> float:
    items = sum(c.items for c in cells)
    return sum(c.exceptions for c in cells) / items if items else 0.0


def to_markdown(result: dict[str, Any]) -> str:
    """The evaluation report committed as docs/eval_results.md."""
    lines = [
        "# Evaluation results (NFR-18, NFR-27)",
        "",
        "Generated by `uv run sealcheck evaluate` from the frozen set in `data/evalset/` (30 "
        "synthetic recipients x 4 capture conditions = 120 crops) and the readings recorded in "
        "`data/responses/`. It replays offline, so the numbers reproduce exactly with no API key.",
        "",
        "Each cell is one 30-letter batch run through the real station and reconciliation, with "
        "letter 19 folded behind letter 18 (the seeded absence), so 29 captures per batch. "
        "There is one run: every reading was recorded once and is replayed, so a rerun gives "
        "the same numbers. A reading slower than its engine's NFR-12 share (OCR 1 s, Gemini "
        "4 s) is an ENGINE_TIMEOUT exception, never a pass.",
        "",
        "## By configuration",
        "",
        "| Configuration | Items | Exception rate | Clean | Degraded | Wrong recipient (NFR-27) "
        "| Seeded absence named | LLM reads | Eligible |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["results"]:
        lines.append(
            f"| {r['config']} | {r['items']} | {r['exception_rate']:.1%} | {r['clean_rate']:.1%} "
            f"| {r['degraded_rate']:.1%} | {r['wrong_recipient']} | {r['absences_named']} "
            f"| {r['llm_reads']} | {'yes' if r['eligible'] else 'no'} |"
        )
    lines += [
        "",
        "## By capture condition",
        "",
        "| Configuration | Condition | Items | Exceptions | Wrong recipient | Absence named "
        "| OCR reads | LLM reads |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in result["cells"]:
        lines.append(
            f"| {c['config']} | {c['variant']} | {c['items']} | {c['exceptions']} "
            f"| {c['wrong_recipient']} | {'yes' if c['absence_named'] else 'NO'} "
            f"| {c['ocr_reads']} | {c['llm_reads']} |"
        )
    defects = sum(c["defect_exceptions"] for c in result["cells"])
    lines += [
        "",
        "## Known defect in the evaluation set",
        "",
        f"{defects} of the exceptions above (one per batch) come from letter 20, "
        '"José Lindqvist". The renderer\'s font has no glyph for "é", so all four of its '
        "crops show an empty box in the name. Both engines refused the name instead of "
        'guessing (OCR read "Jos", Gemini read "Jos&" and marked it illegible), which '
        "is the designed outcome. The set was kept as frozen; rates without letter 20:",
        "",
        "| Configuration | Exception rate without letter 20 |",
        "|---|---|",
    ]
    lines += [f"| {r['config']} | {r['rate_without_defect']:.1%} |" for r in result["results"]]
    lines += ["", "## NFR-18 decision", "", f"**Selected: `{result['selected']}`**", ""]
    lines += [f"- {note}" for note in result["notes"]]
    lines += [
        "",
        "## Response time of the recorded calls (NFR-12 budget)",
        "",
        "| Engine | Calls | Median | Max | Over budget |",
        "|---|---|---|---|---|",
    ]
    for engine, t in result["latency"].items():
        lines.append(
            f"| {engine} | {t['calls']} | {t['median_s']} s | {t['max_s']} s "
            f"| {t['over_budget']} (budget {t['budget_s']} s) |"
        )
    lines += [
        "",
        "Times were measured once, on one laptop and the Gemini free tier, while "
        "recording. They are indicative only; station timing (NFR-12) was not tested.",
    ]
    return "\n".join(lines) + "\n"
