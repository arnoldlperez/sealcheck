"""Command-line entry point: `uv run sealcheck <command>`."""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys

from sealcheck import __version__
from sealcheck.adapters.engines import (
    APPROVED_ENGINES,
    Engine,
    GeminiEngine,
    RecordedReader,
    ResponseStore,
    TesseractEngine,
)
from sealcheck.config import PROJECT_ROOT, load_settings
from sealcheck.evaluation import evaluate, to_markdown
from sealcheck.models import EngineConfig
from sealcheck.render import build_evalset, load_manifest
from sealcheck.scenarios import SCENARIOS, Run, crop_reader

EVALSET_DIR = PROJECT_ROOT / "data" / "evalset"
RESPONSES_DIR = PROJECT_ROOT / "data" / "responses"
DOCS_DIR = PROJECT_ROOT / "docs"
RECORDED_SCENARIOS = {"S2", "S5"}  # the batch the frozen crops were rendered from


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI."""
    parser = argparse.ArgumentParser(prog="sealcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"sealcheck {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    demo = commands.add_parser("demo", help="run acceptance scenarios S1-S6 end to end")
    demo.add_argument("scenario", nargs="?", default="all", choices=[*SCENARIOS, "all"])
    demo.add_argument(
        "--reader",
        choices=["oracle", "recorded"],
        default="oracle",
        help="oracle: synthetic ground truth; recorded: OCR/LLM readings of crops (S2, S5)",
    )
    demo.add_argument(
        "--config",
        choices=[c.value for c in EngineConfig],
        default=None,
        help="extraction configuration (default: SEALCHECK_ENGINE_CONFIG, else ocr_then_llm)",
    )
    gen = commands.add_parser("generate-evalset", help="render the frozen synthetic crop set")
    gen.add_argument("--force", action="store_true", help="overwrite the frozen set")
    record = commands.add_parser("record", help="record engine readings for every frozen crop")
    record.add_argument("--engines", choices=["ocr", "llm", "both"], default="both")
    commands.add_parser("evaluate", help="run the NFR-18/NFR-27 evaluation from recorded readings")
    return parser


def run_demo(names: list[str], reader: str = "oracle", config: str = "ocr_then_llm") -> int:
    """Run each scenario on its own in-memory database and print what a person would see."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # synthetic names include accents
    if reader == "recorded" and set(names) - RECORDED_SCENARIOS:
        print("refused: recorded readings exist only for S2 and S5", file=sys.stderr)
        return 1
    for name in names:
        with _make_run(reader, EngineConfig(config)) as run:
            source = "oracle reader = synthetic ground truth"
            if reader == "recorded":
                source = f"recorded {config} readings of the frozen clean crops"
            print(f"\n=== {SCENARIOS[name].__doc__}\n    (extraction: {source})")
            SCENARIOS[name](run)
            for line in run.lines:
                print(line)
    return 0


def _make_run(reader: str, config: EngineConfig) -> Run:
    if reader == "oracle":
        return Run()
    recorded = RecordedReader(ResponseStore(RESPONSES_DIR), config)
    return Run(reader=crop_reader(recorded, EVALSET_DIR), approved=APPROVED_ENGINES)


def record_readings(which: str) -> int:
    """Fetch and store readings for every frozen crop not yet recorded.

    Needs Tesseract and, for the LLM, GEMINI_API_KEY. Recorded crops are skipped, so it is
    safe to rerun after an interruption.
    """
    settings = load_settings()
    store = ResponseStore(RESPONSES_DIR)
    records = load_manifest(EVALSET_DIR)
    engines: list[Engine] = []
    if which in ("ocr", "both"):
        ocr = TesseractEngine(settings.tesseract_cmd)
        engines.append(ocr)
    if which in ("llm", "both"):
        if not settings.gemini_api_key:
            print("refused: GEMINI_API_KEY is not set", file=sys.stderr)
            return 1
        engines.append(GeminiEngine(settings.gemini_api_key, settings.llm_model))
    for engine in engines:
        if engine.engine_id not in APPROVED_ENGINES:
            # NFR-17: readings from an unapproved engine could never validate, and replay
            # would not find them. Approving a new engine is a design change, not a setting.
            print(f"refused: {engine.engine_id} is not on the approved list", file=sys.stderr)
            return 1
        missing = [r for r in records if store.get(engine.engine_id, r.sha256) is None]
        print(f"{engine.engine_id[0]}: recording {len(missing)} of {len(records)} crops")
        for i, r in enumerate(missing, start=1):
            store.put(engine.engine_id, r.sha256, engine.run((EVALSET_DIR / r.file).read_bytes()))
            if i % 10 == 0 or i == len(missing):
                print(f"  {i}/{len(missing)}", flush=True)
    return 0


def run_evaluation() -> int:
    """Replay the recorded readings through every configuration and write the results."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    result = evaluate(ResponseStore(RESPONSES_DIR), EVALSET_DIR)
    report = to_markdown(result)
    (DOCS_DIR / "assets").mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / "eval_results.md").write_text(report, encoding="utf-8")
    (DOCS_DIR / "assets" / "eval_results.json").write_text(
        json.dumps(result, indent=1), encoding="utf-8"
    )
    print(report)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate-evalset":
        try:
            records = build_evalset(EVALSET_DIR, force=args.force)
        except FileExistsError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        print(f"wrote {len(records)} crops and manifest.json to {EVALSET_DIR}")
        return 0
    if args.command == "demo":
        names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
        config = args.config or load_settings().engine_config.value
        return run_demo(names, args.reader, config)
    if args.command == "record":
        return record_readings(args.engines)
    if args.command == "evaluate":
        return run_evaluation()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
