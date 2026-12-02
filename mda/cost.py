"""The external extractor's cost ledger and ceiling (plan 5.9, 5.10, 12 K51).

The ledger is one JSONL file outside the database, shared by every ``mda`` run
and every worker. Its place is the environment variable ``MDA_COST_LEDGER`` (an
absolute path to a file that exists: the app never creates the ledger, so a wrong
path cannot start a new total from 0); it stands in for the ``CostLedger`` table
of plan 4 because
``mda extract-batch`` makes a new database for every run. Each line is a JSON
object whose ``usd`` is decimal text (``"0.39"``); the ledger total is the sum
of every line's ``usd``. Any other key is a note for people. A line a person
adds by hand needs only ``usd`` (docs/cost.md).

The read job layer (``mda.jobs``) reads the total just before it calls a
billable extractor and refuses the call at or above ``COST_CAP_USD``; after the
call it appends one line with the tokens the call used. Appends hold an
exclusive ``flock`` on the file and go out as one write, before the earlier lines
are read, so processes that share the file do not interleave or lose lines and a
bad earlier line does not keep a cost off the record. Reads hold a shared lock.

A line that is not a JSON object with a valid ``usd`` makes the ledger
unreadable (``LedgerError``): the job layer then refuses to call (fail closed).
Money is ``Fraction``, never a float.
"""

import fcntl
import json
import os
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from pydantic import JsonValue

LEDGER_ENV = "MDA_COST_LEDGER"
COST_CAP_USD = Fraction(150)
"""The ceiling (decision 1). A code value, not a configuration key: tests change it
in process; nothing else does."""
WARN_SHARE = Fraction(4, 5)
"""Above this share of the cap the job layer prints one notice to standard error."""

MILLION = 1_000_000
MAX_PLACES = 40


@dataclass(frozen=True)
class TokenPrices:
    """USD per million tokens."""

    input: Fraction
    output: Fraction
    cache_write: Fraction
    cache_read: Fraction


PRICES_PER_MILLION: dict[str, TokenPrices] = {
    # claude-api skill (model table cached 2026-11-03, read 2026-12-01): input 4,
    # output 20, cache reads 0.20 USD per million tokens. Cache writes are
    # charged at 1.25 times input (the skill's 5-minute rate); the extractor sets
    # no cache breakpoint, so they stay 0. Thinking tokens are part of
    # output_tokens and are not added again.
    "claude-opus-5-5": TokenPrices(
        input=Fraction(4),
        output=Fraction(20),
        cache_write=Fraction(5),
        cache_read=Fraction(1, 5),
    ),
}

# The usage keys that cost money, as the provider layer flattens them.
BILLED_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)

_USD_RE = re.compile(r"(0|[1-9][0-9]*)(\.[0-9]+)?")


class LedgerError(RuntimeError):
    """The ledger cannot be found, opened, read or written."""


class LedgerTotalUnknown(LedgerError):
    """A line was appended, but the lines already there do not read."""


class LedgerWriteUncertain(LedgerError):
    """The whole line was handed to the file, then a later step (syncing it to the
    disk) failed: the line may be in the ledger or not."""


def is_priced(model_id: str) -> bool:
    return model_id in PRICES_PER_MILLION


def billed_tokens(usage: Mapping[str, int] | None) -> bool:
    """Whether ``usage`` names any token that costs money."""
    return usage is not None and any(usage.get(key, 0) > 0 for key in BILLED_KEYS)


def usd_for(model_id: str, usage: Mapping[str, int]) -> Fraction:
    """The cost of ``usage`` for ``model_id``. Raises ``KeyError`` for a model
    without prices (the configuration refuses such a model first)."""
    prices = PRICES_PER_MILLION[model_id]
    amount = (
        prices.input * usage.get("input_tokens", 0)
        + prices.output * usage.get("output_tokens", 0)
        + prices.cache_write * usage.get("cache_creation_input_tokens", 0)
        + prices.cache_read * usage.get("cache_read_input_tokens", 0)
    )
    return amount / MILLION


def usd_text(amount: Fraction) -> str:
    """``amount`` as exact decimal text (``"0.078388"``). Raises ``ValueError`` for a
    negative amount or one that has no finite decimal form."""
    if amount < 0:
        raise ValueError("a cost is not negative")
    places = 0
    while (10**places) % amount.denominator != 0:
        places += 1
        if places > MAX_PLACES:
            raise ValueError(f"{amount} has no short decimal form")
    scaled = amount.numerator * 10**places // amount.denominator
    if places == 0:
        return str(scaled)
    digits = str(scaled).rjust(places + 1, "0")
    return f"{digits[:-places]}.{digits[-places:]}"


