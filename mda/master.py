"""Master data in the database (plan 4 "기준 데이터"; RULES.md 4).

* ``load_master(world, initial=None)`` writes a world, with a case's initial state added
  (``mda run-case``), into an empty database in one transaction and returns the
  ``master_version``. It refuses (``MasterLoadError``, nothing written) a database that
  already has master data or documents, an initial state ``initial_state_errors`` finds
  fault with, and master data ``MasterSnapshot`` cannot compute with.
* ``master_snapshot()`` reads the tables back into a ``MasterSnapshot``. It checks that
  the content still has the hash recorded at loading (``MasterDataError`` otherwise), so
  rows changed after loading are not reconciled with.

``master_version`` is the SHA-256 of ``MasterSnapshot.canonical()``
(``mda.reconcile_inputs``): the same value ``reconcile`` puts in ``input_hashes.master``.
The order of the rows means nothing to it (the canonical content sorts them).

The tables hold the contract's shapes with their natural keys as text, so a world written
and read back is the same ``WorldFile`` (``mda/models.py``).
"""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from mdcontract.case import InitialState
from mdcontract.world import WorldFile

from mda.canonical import sha256_json
from mda.case_files import master_data_problems
from mda.models import (
    Company,
    Document,
    Item,
    ItemAlias,
    MasterVersion,
    PackConversion,
    Partner,
    PriceList,
    PurchaseOrder,
    PurchaseOrderLine,
    Tolerance,
    UnitAlias,
)
from mda.reconcile_inputs import MasterSnapshot

__all__ = [
    "MasterDataError",
    "MasterLoadError",
    "load_master",
    "master_snapshot",
    "master_version",
]

_MASTER_MODELS = (
    MasterVersion,
    Company,
    Partner,
    Item,
    PackConversion,
    UnitAlias,
    ItemAlias,
    PriceList,
    PurchaseOrder,
    PurchaseOrderLine,
    Tolerance,
)


class MasterLoadError(ValueError):
    """The master data was not loaded; nothing was written."""


class MasterDataError(RuntimeError):
    """The master data in the database is missing or no longer what was loaded."""


def _is_empty() -> bool:
    """No master data row and no document (plan 4: "적재는 빈 DB에만 한다")."""
    return not Document.objects.exists() and not any(
        model.objects.exists() for model in _MASTER_MODELS
    )


def _write(world: WorldFile) -> None:
    Company.objects.create(biz_no=world.company.biz_no, name=world.company.name)
    Partner.objects.bulk_create(
        Partner(biz_no=p.biz_no, name=p.name, is_customer=p.is_customer, is_supplier=p.is_supplier)
        for p in world.partners
    )
    Item.objects.bulk_create(
        Item(code=i.code, name=i.name, spec=i.spec, base_unit=i.base_unit) for i in world.items
    )
    PackConversion.objects.bulk_create(
        PackConversion(item=c.item, unit=c.unit, per_base=c.per_base)
        for c in world.pack_conversions
    )
    UnitAlias.objects.bulk_create(UnitAlias(raw=a.raw, unit=a.unit) for a in world.unit_aliases)
    ItemAlias.objects.bulk_create(
        ItemAlias(partner=a.partner, partner_code=a.partner_code, item=a.item)
        for a in world.item_aliases
    )
    PriceList.objects.bulk_create(
        PriceList(
            partner=r.partner,
            item=r.item,
            unit=r.unit,
            unit_price=r.unit_price,
            valid_from=r.valid_from,
            valid_to=r.valid_to,
        )
        for r in world.price_lists
    )
    for order in world.purchase_orders:
        row = PurchaseOrder.objects.create(
            number=order.number,
            partner=order.partner,
            order_date=order.order_date,
            closed=order.closed,
        )
        PurchaseOrderLine.objects.bulk_create(
            PurchaseOrderLine(
                order=row,
                line_no=line.line_no,
                item=line.item,
                unit=line.unit,
                qty=line.qty,
                unit_price=line.unit_price,
                due_date=line.due_date,
                initial_received_qty=line.initial_received_qty,
            )
            for line in order.lines
        )
    Tolerance.objects.bulk_create(
        Tolerance(kind=t.kind.value, partner=t.partner, item=t.item, pct=t.pct, abs=t.abs)
        for t in world.tolerances
    )


