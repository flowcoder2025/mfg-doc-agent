"""The cost ledger file and the price table (plan 5.10, 12 K51; docs/cost.md)."""

import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from mda import cost

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_prices_of_the_configured_model() -> None:
    prices = cost.PRICES_PER_MILLION["claude-opus-5-5"]
    assert (prices.input, prices.output) == (Fraction(4), Fraction(20))
    usage = {"input_tokens": 7797, "output_tokens": 2360}
    assert cost.usd_for("claude-opus-5-5", usage) == Fraction(78388, 1_000_000)
    # Thinking tokens are part of output_tokens and are not added again.
    assert cost.usd_for("claude-opus-5-5", usage | {"thinking_tokens": 100}) == Fraction(
        78388, 1_000_000
    )
    cached = {"cache_creation_input_tokens": 1000, "cache_read_input_tokens": 1000}
    assert cost.usd_for("claude-opus-5-5", cached) == Fraction(5200, 1_000_000)


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (Fraction(0), "0"),
        (Fraction(150), "150"),
        (Fraction(39, 100), "0.39"),
        (Fraction(78388, 1_000_000), "0.078388"),
        (Fraction(1, 5_000_000), "0.0000002"),
        (Fraction(1, 2), "0.5"),
    ],
)
def test_usd_text_is_exact(amount: Fraction, text: str) -> None:
    assert cost.usd_text(amount) == text
    assert cost.parse_usd(text) == amount


def test_usd_text_refuses_what_has_no_short_decimal() -> None:
    with pytest.raises(ValueError, match="decimal"):
        cost.usd_text(Fraction(1, 3))
    with pytest.raises(ValueError, match="negative"):
        cost.usd_text(Fraction(-1))


@pytest.mark.parametrize("value", [0.39, 1, "-1", "1e3", ".5", "1.", "01", " 1", "NaN", None, True])
def test_usd_must_be_decimal_text(value: object) -> None:
    with pytest.raises(ValueError, match="decimal text"):
        cost.parse_usd(value)


def test_parse_ledger_sums_and_names_the_bad_line() -> None:
    text = '{"usd": "0.39", "source": "WI-002"}\n\n{"usd": "1.5"}\n'
    assert cost.parse_ledger(text) == Fraction("1.89")
    with pytest.raises(cost.LedgerError, match="line 3"):
        cost.parse_ledger('{"usd": "1"}\n\n[]\n')
    with pytest.raises(cost.LedgerError, match="line 1"):
        cost.parse_ledger('{"usd": 1.5}\n')
    with pytest.raises(cost.LedgerError, match="line 2 is not JSON"):
        cost.parse_ledger('{"usd": "1"}\n{"usd": \n')


def test_from_env_needs_an_absolute_path() -> None:
    with pytest.raises(cost.LedgerError, match="not set"):
        cost.CostLedger.from_env({})
    with pytest.raises(cost.LedgerError, match="absolute"):
        cost.CostLedger.from_env({cost.LEDGER_ENV: "ledger.jsonl"})
    ledger = cost.CostLedger.from_env({cost.LEDGER_ENV: "/somewhere/ledger.jsonl"})
    assert ledger.path == Path("/somewhere/ledger.jsonl")


def test_append_adds_and_returns_the_total(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b"")
    ledger = cost.CostLedger(path)
    assert ledger.total() == 0
    assert ledger.append({"usd": "0.39", "note": "값"}) == Fraction("0.39")
    # A hand-written line without its newline is completed before the next line.
    with path.open("a", encoding="utf-8") as f:
        f.write('{"usd": "1"}')
    assert ledger.append({"usd": "0.11"}) == Fraction("1.5")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["usd"] for line in lines] == ["0.39", "1", "0.11"]
    assert json.loads(lines[0])["note"] == "값"
    with pytest.raises(cost.LedgerError, match="not a ledger line"):
        ledger.append({"usd": 1})
    assert ledger.total() == Fraction("1.5")


def test_a_missing_ledger_is_never_created(tmp_path: Path) -> None:
    """K51: without the ledger nothing is called. A ledger file that is not there
    is an error for reading and for appending, and no empty one appears (an empty
    one would start the total again from 0)."""
    path = tmp_path / "ledger.jsonl"
    ledger = cost.CostLedger(path)
    with pytest.raises(cost.LedgerError, match="does not exist"):
        ledger.total()
    with pytest.raises(cost.LedgerError, match="does not exist"):
        ledger.append({"usd": "1"})
    assert not path.exists()
    with pytest.raises(cost.LedgerError, match="does not exist"):
        cost.CostLedger(tmp_path / "missing" / "ledger.jsonl").total()


def test_a_bad_earlier_line_does_not_keep_a_cost_off_the_record(tmp_path: Path) -> None:
    """The line is appended before the lines already there are read: a bad earlier
    line makes the total unknown, but this cost is on the ledger."""
    path = tmp_path / "ledger.jsonl"
    path.write_text("garbage\n", encoding="utf-8")
    with pytest.raises(cost.LedgerTotalUnknown, match="line 1"):
        cost.CostLedger(path).append({"usd": "1"})
    assert path.read_text(encoding="utf-8").splitlines()[1] == '{"usd": "1"}'
    with pytest.raises(cost.LedgerError, match="line 1"):
        cost.CostLedger(path).total()


def test_a_line_whose_sync_failed_may_be_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R6: the whole line was written, then syncing it failed. The error says the
    line may be there (it is), unlike a line that could not be written at all."""
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b"")

    def fail(fd: int) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(cost, "flush_to_disk", fail)
    with pytest.raises(cost.LedgerWriteUncertain, match="written but not synced"):
        cost.CostLedger(path).append({"usd": "1", "request_id": "req_x"})
    assert json.loads(path.read_text(encoding="utf-8"))["request_id"] == "req_x"


APPENDER = """
import sys
from pathlib import Path
from mda.cost import CostLedger
ledger = CostLedger(Path(sys.argv[1]))
for n in range(int(sys.argv[3])):
    ledger.append({"usd": "0.001", "writer": sys.argv[2], "n": n, "pad": "x" * 3000})
"""


def test_processes_appending_together_lose_and_mix_no_line(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b"")
    writers, each = 4, 40
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", APPENDER, str(path), f"w{w}", str(each)], cwd=REPO_ROOT
        )
        for w in range(writers)
    ]
    for proc in procs:
        assert proc.wait(timeout=120) == 0
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == writers * each
    for w in range(writers):
        assert sorted(r["n"] for r in rows if r["writer"] == f"w{w}") == list(range(each))
    assert cost.CostLedger(path).total() == Fraction(writers * each, 1000)
