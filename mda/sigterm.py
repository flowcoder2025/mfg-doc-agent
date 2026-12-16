"""SIGTERM while an ``mda`` command runs (``docs/JOBS.md``, ``docs/RUN_CASE.md``).

The handler and the functions that set and check it live in this one module, not in
``mda/cli.py``: ``python -m mda.cli`` runs ``mda/cli.py`` as ``__main__``, a second copy
next to the ``mda.cli`` that ``mda.batch`` imports, and a handler defined there would not
be the one ``hold_off_sigterm`` looks for. Here there is one module object, whichever way
the command starts.
"""

import signal
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

__all__ = ["SIGTERM_EXIT", "exit_on_sigterm", "hold_off_sigterm"]

SIGTERM_EXIT = 128 + signal.SIGTERM


def _stop(signum: int, frame: FrameType | None) -> None:
    """The SIGTERM handler while a command runs: ignore any further SIGTERM (the cleanup
    that follows must not be cut short), then end like an interrupt."""
    del frame
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(128 + signum)


@contextmanager
def exit_on_sigterm() -> Iterator[None]:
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
    SIGTERM handler is set (``exit_on_sigterm``), SIGTERM is ignored from here on, so the
    removal is not cut short. The command ends right after; ``exit_on_sigterm`` puts the
    previous handler back. Outside a command (a test calling ``publish``) nothing changes."""
    if signal.getsignal(signal.SIGTERM) is _stop:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
