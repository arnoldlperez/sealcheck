"""Settings loaded from the environment or a local .env file (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from sealcheck.errors import ConfigError
from sealcheck.models import EngineConfig

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Runtime settings. The API key is optional: only the vision-LLM engine needs it."""

    data_dir: Path
    engine_config: EngineConfig
    llm_model: str
    gemini_api_key: str | None
    tesseract_cmd: str | None


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings, reading `.env` at the project root unless another file is given."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)

    raw_config = os.getenv("SEALCHECK_ENGINE_CONFIG", EngineConfig.OCR_THEN_LLM.value)
    try:
        engine_config = EngineConfig(raw_config)
    except ValueError as e:
        allowed = ", ".join(c.value for c in EngineConfig)
        raise ConfigError(
            f"SEALCHECK_ENGINE_CONFIG={raw_config!r}; expected one of {allowed}"
        ) from e

    data_dir = Path(os.getenv("SEALCHECK_DATA_DIR", "var"))
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir

    return Settings(
        data_dir=data_dir,
        engine_config=engine_config,
        llm_model=os.getenv("SEALCHECK_LLM_MODEL", "gemini-3.5-flash-lite"),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        tesseract_cmd=os.getenv("TESSERACT_CMD") or None,
    )
