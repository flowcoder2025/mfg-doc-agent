"""The log of a request that failed with a 500 (``LOGGING`` in ``mda/settings.py``)."""

import logging
import traceback
from types import TracebackType


class WithoutValues(logging.Formatter):
    """The traceback with the exception types and without their messages. A message can quote
    what it failed on: a value read from a document (pydantic does), a reason, a form field.
    The frames show file, line, function and source text, never a variable's value."""

    def formatException(  # the name is logging.Formatter's
        self,
        ei: tuple[type[BaseException], BaseException, TracebackType | None]
        | tuple[None, None, None],
    ) -> str:
        parts: list[str] = []
        error = ei[1]
        seen: set[int] = set()  # the causes can go round in a circle
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            frames = "".join(traceback.format_tb(error.__traceback__))
            kind = type(error)
            parts.append(f"{frames}{kind.__module__}.{kind.__qualname__} (message left out)")
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        return "\ncaused by or raised while handling:\n".join(parts)