def load_master(world: WorldFile, initial: InitialState | None = None) -> str:
    """Load ``world`` with ``initial`` added into an empty database; return the
    ``master_version``. Raises ``MasterLoadError`` and writes nothing when the database is
    not empty or the data cannot be used (``mda.case_files.master_data_problems``)."""
    problems = master_data_problems(world, initial)
    if problems:
        raise MasterLoadError("; ".join(problems))
    snapshot = MasterSnapshot.from_world(world, initial)
    version = sha256_json(snapshot.canonical())
    with transaction.atomic():
        if not _is_empty():
            raise MasterLoadError(
                "the database already has master data or documents (load into an empty one)"
            )
        _write(snapshot.world)
        MasterVersion.objects.create(sha256=version)
    return version


def master_version() -> str | None:
    """The recorded ``master_version``, or None before loading."""
    return MasterVersion.objects.values_list("sha256", flat=True).first()


def _read_world() -> WorldFile:
    companies = list(Company.objects.order_by("id")[:2])
    if len(companies) != 1:
        raise MasterDataError(f"expected one company row, found {len(companies)}")
    (company,) = companies
    lines: defaultdict[int, list[dict[str, object]]] = defaultdict(list)
    for line in PurchaseOrderLine.objects.order_by("id"):
        lines[line.order_id].append(
            {
                "line_no": line.line_no,
                "item": line.item,
                "unit": line.unit,
                "qty": line.qty,
                "unit_price": line.unit_price,
                "due_date": line.due_date,
                "initial_received_qty": line.initial_received_qty,
            }
        )
    data: dict[str, object] = {
        "company": {"biz_no": company.biz_no, "name": company.name},
        "partners": [
            {
                "biz_no": p.biz_no,
                "name": p.name,
                "is_customer": p.is_customer,
                "is_supplier": p.is_supplier,
            }
            for p in Partner.objects.order_by("id")
        ],
        "items": [
            {"code": i.code, "name": i.name, "spec": i.spec, "base_unit": i.base_unit}
            for i in Item.objects.order_by("id")
        ],
        "pack_conversions": [
            {"item": c.item, "unit": c.unit, "per_base": c.per_base}
            for c in PackConversion.objects.order_by("id")
        ],
        "unit_aliases": [{"raw": a.raw, "unit": a.unit} for a in UnitAlias.objects.order_by("id")],
        "item_aliases": [
            {"partner": a.partner, "partner_code": a.partner_code, "item": a.item}
            for a in ItemAlias.objects.order_by("id")
        ],
        "price_lists": [
            {
                "partner": r.partner,
                "item": r.item,
                "unit": r.unit,
                "unit_price": r.unit_price,
                "valid_from": r.valid_from,
                "valid_to": r.valid_to,
            }
            for r in PriceList.objects.order_by("id")
        ],
        "purchase_orders": [
            {
                "number": o.number,
                "partner": o.partner,
                "order_date": o.order_date,
                "closed": o.closed,
                "lines": lines[o.pk],
            }
            for o in PurchaseOrder.objects.order_by("id")
        ],
        "tolerances": [
            {"kind": t.kind, "partner": t.partner, "item": t.item, "pct": t.pct, "abs": t.abs}
            for t in Tolerance.objects.order_by("id")
        ],
    }
    return WorldFile.model_validate(data)


def master_snapshot() -> MasterSnapshot:
    """The master data as ``reconcile`` takes it. Raises ``MasterDataError`` before loading,
    or when the content's hash is no longer the recorded ``master_version``."""
    recorded = master_version()
    if recorded is None:
        raise MasterDataError("no master data has been loaded")
    snapshot = MasterSnapshot(_read_world())
    if sha256_json(snapshot.canonical()) != recorded:
        raise MasterDataError("the master data changed after it was loaded")
    return snapshot
