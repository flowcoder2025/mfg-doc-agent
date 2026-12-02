"""Master data tables, ``load_master`` and ``master_snapshot`` (plan 4 기준 데이터), and the
``mda load-master`` command as a process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from mdcontract.case import InitialState
from mdcontract.world import WorldFile

from mda.canonical import sha256_json
from mda.case_files import WORLD_FILE, read_world_file
from mda.master import (
    MasterDataError,
    MasterLoadError,
    load_master,
    master_snapshot,
    master_version,
)
from mda.models import Item, MasterVersion, Partner, PurchaseOrder, PurchaseOrderLine, Tolerance
from mda.reconcile_inputs import MasterSnapshot
from tests.case_builders import INITIAL, read_given
from tests.extraction_builders import extraction
from tests.reconcile_builders import A, K, order_row, po_line_row, world

MDA = Path(sys.executable).parent / "mda"


def varied_world() -> WorldFile:
    """The test world with the values a round trip could lose: an empty spec, a price list
    row, a default tolerance row (partner and item null), an order line without due date."""
    data = world().model_dump(mode="json")
    data["items"].append({"code": "EX-400", "name": "캡", "spec": "", "base_unit": "EA"})
    data["pack_conversions"].append({"item": "EX-400", "unit": "EA", "per_base": "1"})
    data["price_lists"].append(
        {
            "partner": K,
            "item": "EX-100",
            "unit": "BOX",
            "unit_price": "11500.5",
            "valid_from": "2026-01-01",
            "valid_to": "2026-12-31",
        }
    )
    data["tolerances"].append(
        {"kind": "over", "partner": None, "item": None, "pct": "2", "abs": None}
    )
    line = po_line_row(1, "EX-400", "EA", "7", "300") | {"due_date": None}
    data["purchase_orders"].append(order_row("PO-9", A, "2026-10-30", [line], closed=True))
    return WorldFile.model_validate(data)


def test_world_and_initial_state_round_trip(app_db: Path) -> None:
    source = varied_world()
    version = load_master(source, INITIAL)
    expected = MasterSnapshot.from_world(source, INITIAL)
    assert version == sha256_json(expected.canonical())
    assert master_version() == version
    snapshot = master_snapshot()
    # The same tables in the same order, the initial state's order after the world's.
    assert snapshot.world == expected.world
    assert sha256_json(snapshot.canonical()) == version
    numbers = list(PurchaseOrder.objects.order_by("id").values_list("number", flat=True))
    assert numbers == ["PO-1", "PO-2", "PO-3", "PO-4", "PO-9", "PO-1001"]
    assert PurchaseOrderLine.objects.get(order__number="PO-9").due_date is None
    assert Tolerance.objects.filter(partner=None, item=None).count() == 1


def test_the_application_world_file_loads(app_db: Path) -> None:
    source = read_world_file(WORLD_FILE)
    version = load_master(source)
    assert version == sha256_json(MasterSnapshot(source).canonical())
    assert master_snapshot().world == source


def test_master_version_is_the_reconcile_master_hash(app_db: Path) -> None:
    from mda.review_inputs import reconcile_document

    version = load_master(world(), INITIAL)
    result = reconcile_document(read_given(extraction()).pk)
    assert result is not None
    assert result.input_hashes.master == version


def test_load_refuses_a_database_with_master_data(app_db: Path) -> None:
    load_master(world())
    before = (Partner.objects.count(), Item.objects.count(), MasterVersion.objects.count())
    with pytest.raises(MasterLoadError, match="empty"):
        load_master(world())
    assert (Partner.objects.count(), Item.objects.count(), MasterVersion.objects.count()) == before


def test_load_refuses_a_database_with_documents(app_db: Path) -> None:
    from mda.jobs import upload
    from mda.pages import UploadFile
    from tests.case_builders import page

    upload([UploadFile("p1.png", page())], actor="tester")
    with pytest.raises(MasterLoadError, match="empty"):
        load_master(world())
    assert MasterVersion.objects.count() == 0
    assert Partner.objects.count() == 0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        # K30: a number of the world.
        ({"number": "PO-1"}, "already exists"),
        # contract PR 2026-11-25: the partner exists and is a supplier.
        ({"partner": "9999999999"}, "not in the world"),
        ({"partner": K}, "not a supplier"),
    ],
)
def test_load_refuses_an_initial_state_that_does_not_fit(
    app_db: Path, change: dict[str, str], message: str
) -> None:
    order = order_row("PO-77", A, "2026-10-20", [po_line_row(1, "EX-100", "EA", "5", "1")])
    initial = InitialState.model_validate({"purchase_orders": [order | change], "price_lists": []})
    with pytest.raises(MasterLoadError, match=message):
        load_master(world(), initial)
    assert MasterVersion.objects.count() == 0
    assert PurchaseOrder.objects.count() == 0


def test_load_refuses_master_data_the_rules_cannot_compute_with(app_db: Path) -> None:
    data = world().model_dump(mode="json")
    data["pack_conversions"].append({"item": "EX-200", "unit": "BOX", "per_base": "0"})
    with pytest.raises(MasterLoadError, match="not positive"):
        load_master(WorldFile.model_validate(data))
    assert MasterVersion.objects.count() == 0


def price_row(partner: str, unit: str, start: str, end: str) -> dict[str, str]:
    return {
        "partner": partner,
        "item": "EX-100",
        "unit": unit,
        "unit_price": "1000",
        "valid_from": start,
        "valid_to": end,
    }


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        # 4장: periods of one partner and item do not overlap, both ends included.
        (
            [
                price_row(K, "EA", "2026-01-01", "2026-06-30"),
                price_row(K, "EA", "2026-06-30", "2026-12-31"),
            ],
            "overlaps",
        ),
        # 4장: a price list row's unit is the base unit or has a conversion.
        ([price_row(K, "GALLON", "2026-01-01", "2026-12-31")], "neither the base unit"),
    ],
    ids=["periods overlap in the world", "unit without conversion in the world"],
)
def test_load_refuses_price_lists_of_the_world_that_break_the_invariants(
    app_db: Path, rows: list[dict[str, str]], message: str
) -> None:
    data = world().model_dump(mode="json")
    data["price_lists"] = rows
    with pytest.raises(MasterLoadError, match=message):
        load_master(WorldFile.model_validate(data))
    assert MasterVersion.objects.count() == 0


def test_load_refuses_a_price_list_overlap_between_world_and_initial_state(app_db: Path) -> None:
    data = world().model_dump(mode="json")
    data["price_lists"] = [price_row(K, "EA", "2026-01-01", "2026-06-30")]
    initial = InitialState.model_validate(
        {"purchase_orders": [], "price_lists": [price_row(K, "BOX", "2026-06-01", "2026-12-31")]}
    )
    with pytest.raises(MasterLoadError, match="overlaps"):
        load_master(WorldFile.model_validate(data), initial)
    assert MasterVersion.objects.count() == 0
    # Back to back is no overlap.
    fits = InitialState.model_validate(
        {"purchase_orders": [], "price_lists": [price_row(K, "BOX", "2026-07-01", "2026-12-31")]}
    )
    load_master(WorldFile.model_validate(data), fits)


def test_rows_changed_after_loading_are_not_used(app_db: Path) -> None:
    load_master(world())
    Item.objects.filter(code="EX-100").update(spec="SUS304 3T")
    with pytest.raises(MasterDataError, match="changed"):
        master_snapshot()


def test_a_second_company_row_is_not_used(app_db: Path) -> None:
    from mda.models import Company

    load_master(world())
    Company.objects.create(biz_no="1111111111", name="딴회사")
    with pytest.raises(MasterDataError, match="one company"):
        master_snapshot()


def test_no_snapshot_before_loading(app_db: Path) -> None:
    assert master_version() is None
    with pytest.raises(MasterDataError, match="no master data"):
        master_snapshot()


# --- mda load-master as a process -------------------------------------------------------


def _env(data: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MDA_") and k != "DJANGO_SETTINGS_MODULE"
    }
    env["MDA_DATA_DIR"] = str(data)
    env["MDA_SECRET_KEY"] = "test-load-master-key-not-a-secret"
    return env


def _load(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(MDA), "load-master", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_load_master_command(tmp_path: Path) -> None:
    data = tmp_path / "data"
    env = _env(data)
    done = _load([str(WORLD_FILE)], env)
    assert done.returncode == 0, done.stderr
    expected = sha256_json(MasterSnapshot(read_world_file(WORLD_FILE)).canonical())
    assert done.stdout.strip() == f"mda load-master: master_version {expected}"
    assert (data / "mda.sqlite3").is_file()
    again = _load([str(WORLD_FILE)], env)
    assert again.returncode == 1
    assert "empty" in again.stderr


def test_load_master_runs_the_system_checks(tmp_path: Path) -> None:
    # No MDA_SECRET_KEY and no MDA_DEBUG: mda.E001 stops the command before loading.
    env = _env(tmp_path / "data")
    del env["MDA_SECRET_KEY"]
    done = _load([str(WORLD_FILE)], env)
    assert done.returncode == 1
    assert "mda.E001" in done.stderr
    assert "master_version" not in done.stdout


@pytest.mark.parametrize("content", ["company: [", "company: {biz_no: '1'}\n", ""])
def test_load_master_refuses_a_file_that_is_not_a_world(tmp_path: Path, content: str) -> None:
    bad = tmp_path / "world.yaml"
    bad.write_text(content, encoding="utf-8")
    data = tmp_path / "data"
    done = _load([str(bad)], _env(data))
    assert done.returncode == 2
    assert not data.exists()


def test_a_world_file_with_a_repeated_key_is_refused(tmp_path: Path) -> None:
    text = WORLD_FILE.read_text(encoding="utf-8")
    assert text.count("\npartners:") == 1
    # A second "partners:" table would replace the first without a word in plain PyYAML.
    repeated = tmp_path / "world.yaml"
    repeated.write_text(text + "\npartners: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate key 'partners'"):
        read_world_file(repeated)
    data = tmp_path / "data"
    done = _load([str(repeated)], _env(data))
    assert done.returncode == 2
    assert "duplicate key" in done.stderr
    assert not data.exists()


def test_a_world_file_with_a_merge_key_is_refused(tmp_path: Path) -> None:
    text = WORLD_FILE.read_text(encoding="utf-8")
    merged = tmp_path / "world.yaml"
    merged.write_text(text.replace("company:\n", "company:\n  <<: {extra: 1}\n", 1), "utf-8")
    done = _load([str(merged)], _env(tmp_path / "data"))
    assert done.returncode == 2
    assert "merge keys" in done.stderr


def test_a_world_file_with_overlapping_price_lists_is_refused(tmp_path: Path) -> None:
    source = read_world_file(WORLD_FILE).model_dump(mode="json")
    first = source["price_lists"][0]
    source["price_lists"].append(first | {"unit_price": "1"})
    bad = tmp_path / "world.yaml"
    bad.write_text(yaml.safe_dump(source, allow_unicode=True), encoding="utf-8")
    done = _load([str(bad)], _env(tmp_path / "data"))
    assert done.returncode == 2
    assert "overlaps" in done.stderr


def test_load_master_refuses_a_missing_file(tmp_path: Path) -> None:
    done = _load([str(tmp_path / "missing.yaml")], _env(tmp_path / "data"))
    assert done.returncode == 2
