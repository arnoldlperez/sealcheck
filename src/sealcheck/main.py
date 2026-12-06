"""Command-line entry point: `uv run sealcheck <command>`."""

from __future__ import annotations

import argparse
import io
import logging
import sys

from sealcheck import __version__
from sealcheck.config import PROJECT_ROOT
from sealcheck.render import build_evalset
from sealcheck.scenarios import SCENARIOS, Run

EVALSET_DIR = PROJECT_ROOT / "data" / "evalset"


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI."""
    parser = argparse.ArgumentParser(prog="sealcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"sealcheck {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    demo = commands.add_parser("demo", help="run acceptance scenarios S1-S6 end to end")
    demo.add_argument("scenario", nargs="?", default="all", choices=[*SCENARIOS, "all"])
    gen = commands.add_parser("generate-evalset", help="render the frozen synthetic crop set")
    gen.add_argument("--force", action="store_true", help="overwrite the frozen set")
    return parser


def run_demo(names: list[str]) -> int:
    """Run each scenario on its own in-memory database and print what a person would see."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # synthetic names include accents
    for name in names:
        run = Run()
        print(f"\n=== {SCENARIOS[name].__doc__}")
        print("    (extraction: oracle reader = synthetic ground truth)")
        SCENARIOS[name](run)
        for line in run.lines:
            print(line)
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
        return run_demo(list(SCENARIOS) if args.scenario == "all" else [args.scenario])
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
