"""Extraction (C4, I3): Tesseract OCR and a Gemini vision LLM behind one interface (CH-5, CH-9).

Every raw engine response is recorded under data/responses/, keyed by engine, version, prompt
version, and the crop's SHA-256, and parsed into a Candidate only when read. Replay is the
default, so tests, the demo, and the evaluation run offline with no key and give the same
results on every machine. A reading that is neither recorded nor fetchable becomes an
unreadable candidate, so it can only ever produce an exception, never a pass.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import time
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

from sealcheck.core.validation import Candidate, EngineId
from sealcheck.errors import EngineError
from sealcheck.models import EngineConfig

OCR_ID: EngineId = ("tesseract", "5.4.0.20240606", "psm6")
PROMPT_VERSION = "addr-v1"
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
LLM_ID: EngineId = ("gemini", DEFAULT_LLM_MODEL, PROMPT_VERSION)
APPROVED_ENGINES = frozenset({OCR_ID, LLM_ID})  # NFR-17: anything else fails R4
TIME_BUDGET_S = {"tesseract": 1.0, "gemini": 4.0}  # NFR-12 share per engine

PROMPT = (
    "The image is the address block of a letter, seen through an envelope window. "
    "Transcribe exactly what is printed: the addressee's name, the street line, the city, "
    "the two-letter state, and the ZIP code. Do not correct, complete, or guess anything. "
    "Set legible to false if any of these fields is not clearly readable."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "street": {"type": "string"},
        "city": {"type": "string"},
        "state": {"type": "string"},
        "zip": {"type": "string"},
        "legible": {"type": "boolean"},
    },
    "required": ["name", "street", "city", "state", "zip", "legible"],
}
_ZIP = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


class Engine(Protocol):
    """A live engine: crop bytes in, a JSON-serializable raw response out."""

    engine_id: EngineId

    def run(self, png: bytes) -> dict[str, Any]: ...


class TesseractEngine:
    """Local OCR (page segmentation mode 6: one uniform block of text)."""

    def __init__(self, tesseract_cmd: str | None) -> None:
        import pytesseract  # imported here so replay never needs the binary

        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        self._tesseract = pytesseract
        self.engine_id: EngineId = ("tesseract", str(pytesseract.get_tesseract_version()), "psm6")

    def run(self, png: bytes) -> dict[str, Any]:
        from PIL import Image

        started = time.perf_counter()
        data = self._tesseract.image_to_data(
            Image.open(io.BytesIO(png)), config="--psm 6", output_type=self._tesseract.Output.DICT
        )
        lines: dict[tuple[int, int, int], dict[str, Any]] = {}
        for i, word in enumerate(data["text"]):
            if not word.strip():
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            line = lines.setdefault(key, {"words": [], "conf": []})
            line["words"].append(word)
            line["conf"].append(float(data["conf"][i]))
        return {
            "lines": [{"text": " ".join(v["words"]), "conf": v["conf"]} for v in lines.values()],
            "elapsed_s": round(time.perf_counter() - started, 3),
        }


class GeminiEngine:
    """Gemini vision model with structured JSON output, paced for the free tier (15 per minute)."""

    def __init__(self, api_key: str, model: str = DEFAULT_LLM_MODEL, min_interval_s: float = 4.5):
        from google import genai
        from google.genai import types

        self._types = types
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))
        self._model = model
        self._interval = min_interval_s
        self._last_call = 0.0
        self.engine_id: EngineId = ("gemini", model, PROMPT_VERSION)

    def run(self, png: bytes) -> dict[str, Any]:
        from google.genai import errors

        types = self._types
        config = types.GenerateContentConfig(
            response_mime_type="application/json", response_json_schema=SCHEMA, temperature=0
        )
        contents = [types.Part.from_bytes(data=png, mime_type="image/png"), PROMPT]
        for attempt in range(4):
            time.sleep(max(0.0, self._interval - (time.monotonic() - self._last_call)))
            self._last_call = time.monotonic()
            started = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            except errors.APIError as e:
                if e.code in (429, 500, 503) and attempt < 3:  # transient: back off and retry
                    time.sleep(20 * (attempt + 1))
                    continue
                raise EngineError(f"Gemini call failed ({e.code})") from e
            return {
                "text": response.text or "",
                "elapsed_s": round(time.perf_counter() - started, 3),
            }
        raise EngineError("Gemini call failed after retries")


def ocr_candidate(engine_id: EngineId, raw: Mapping[str, Any]) -> Candidate:
    """Name = first line, street = second, ZIP from the last; confidence = weakest field (R1)."""
    lines = [line for line in raw.get("lines", []) if line["text"].strip()]
    if len(lines) < 3:
        return Candidate(*engine_id, "", "", "", legible=False, confidence=0.0)
    name, street, last = lines[0], lines[1], lines[-1]
    match = _ZIP.search(last["text"])
    field_conf = [sum(line["conf"]) / len(line["conf"]) for line in (name, street, last)]
    return Candidate(
        *engine_id,
        name["text"],
        street["text"],
        match.group(0) if match else "",
        legible=True,
        confidence=round(min(field_conf), 1),
    )


def llm_candidate(engine_id: EngineId, raw: Mapping[str, Any]) -> Candidate:
    """Schema-valid output with its legibility flag (R1); anything else is unreadable."""
    try:
        data = json.loads(raw.get("text", ""))
        name, street, zip_code = (str(data[k]) for k in ("name", "street", "zip"))
        legible = data["legible"] is True
    except (ValueError, KeyError, TypeError):
        return Candidate(*engine_id, "", "", "", legible=False)
    return Candidate(*engine_id, name, street, zip_code, legible=legible)


def parse(engine_id: EngineId, raw: Mapping[str, Any]) -> Candidate:
    """A Candidate from a raw response, marked timed out if it exceeded its NFR-12 share."""
    is_ocr = engine_id[0] == "tesseract"
    candidate = ocr_candidate(engine_id, raw) if is_ocr else llm_candidate(engine_id, raw)
    budget = TIME_BUDGET_S.get(engine_id[0])
    if budget is not None and float(raw.get("elapsed_s", 0.0)) > budget:
        return replace(candidate, timed_out=True)
    return candidate


class ResponseStore:
    """Recorded raw responses on disk: <root>/<engine>/<version>/<prompt>/<sha256>.json."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def path(self, engine_id: EngineId, sha: str) -> Path:
        engine, version, prompt = (_UNSAFE.sub("_", part) for part in engine_id)
        return self._root / engine / version / prompt / f"{sha}.json"

    def get(self, engine_id: EngineId, sha: str) -> dict[str, Any] | None:
        path = self.path(engine_id, sha)
        if not path.exists():
            return None
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return raw

    def put(self, engine_id: EngineId, sha: str, raw: Mapping[str, Any]) -> None:
        path = self.path(engine_id, sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")


class RecordedReader:
    """Readings for one extraction configuration, replayed, or fetched live when allowed."""

    ORDER: Mapping[EngineConfig, tuple[str, ...]] = {
        EngineConfig.OCR: ("ocr",),
        EngineConfig.LLM: ("llm",),
        EngineConfig.OCR_THEN_LLM: ("ocr", "llm"),
    }

    def __init__(
        self,
        store: ResponseStore,
        config: EngineConfig,
        *,
        ocr_id: EngineId = OCR_ID,
        llm_id: EngineId = LLM_ID,
        live: Mapping[EngineId, Engine] | None = None,
    ) -> None:
        self._store = store
        self._config = config
        self._ids = {"ocr": ocr_id, "llm": llm_id}
        self._live = live or {}

    def candidates(self, png: bytes) -> Iterator[Candidate]:
        """Lazily, in configuration order: the LLM is read only if OCR's candidate is rejected."""
        sha = hashlib.sha256(png).hexdigest()
        for role in self.ORDER[self._config]:
            yield self.read(self._ids[role], sha, png)

    def read(self, engine_id: EngineId, sha: str, png: bytes) -> Candidate:
        raw = self._store.get(engine_id, sha)
        if raw is None and engine_id in self._live:
            raw = self._live[engine_id].run(png)
            self._store.put(engine_id, sha, raw)
        if raw is None:
            return Candidate(*engine_id, "", "", "", legible=False)  # never recorded: no pass
        return parse(engine_id, raw)