def parse_usd(value: object) -> Fraction:
    """A ledger line's ``usd``: decimal text such as ``"0.39"``. A JSON number is
    refused (it would be read as a float)."""
    if not isinstance(value, str) or _USD_RE.fullmatch(value) is None:
        raise ValueError('usd must be decimal text such as "0.39"')
    return Fraction(value)


def parse_ledger(text: str) -> Fraction:
    """The total of a ledger's text. Blank lines are skipped; any other line must be
    a JSON object with a valid ``usd``. Raises ``LedgerError`` naming the line."""
    total = Fraction(0)
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise LedgerError(f"line {number} is not JSON: {error}") from error
        if not isinstance(row, dict):
            raise LedgerError(f"line {number} is not a JSON object")
        try:
            total += parse_usd(row.get("usd"))
        except ValueError as error:
            raise LedgerError(f"line {number}: {error}") from error
    return total


class CostLedger:
    """The ledger file at ``path``. It must exist: it is never created here."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "CostLedger":
        """The ledger named by ``MDA_COST_LEDGER``. Raises ``LedgerError`` when the
        variable is missing, empty or not an absolute path."""
        env = os.environ if environ is None else environ
        value = env.get(LEDGER_ENV, "")
        if not value:
            raise LedgerError(f"{LEDGER_ENV} is not set")
        path = Path(value)
        if not path.is_absolute():
            raise LedgerError(f"{LEDGER_ENV} must be an absolute path")
        return cls(path)

    @contextmanager
    def _locked(self, operation: int) -> Iterator[int]:
        try:
            # No O_CREAT: a ledger that is not there is an error, never a new
            # empty ledger whose total would start again from 0 (K51).
            fd = os.open(self.path, os.O_RDWR | os.O_APPEND)
        except FileNotFoundError as error:
            raise LedgerError(
                "the cost ledger file does not exist (create it first, for example with"
                " a line of earlier spend)"
            ) from error
        except OSError as error:
            raise LedgerError(f"cannot open the cost ledger: {error.strerror}") from error
        try:
            fcntl.flock(fd, operation)
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _read_all(fd: int) -> bytes:
        os.lseek(fd, 0, os.SEEK_SET)
        chunks: list[bytes] = []
        while chunk := os.read(fd, 1 << 16):
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _decode(data: bytes) -> str:
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise LedgerError(f"the cost ledger is not UTF-8: {error}") from error

    def total(self) -> Fraction:
        """The sum of every line's ``usd``. Raises ``LedgerError``."""
        try:
            with self._locked(fcntl.LOCK_SH) as fd:
                data = self._read_all(fd)
        except OSError as error:
            raise LedgerError(f"cannot read the cost ledger: {error.strerror}") from error
        return parse_ledger(self._decode(data))

    def append(self, entry: Mapping[str, JsonValue]) -> Fraction:
        """Append ``entry`` as one line under an exclusive lock and return the new
        total. The entry must hold a valid ``usd``. The line is written before the
        lines already there are read, so a bad earlier line does not keep this cost
        off the record. Raises ``LedgerError`` when the line is not written (in full),
        ``LedgerWriteUncertain`` when it was written but syncing it failed (it may be
        there), and ``LedgerTotalUnknown`` when it is written but the total cannot be
        read."""
        line = ledger_line(entry)
        try:
            with self._locked(fcntl.LOCK_EX) as fd:
                data = self._read_all(fd)
                # A hand-edited last line without its newline gets one first.
                prefix = b"\n" if data and not data.endswith(b"\n") else b""
                payload = prefix + line.encode("utf-8") + b"\n"
                written = os.write(fd, payload)
                if written != len(payload):
                    raise LedgerError("the cost ledger line was written only in part")
                try:
                    flush_to_disk(fd)
                except OSError as error:
                    raise LedgerWriteUncertain(
                        f"the line was written but not synced to the disk: {error.strerror}"
                    ) from error
        except OSError as error:
            raise LedgerError(f"cannot write the cost ledger: {error.strerror}") from error
        try:
            before = parse_ledger(self._decode(data))
        except LedgerError as error:
            raise LedgerTotalUnknown(f"the line was written; the total: {error}") from error
        return before + parse_usd(entry["usd"])


def flush_to_disk(fd: int) -> None:
    """Sync an appended line to the disk (``os.fsync``)."""
    os.fsync(fd)


def ledger_line(entry: Mapping[str, JsonValue]) -> str:
    """The text of one ledger line (no newline): keys sorted, non-ASCII kept.
    Raises ``LedgerError`` for an entry without a valid ``usd``."""
    try:
        parse_usd(entry.get("usd"))
        return json.dumps(dict(entry), ensure_ascii=False, sort_keys=True, allow_nan=False)
    except ValueError as error:
        raise LedgerError(f"not a ledger line: {error}") from error
