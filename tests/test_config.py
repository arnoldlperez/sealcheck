"""Settings load from the environment and reject bad engine configurations."""

from pathlib import Path

import pytest

from sealcheck.config import load_settings
from sealcheck.errors import ConfigError
from sealcheck.models import EngineConfig


def test_defaults_without_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("SEALCHECK_ENGINE_CONFIG", "GEMINI_API_KEY", "SEALCHECK_DATA_DIR"):
        monkeypatch.delenv(key, raising=False)
    settings = load_settings(tmp_path / "missing.env")
    assert settings.engine_config is EngineConfig.OCR_THEN_LLM
    assert settings.gemini_api_key is None
    assert settings.data_dir.is_absolute()


def test_bad_engine_config_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEALCHECK_ENGINE_CONFIG", "magic")
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "missing.env")
