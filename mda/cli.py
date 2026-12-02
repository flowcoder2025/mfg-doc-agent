"""The ``mda`` command.

``extract-batch`` (docs/JOBS.md), ``load-master`` and ``run-case``
(docs/RUN_CASE.md).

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

``mda run-case <case input folder> --level clean|scan --config <file> --out
<folder> [--oracle <folder>] [--oracle-before-last]``: the same conventions, plus
exit code 3 for a case with an approve or hold step (WI-011) and 4 for a case
input that cannot run; both write nothing (docs/RUN_CASE.md has the table). When
a document is to be read by the external extractor (no ``--oracle``, or the
last document with ``--oracle-before-last``), the environment above is checked
first, with the same exit code 2. ``--oracle`` alone needs neither variable: a
given result's read calls no model and does not go through the cost gate
(``mda.run_case.given_read_config``).

``mda load-master <world.yaml>``: load the master data into the configured
database (``MDA_DATA_DIR``), which must have none and no documents. Exit 0
prints the ``master_version``; 1 when the database is not empty; 2 when the file
is not a usable world.
"""

import argparse
import os
import secrets
import signal
import stat
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import FrameType

from mdcontract.enums import Level

from mda import __version__

EXIT_BAD_INPUT = 4
EXIT_NOT_IMPLEMENTED = 3
EXIT_USAGE = 2
EXIT_FAILED = 1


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
    master = sub.add_parser(
        "load-master", help="load the master data (world) into an empty database"
    )
    master.add_argument("world_file", help="world.yaml (WorldFile)")
    case = sub.add_parser(
        "run-case", help="run one case input (initial state and steps) on a fresh database"
    )
    case.add_argument("case_dir", help="folder with case_input.yaml and docs/<doc_id>/p<n>.png")
    case.add_argument("--level", required=True, choices=[level.value for level in Level])
    case.add_argument("--config", required=True, help="extractor configuration (JSON)")
    case.add_argument("--out", required=True, help="output folder (a path that does not exist)")
    case.add_argument("--oracle", help="folder with <doc_id>.json extraction results")
    case.add_argument(
        "--oracle-before-last",
        action="store_true",
        help="read only the last process step's document; take the others from --oracle",
    )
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


SIGTERM_EXIT = 128 + signal.SIGTERM


def _stop(signum: int, frame: FrameType | None) -> None:
    """The SIGTERM handler while a command runs: ignore any further SIGTERM (the cleanup
    that follows must not be cut short), then end like an interrupt."""
    del frame
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(128 + signum)


@contextmanager
def _exit_on_sigterm() -> Iterator[None]:
    """SIGTERM ends the command the way an interrupt does: ``SystemExit(143)`` unwinds
    the stack, so the temporary folder (its database and data folder) and a hidden staging
    folder next to ``--out`` are removed on the way out, and nothing is published. Once
    the cleanup has begun (``hold_off_sigterm``), SIGTERM is ignored, so it cannot stop a
    removal half way. The previous handler is restored afterwards."""
    try:
        previous = signal.signal(signal.SIGTERM, _stop)
    except ValueError:  # pragma: no cover - not the main thread: leave signals alone
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def hold_off_sigterm() -> None:
    """Called where a removal of the temporary or staging folder begins: while a command's
    SIGTERM handler is set (``_exit_on_sigterm``), SIGTERM is ignored from here on, so the
    removal is not cut short. The command ends right after; ``_exit_on_sigterm`` puts the
    previous handler back. Outside a command (a test calling ``publish``) nothing changes."""
    if signal.getsignal(signal.SIGTERM) is _stop:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)


@contextmanager
def _temporary_folder(prefix: str) -> Iterator[Path]:
    """A new temporary folder (from ``TMPDIR``), removed at the end, SIGTERM held off
    while it is removed."""
    holder = tempfile.TemporaryDirectory(prefix=prefix)
    try:
        yield Path(holder.name)
    finally:
        hold_off_sigterm()
        holder.cleanup()


def _setup_django(folder: Path) -> None:
    """Configure Django for this process on a fresh data folder and database."""
    import django
    from django.conf import settings

    if settings.configured:
        raise RuntimeError("this command sets up its own database; run it in a new process")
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
    with _temporary_folder("mda-extract-batch-") as tmp:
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


