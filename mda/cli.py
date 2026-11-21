"""The ``mda`` command.

Only ``--version`` works today. The subcommands are placeholders that later
work items fill in; until then they print "not implemented" and exit with
``EXIT_NOT_IMPLEMENTED``.
"""

import argparse
import sys
from collections.abc import Sequence

from mda import __version__

EXIT_NOT_IMPLEMENTED = 3

PLACEHOLDER_COMMANDS: dict[str, str] = {
    "load-master": "load the master data (world) into an empty database",
    "extract-batch": "read documents only and write per-document results",
    "run-case": "run one case input (initial state and steps) on a fresh database",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mda", description=__doc__)
    parser.add_argument("--version", action="version", version=f"mda {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    for name, help_text in PLACEHOLDER_COMMANDS.items():
        sub.add_parser(name, help=f"{help_text} (not implemented yet)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args, _unknown = parser.parse_known_args(argv)
    command: str | None = args.command
    if command is None:
        parser.print_help(sys.stderr)
        return 2
    print(f"mda {command}: not implemented", file=sys.stderr)
    return EXIT_NOT_IMPLEMENTED


if __name__ == "__main__":
    raise SystemExit(main())
