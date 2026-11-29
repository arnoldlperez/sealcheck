"""Command-line entry point: `uv run sealcheck <command>`."""

from __future__ import annotations

import argparse
import logging
import sys

from sealcheck import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI. Subcommands are added as each build step lands."""
    parser = argparse.ArgumentParser(prog="sealcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"sealcheck {__version__}")
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
