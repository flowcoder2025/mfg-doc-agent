"""The ``mda`` command.

``extract-batch`` works (docs/JOBS.md). ``load-master`` and ``run-case`` are
placeholders that later work items fill in; until then they print "not
implemented" and exit with ``EXIT_NOT_IMPLEMENTED``.

``mda extract-batch <batch folder> --config <file> --out <folder>``: exit code 0
means the output folder is complete (``run.json`` and one ``doc-<id>.json`` per
document, failed reads included). The command needs no secret and no
application environment variable: it makes its own database and data folder in a
temporary folder (under ``TMPDIR``), ignores ``MDA_DATA_DIR`` and removes the
temporary folder when it ends. ``--out`` must be a path that does not exist (its
parent must be a folder); anything else is refused with exit code 2 before
anything is written.

The external extractor (``"extractor": "external"``) also needs
``ANTHROPIC_API_KEY`` and ``MDA_COST_LEDGER`` from the environment. Without the
key, with ``ANTHROPIC_CUSTOM_HEADERS`` or ``ANTHROPIC_LOG`` set, or with a ledger
that is not set, not absolute, not an existing file, or cannot be opened and read,
the command calls nothing, writes nothing and exits with 2
(``mda.config.require_environment``). The replay and
fake extractors need neither.
"""

import argparse
import os
import secrets
import stat
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from mda import __version__

EXIT_NOT_IMPLEMENTED = 3
EXIT_USAGE = 2
EXIT_FAILED = 1

PLACEHOLDER_COMMANDS: dict[str, str] = {
    "load-master": "load the master data (world) into an empty database",
    "run-case": "run one case input (initial state and steps) on a fresh database",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mda", description=__doc__)
    parser.add_argument("--version", action="version", version=f"mda {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    batch = sub.add_parser(
        "extract-batch", help="read documents only and write per-document results"
    )
    batch.add_argument("batch_dir", help="folder with <doc_id>/p<n>.png")
    batch.add_argument("--config", required=True, help="extractor configuration (JSON)")
    batch.add_argument("--out", required=True, help="output folder (a path that does not exist)")
    for name, help_text in PLACEHOLDER_COMMANDS.items():
        sub.add_parser(name, help=f"{help_text} (not implemented yet)")
    return parser


class OutputPathError(ValueError):
    pass


def output_target(out_dir: str | Path) -> Path:
    """The path ``--out`` names: its parent folder as the file system reaches it,
    joined with its last name. Raises ``OutputPathError``.

    The last name must be a real name (not ``.``, ``..`` or empty). The parent must
    exist and be a folder: it is found with the kernel's own walk (``os.stat``, so
    ``<link to a file>/..`` fails) and resolved strictly (``Path.resolve(strict=True)``:
    symbolic links followed before ``..``), and the two must be the same folder."""
    trimmed = os.fspath(out_dir).rstrip(os.sep)
    head, last = os.path.split(trimmed)
    if last in ("", ".", ".."):
        raise OutputPathError(
            f"the last name of --out must be the name of a new folder, not {last!r}"
        )
    parent_text = head or "."
    try:
        walked = os.stat(parent_text)
        parent = Path(parent_text).resolve(strict=True)
        resolved = os.stat(parent)
    except (OSError, RuntimeError) as error:
        raise OutputPathError(f"the parent of --out is not a reachable folder: {error}") from error
    same = (walked.st_dev, walked.st_ino) == (resolved.st_dev, resolved.st_ino)
    if not stat.S_ISDIR(walked.st_mode) or not same:
        raise OutputPathError("the parent of --out is not the folder its path names")
    return parent / last


def output_problem(out_dir: str | Path) -> str | None:
    """Why ``--out`` cannot be used, or ``None``. It must be a path that does not
    exist: anything there (a folder, empty or not, a file, a symbolic link, a
    broken link, the current folder under any spelling) is refused."""
    try:
        target = output_target(out_dir)
    except OutputPathError as error:
        return str(error)
    try:
        os.lstat(target)
    except FileNotFoundError:
        return None
    except OSError as error:
        return f"{target.name}: {error}"
    return f"{target.name} already exists (--out must be a path that does not exist)"


def _setup_django(folder: Path) -> None:
    """Configure Django for this process on a fresh data folder and database."""
    import django
    from django.conf import settings

    if settings.configured:
        raise RuntimeError("extract-batch sets up its own database; run it in a new process")
    os.environ["DJANGO_SETTINGS_MODULE"] = "mda.settings"
    os.environ["MDA_DATA_DIR"] = str(folder)
    # A key for this process only: the database lives as long as the command.
    os.environ["MDA_SECRET_KEY"] = secrets.token_urlsafe(48)
    os.environ.pop("MDA_DEBUG", None)
    django.setup()
    from django.core.management import call_command

    call_command("migrate", verbosity=0, interactive=False, skip_checks=False)


def extract_batch(batch_dir: Path, config_path: Path, out_dir: Path) -> int:
    from mda.config import ConfigError, build_extractor, load_config, require_environment

    try:
        config = load_config(config_path)
        require_environment(config)
        extractor = build_extractor(config)
    except ConfigError as error:
        print(f"mda extract-batch: {error}; nothing called or written", file=sys.stderr)
        return EXIT_USAGE
    with tempfile.TemporaryDirectory(prefix="mda-extract-batch-") as tmp:
        _setup_django(Path(tmp))
        from django.db import connections

        from mda.batch import BatchError, app_commit, run_extract_batch

        try:
            outputs = run_extract_batch(batch_dir, config, out_dir, extractor, app_commit())
        except BatchError as error:
            print(f"mda extract-batch: {error}", file=sys.stderr)
            return EXIT_FAILED
        finally:
            connections.close_all()
    failed = sum(1 for o in outputs if o.failure is not None)
    print(f"mda extract-batch: {len(outputs)} documents, {failed} failed reads")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args, unknown = parser.parse_known_args(argv)
    command: str | None = args.command
    if command is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    if command == "extract-batch":
        if unknown:
            parser.error(f"unrecognized arguments: {' '.join(unknown)}")
        problem = output_problem(args.out)
        if problem is not None:
            print(f"mda extract-batch: --out: {problem}; nothing written", file=sys.stderr)
            return EXIT_USAGE
        out_dir = output_target(args.out)
        batch_dir = Path(args.batch_dir)
        if not batch_dir.is_dir():
            print(f"mda extract-batch: {batch_dir.name} is not a folder", file=sys.stderr)
            return EXIT_USAGE
        return extract_batch(batch_dir, Path(args.config), out_dir)
    print(f"mda {command}: not implemented", file=sys.stderr)
    return EXIT_NOT_IMPLEMENTED


if __name__ == "__main__":
    raise SystemExit(main())
