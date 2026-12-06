"""Synthetic address-block crops: what the station camera keeps of a folded letter (NFR-26).

Only the window area is drawn: name, street, and city/state/ZIP. Four capture conditions cover
NFR-18: clean, skewed, fold-offset (a crease across a shifted block), and glare (a washed-out
patch). Every crop is seeded, and the frozen set in data/evalset/ is committed, so image hashes
stay the same on every machine.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from sealcheck.models import ExpectedEntry
from sealcheck.synthetic import recipients

VARIANTS = ("clean", "skew", "fold", "glare")
DEGRADED = ("skew", "fold", "glare")
EVALSET_SEED = 102  # the S2/S5 batch, so the demo can run on the same crops
EVALSET_SIZE = 30
WIDTH, HEIGHT = 640, 200
FONT_SIZE = 30


@dataclass(frozen=True)
class CropRecord:
    """One crop in the manifest, with its ground truth."""

    file: str
    sha256: str
    variant: str
    applicant_ref: str
    seq: int | None
    name: str
    street: str
    city: str
    state: str
    zip5: str


def render(entry: ExpectedEntry, variant: str, seed: int) -> bytes:
    """PNG bytes of one address-block crop under one capture condition."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    rng = random.Random(f"{seed}:{entry.applicant_ref}:{variant}")  # noqa: S311 - test data
    image = Image.new("L", (WIDTH, HEIGHT), 250)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=FONT_SIZE)
    left, top = 40, 30
    if variant == "fold":
        left, top = 40 + rng.randint(10, 40), 30 + rng.randint(8, 22)
    lines = [entry.name, entry.street, f"{entry.city}, {entry.state} {entry.zip5}"]
    for i, line in enumerate(lines):
        draw.text((left, top + i * (FONT_SIZE + 12)), line, fill=25, font=font)
    image = _apply(variant, image, rng)
    noisy = image.point(lambda v: max(0, min(255, v + rng.randint(-6, 6))))
    buffer = io.BytesIO()
    noisy.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _apply(variant: str, image: Image.Image, rng: random.Random) -> Image.Image:
    if variant == "skew":
        angle = rng.choice([-1, 1]) * rng.uniform(4.0, 9.0)
        return image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=250)
    if variant == "fold":
        # A crease darkens the paper but leaves the ink visible, so shade by multiplying.
        crease_y = rng.randint(70, 130)
        shade = Image.new("L", image.size, 255)
        draw = ImageDraw.Draw(shade)
        for dy in range(-12, 13):
            level = 255 - int(80 * (1 - abs(dy) / 12))
            draw.line([(0, crease_y + dy), (WIDTH, crease_y + dy + rng.randint(-1, 1))], fill=level)
        draw.line([(0, crease_y), (WIDTH, crease_y)], fill=120, width=2)
        return ImageChops.multiply(image, shade).filter(ImageFilter.GaussianBlur(0.9))
    if variant == "glare":
        mask = Image.new("L", image.size, 0)
        cx, cy = rng.randint(180, 460), rng.randint(60, 140)
        rx, ry = rng.randint(140, 220), rng.randint(50, 80)
        ImageDraw.Draw(mask).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=230)
        mask = mask.filter(ImageFilter.GaussianBlur(25))
        white = Image.new("L", image.size, 255)
        return Image.composite(white, image, mask).filter(ImageFilter.GaussianBlur(0.6))
    return image


def build_evalset(out_dir: Path, *, force: bool = False) -> list[CropRecord]:
    """Render the frozen evaluation set and its manifest. Refuses to overwrite unless forced."""
    manifest = out_dir / "manifest.json"
    if manifest.exists() and not force:
        raise FileExistsError(f"{manifest} exists; the evaluation set is frozen (use --force)")
    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[CropRecord] = []
    for entry in recipients(EVALSET_SIZE, seed=EVALSET_SEED):
        for variant in VARIANTS:
            png = render(entry, variant, EVALSET_SEED)
            name = f"{entry.seq:02}_{variant}.png"
            (out_dir / name).write_bytes(png)
            records.append(
                CropRecord(
                    name,
                    hashlib.sha256(png).hexdigest(),
                    variant,
                    entry.applicant_ref,
                    entry.seq,
                    entry.name,
                    entry.street,
                    entry.city,
                    entry.state,
                    entry.zip5,
                )
            )
    manifest.write_text(json.dumps([asdict(r) for r in records], indent=1), encoding="utf-8")
    return records


def load_manifest(evalset_dir: Path) -> list[CropRecord]:
    """The frozen set's records, checked against the files' hashes."""
    raw = json.loads((evalset_dir / "manifest.json").read_text(encoding="utf-8"))
    records = [CropRecord(**r) for r in raw]
    for r in records:
        actual = hashlib.sha256((evalset_dir / r.file).read_bytes()).hexdigest()
        if actual != r.sha256:
            raise ValueError(f"{r.file} does not match its recorded hash; the set was changed")
    return records