def load_master_command(world_file: Path) -> int:
    """``mda load-master``: the configured database (``mda.settings``, ``MDA_DATA_DIR``),
    migrated first, gets the world when it has no master data and no document."""
    from mda.case_files import master_data_problems, read_world_file

    try:
        world = read_world_file(world_file)
    except (OSError, ValueError) as error:
        print(f"mda load-master: {world_file.name}: {error}", file=sys.stderr)
        return EXIT_USAGE
    problems = master_data_problems(world, None)
    if problems:
        print(f"mda load-master: {'; '.join(problems)}", file=sys.stderr)
        return EXIT_USAGE
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mda.settings")
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from django.db import connections

    from mda.master import MasterLoadError, load_master

    try:
        Path(settings.DATA_DIR).mkdir(parents=True, exist_ok=True)
        # The system checks run as for any management command (mda.E001: the published
        # development secret key only with MDA_DEBUG=1).
        call_command("migrate", verbosity=0, interactive=False, skip_checks=False)
        version = load_master(world)
    except (OSError, CommandError, MasterLoadError) as error:
        print(f"mda load-master: {error}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        connections.close_all()
    print(f"mda load-master: master_version {version}")
    return 0


def run_case_command(args: argparse.Namespace) -> int:
    """``mda run-case``: every check that needs no database first (the exit codes 2, 3
    and 4 write nothing), then a new database in a temporary folder for the run."""
    from mda.case_files import (
        WORLD_FILE,
        CaseInputError,
        StepsNotImplemented,
        master_data_problems,
        oracle_mode,
        read_case,
        read_world_file,
    )
    from mda.config import ConfigError, build_extractor, load_config, require_environment

    name = "mda run-case"
    oracle_arg: str | None = args.oracle
    if args.oracle_before_last and oracle_arg is None:
        print(f"{name}: --oracle-before-last needs --oracle", file=sys.stderr)
        return EXIT_USAGE
    problem = output_problem(args.out)
    if problem is not None:
        print(f"{name}: --out: {problem}; nothing written", file=sys.stderr)
        return EXIT_USAGE
    out_dir = output_target(args.out)
    case_dir = Path(args.case_dir)
    oracle_dir = None if oracle_arg is None else Path(oracle_arg)
    for label, folder in (("the case input", case_dir), ("--oracle", oracle_dir)):
        if folder is not None and not folder.is_dir():
            print(f"{name}: {label} {folder.name} is not a folder", file=sys.stderr)
            return EXIT_USAGE
    try:
        config = load_config(Path(args.config))
    except ConfigError as error:
        print(f"{name}: {error}", file=sys.stderr)
        return EXIT_USAGE
    mode = oracle_mode(oracle_dir is not None, bool(args.oracle_before_last))
    try:
        files = read_case(case_dir, oracle_dir, mode)
    except StepsNotImplemented as error:
        print(f"{name}: {error}; nothing written", file=sys.stderr)
        return EXIT_NOT_IMPLEMENTED
    except CaseInputError as error:
        print(f"{name}: {error}; nothing written", file=sys.stderr)
        return EXIT_BAD_INPUT
    try:
        world = read_world_file(WORLD_FILE)
    except (OSError, ValueError) as error:
        print(f"{name}: the application's world file: {error}", file=sys.stderr)
        return EXIT_FAILED
    problems = master_data_problems(world, files.case.initial_state)
    if problems:
        print(f"{name}: initial_state: {'; '.join(problems)}; nothing written", file=sys.stderr)
        return EXIT_BAD_INPUT
    # The configured extractor reads a document unless every one is given (--oracle):
    # only then does it need its environment (the external one: the key and the cost
    # ledger), checked before anything is made, as for extract-batch.
    reads_some = len(files.oracle) < len(files.process_docs())
    try:
        if reads_some:
            require_environment(config)
        extractor = build_extractor(config) if reads_some else None
    except ConfigError as error:
        print(f"{name}: {error}; nothing called or written", file=sys.stderr)
        return EXIT_USAGE
    with _temporary_folder("mda-run-case-") as tmp:
        _setup_django(Path(tmp))
        from django.db import connections

        from mda.batch import app_commit
        from mda.run_case import RunCaseError, run_case

        try:
            output = run_case(
                files,
                world,
                config,
                extractor,
                out_dir,
                level=Level(args.level),
                commit=app_commit(),
            )
        except RunCaseError as error:
            print(f"{name}: {error}", file=sys.stderr)
            return EXIT_FAILED
        finally:
            connections.close_all()
    print(f"{name}: {len(output.steps)} steps")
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
        with _exit_on_sigterm():
            return extract_batch(batch_dir, Path(args.config), out_dir)
    if unknown:
        parser.error(f"unrecognized arguments: {' '.join(unknown)}")
    if command == "load-master":
        return load_master_command(Path(args.world_file))
    if command == "run-case":
        with _exit_on_sigterm():
            return run_case_command(args)
    print(f"mda {command}: unknown command", file=sys.stderr)
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
