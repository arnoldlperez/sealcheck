"""The NFR-18 selection rule, at its boundaries, and the evaluation harness end to end."""

from __future__ import annotations

from sealcheck.adapters.engines import ResponseStore
from sealcheck.evaluation import Cell, decide, evaluate, summarize
from sealcheck.main import EVALSET_DIR, RESPONSES_DIR


def _cells(
    config: str, clean: int, degraded: int, *, wrong: int = 0, named: bool = True
) -> list[Cell]:
    """29 items per condition; `degraded` exceptions spread over the three degraded conditions."""
    per = [degraded // 3 + (1 if i < degraded % 3 else 0) for i in range(3)]
    return [Cell(config, "clean", 29, clean, wrong, named, 0, 0)] + [
        Cell(config, v, 29, n, 0, named, 0, 0)
        for v, n in zip(("skew", "fold", "glare"), per, strict=True)
    ]


def test_llm_is_kept_only_when_it_beats_ocr_by_five_points_on_degraded() -> None:
    # 87 degraded items: 5 fewer exceptions is 5.7 points; 4 fewer is 4.6 points.
    kept = summarize(_cells("ocr", 1, 30) + _cells("llm", 20, 20) + _cells("ocr_then_llm", 1, 25))
    dropped = summarize(
        _cells("ocr", 1, 30) + _cells("llm", 20, 20) + _cells("ocr_then_llm", 1, 26)
    )

    assert decide(kept)[0] == "ocr_then_llm"
    assert decide(dropped)[0] == "ocr"


def test_a_missed_absence_or_wrong_recipient_makes_a_configuration_ineligible() -> None:
    results = summarize(
        _cells("ocr", 1, 30)
        + _cells("llm", 0, 0, wrong=1)
        + _cells("ocr_then_llm", 0, 0, named=False)
    )

    selected, notes = decide(results)

    assert selected == "ocr"
    assert sum("not eligible" in n for n in notes) == 2


def test_clean_ceiling_blocks_a_configuration_that_is_otherwise_best() -> None:
    results = summarize(_cells("ocr", 1, 30) + _cells("llm", 2, 0) + _cells("ocr_then_llm", 1, 29))

    selected, notes = decide(results)

    assert selected != "llm" and any("clean-capture ceiling" in n for n in notes)


def test_evaluation_runs_every_configuration_and_condition_from_recordings() -> None:
    result = evaluate(ResponseStore(RESPONSES_DIR), EVALSET_DIR)

    assert len(result["cells"]) == 12
    assert all(cell["items"] == 29 for cell in result["cells"])
    assert all(r["wrong_recipient"] == 0 for r in result["results"])  # NFR-27
