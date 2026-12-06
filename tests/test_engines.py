"""Extraction engines, recorded responses, and replay (C4, NFR-17). No network."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from sealcheck.adapters.engines import (
    LLM_ID,
    OCR_ID,
    RecordedReader,
    ResponseStore,
    TesseractEngine,
    llm_candidate,
    ocr_candidate,
)
from sealcheck.config import load_settings
from sealcheck.core.validation import EngineId
from sealcheck.main import EVALSET_DIR
from sealcheck.models import EngineConfig

OCR_RAW = {
    "lines": [
        {"text": "Wen Haddad", "conf": [96.0, 91.0]},
        {"text": "9436 Harbor Rd", "conf": [95.0, 88.0, 90.0]},
        {"text": "Fort Myers, FL 33901-1234", "conf": [93.0, 94.0, 95.0, 70.0]},
    ],
    "elapsed_s": 0.2,
}


def test_ocr_lines_become_fields_with_the_weakest_field_confidence() -> None:
    candidate = ocr_candidate(OCR_ID, OCR_RAW)

    assert (candidate.name, candidate.street, candidate.zip_code) == (
        "Wen Haddad",
        "9436 Harbor Rd",
        "33901-1234",
    )
    assert candidate.confidence == 88.0  # the last line averages 88.0, the weakest field


def test_ocr_with_too_few_lines_is_unreadable() -> None:
    candidate = ocr_candidate(OCR_ID, {"lines": OCR_RAW["lines"][:2]})

    assert (candidate.legible, candidate.confidence, candidate.name) == (False, 0.0, "")


def test_llm_output_must_match_the_schema() -> None:
    good = (
        '{"name": "A B", "street": "1 Main St", "city": "X", "state": "FL",'
        ' "zip": "33620", "legible": true}'
    )

    assert llm_candidate(LLM_ID, {"text": good}).legible
    assert not llm_candidate(LLM_ID, {"text": "not json"}).legible
    assert not llm_candidate(LLM_ID, {"text": '{"name": "A B"}'}).legible
    assert not llm_candidate(LLM_ID, {"text": good.replace("true", "false")}).legible


class FakeEngine:
    def __init__(self, engine_id: EngineId) -> None:
        self.engine_id = engine_id
        self.calls = 0

    def run(self, png: bytes) -> dict[str, Any]:
        self.calls += 1
        return OCR_RAW


def test_missing_reading_without_a_live_engine_is_unreadable(tmp_path: Path) -> None:
    reader = RecordedReader(ResponseStore(tmp_path), EngineConfig.OCR)

    [candidate] = reader.candidates(b"png")

    assert not candidate.legible and candidate.engine == "tesseract"


def test_live_engine_is_called_once_and_then_replayed(tmp_path: Path) -> None:
    fake = FakeEngine(OCR_ID)
    reader = RecordedReader(ResponseStore(tmp_path), EngineConfig.OCR, live={OCR_ID: fake})

    first = list(reader.candidates(b"png"))
    again = list(RecordedReader(ResponseStore(tmp_path), EngineConfig.OCR).candidates(b"png"))

    assert fake.calls == 1 and first == again


def test_fallback_reads_the_llm_only_if_asked_for_the_next_candidate(tmp_path: Path) -> None:
    ocr, llm = FakeEngine(OCR_ID), FakeEngine(LLM_ID)
    reader = RecordedReader(
        ResponseStore(tmp_path), EngineConfig.OCR_THEN_LLM, live={OCR_ID: ocr, LLM_ID: llm}
    )

    next(reader.candidates(b"png"))  # the station stops here when OCR's candidate passes

    assert (ocr.calls, llm.calls) == (1, 0)


def test_recorded_ocr_readings_cover_the_frozen_set() -> None:
    store = ResponseStore(EVALSET_DIR.parent / "responses")
    reader = RecordedReader(store, EngineConfig.OCR)

    [candidate] = reader.candidates((EVALSET_DIR / "01_clean.png").read_bytes())

    assert candidate.legible and candidate.zip_code


@pytest.mark.tesseract
def test_live_tesseract_reads_a_clean_crop(tmp_path: Path) -> None:
    if shutil.which("tesseract") is None and not load_settings().tesseract_cmd:
        pytest.skip("Tesseract is not installed")
    engine = TesseractEngine(load_settings().tesseract_cmd)
    manifest_zip = "33901"

    raw = engine.run((EVALSET_DIR / "07_clean.png").read_bytes())

    assert manifest_zip in ocr_candidate(engine.engine_id, raw).zip_code


def test_reading_slower_than_its_time_share_is_marked_timed_out() -> None:
    from sealcheck.adapters.engines import parse

    assert not parse(OCR_ID, {**OCR_RAW, "elapsed_s": 1.0}).timed_out
    assert parse(OCR_ID, {**OCR_RAW, "elapsed_s": 1.01}).timed_out
    slow = {"text": '{"name": "A"}', "elapsed_s": 4.5}
    assert parse(LLM_ID, slow).timed_out
