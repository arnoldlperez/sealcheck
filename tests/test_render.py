"""The synthetic crop set is deterministic, complete, and protected against silent change."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from sealcheck.main import EVALSET_DIR
from sealcheck.render import VARIANTS, build_evalset, load_manifest, render
from sealcheck.synthetic import recipients


def test_rendering_is_deterministic() -> None:
    entry = recipients(1, seed=1)[0]

    assert render(entry, "glare", 1) == render(entry, "glare", 1)
    assert render(entry, "glare", 1) != render(entry, "skew", 1)


def test_frozen_set_has_every_recipient_in_every_condition() -> None:
    records = load_manifest(EVALSET_DIR)  # also checks every file against its hash

    assert len(records) == 120
    assert {r.variant for r in records} == set(VARIANTS)
    assert len({r.applicant_ref for r in records}) == 30


def test_changed_crop_is_detected(tmp_path: Path) -> None:
    copy = tmp_path / "evalset"
    shutil.copytree(EVALSET_DIR, copy)
    (copy / "01_clean.png").write_bytes(b"not the original")

    with pytest.raises(ValueError, match="does not match"):
        load_manifest(copy)


def test_frozen_set_is_not_overwritten_by_accident(tmp_path: Path) -> None:
    build_evalset(tmp_path)

    with pytest.raises(FileExistsError, match="frozen"):
        build_evalset(tmp_path)
