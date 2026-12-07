"""A mock ERP: the customer's system of record, as a small separate web service.

In real life the Copilot would connect to a customer's ERP (SAP, Oracle...) and
pull orders, stock and open purchase orders over an API. This service plays that
role with synthetic data, so we can build and test the integration for real.

Run it (from the project folder):
    ERP_API_KEY=dev-erp-key .venv/bin/uvicorn mock_erp.app:app --port 8100
"""

from __future__ import annotations

import os
from datetime import date, timedelta

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel

from copilot.data import generate_dataset
from copilot.models import Dataset
from copilot.observability import install_observability
from copilot.web_common import (
    STANDARD_ERRORS,
    ApiError,
    ErrorResponse,
    Page,
    PageParams,
    install_error_handlers,
    paginate,
    require_api_key,
)

DUE_SOON_DAYS = 7


# ---- response shapes (these become the API documentation) -------------------


class ItemOut(BaseModel):
    id: str
    name: str
    kind: str
    lead_time_days: int
    lot_size: int
    safety_stock: int
    supplier_id: str | None
    ship_mode: str


class SupplierOut(BaseModel):
    id: str
    name: str
    port: str
    country: str
    lead_time_days: int


class BomLineOut(BaseModel):
    parent_id: str
    component_id: str
    qty_per: int


class OrderOut(BaseModel):
    id: str
    customer: str
    item_id: str
    qty: int
    due_date: date
    status: str  # "due_soon" if due within a week of the business date, otherwise "open"


class InventoryOut(BaseModel):
    item_id: str
    on_hand: int
    safety_stock: int
    below_safety_stock: bool


class ReceiptOut(BaseModel):
    id: str
    item_id: str
    qty: int
    due_date: date


class MetaOut(BaseModel):
    system: str
    plan_start: date
    counts: dict[str, int]


class HealthOut(BaseModel):
    status: str


# ---- the app -----------------------------------------------------------------


def create_app(dataset: Dataset | None = None, api_key: str | None = None) -> FastAPI:
    key = api_key or os.environ.get("ERP_API_KEY")
    if not key:
        raise RuntimeError("ERP_API_KEY is not set. Set it, or pass api_key=... when creating the app.")

    app = FastAPI(
        title="Mock ERP",
        version="1.0.0",
        description=(
            "A pretend customer ERP serving synthetic orders, stock and open purchase orders. "
            "All endpoints except /health need an X-API-Key header. Lists are paginated."
        ),
    )
    app.state.api_key = key
    app.state.dataset = dataset or generate_dataset(seed=42)
    install_error_handlers(app)
    install_observability(app, "mock-erp", os.environ.get("METRICS_TOKEN") or None)

    ds: Dataset = app.state.dataset
    protected = [Depends(require_api_key)]

    def status_of(due: date) -> str:
        return "due_soon" if due <= ds.plan_start + timedelta(days=DUE_SOON_DAYS) else "open"

    def order_out(o) -> OrderOut:
        return OrderOut(
            id=o.id, customer=o.customer, item_id=o.item_id, qty=o.qty, due_date=o.due_date,
            status=status_of(o.due_date),
        )

    @app.get("/health", response_model=HealthOut, tags=["system"])
    def health() -> HealthOut:
        """Is the service up? No API key needed."""
        return HealthOut(status="ok")

    @app.get("/meta", response_model=MetaOut, dependencies=protected, responses=STANDARD_ERRORS, tags=["system"])
    def meta() -> MetaOut:
        """The business date the data is planned from, and record counts."""
        return MetaOut(
            system="mock-erp",
            plan_start=ds.plan_start,
            counts={
                "items": len(ds.items),
                "suppliers": len(ds.suppliers),
                "bom_lines": len(ds.bom),
                "orders": len(ds.customer_orders),
                "receipts": len(ds.scheduled_receipts),
            },
        )

    @app.get("/items", response_model=Page[ItemOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["master data"])
    def list_items(
        params: PageParams = Depends(),
        kind: str | None = Query(None, description="finished, subassembly or raw"),
    ):
        items = [i for i in ds.items.values() if kind is None or i.kind.value == kind]
        rows = [ItemOut(**{**i.__dict__, "kind": i.kind.value}) for i in sorted(items, key=lambda i: i.id)]
        return paginate(rows, params)

    @app.get("/suppliers", response_model=Page[SupplierOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["master data"])
    def list_suppliers(params: PageParams = Depends()):
        return paginate([SupplierOut(**s.__dict__) for s in sorted(ds.suppliers.values(), key=lambda s: s.id)], params)

    @app.get("/bom", response_model=Page[BomLineOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["master data"])
    def list_bom(params: PageParams = Depends(), parent_id: str | None = Query(None)):
        lines = [BomLineOut(**b.__dict__) for b in ds.bom if parent_id is None or b.parent_id == parent_id]
        return paginate(lines, params)

    @app.get("/orders", response_model=Page[OrderOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["orders"])
    def list_orders(
        params: PageParams = Depends(),
        status: str | None = Query(None, description="open or due_soon"),
        item_id: str | None = None,
        customer: str | None = None,
        due_from: date | None = Query(None, description="Only orders due on or after this date"),
        due_to: date | None = Query(None, description="Only orders due on or before this date"),
    ):
        """Customer orders, filterable and paginated."""
        if status not in (None, "open", "due_soon"):
            raise ApiError(422, "invalid_filter", "status must be 'open' or 'due_soon'")
        rows = []
        for o in ds.customer_orders:
            if item_id and o.item_id != item_id:
                continue
            if customer and o.customer != customer:
                continue
            if due_from and o.due_date < due_from:
                continue
            if due_to and o.due_date > due_to:
                continue
            out = order_out(o)
            if status and out.status != status:
                continue
            rows.append(out)
        return paginate(rows, params)

    @app.get(
        "/orders/{order_id}", response_model=OrderOut, dependencies=protected,
        responses={**STANDARD_ERRORS, 404: {"model": ErrorResponse, "description": "No such order"}},
        tags=["orders"],
    )
    def get_order(order_id: str):
        for o in ds.customer_orders:
            if o.id == order_id:
                return order_out(o)
        raise ApiError(404, "order_not_found", f"order {order_id} does not exist")

    def inventory_row(item_id: str) -> InventoryOut:
        item = ds.items[item_id]
        on_hand = ds.inventory.get(item_id, 0)
        return InventoryOut(
            item_id=item_id, on_hand=on_hand, safety_stock=item.safety_stock,
            below_safety_stock=on_hand < item.safety_stock,
        )

    @app.get("/inventory", response_model=Page[InventoryOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["inventory"])
    def list_inventory(params: PageParams = Depends(), below_safety_stock: bool | None = None):
        rows = [inventory_row(i) for i in sorted(ds.items)]
        if below_safety_stock is not None:
            rows = [r for r in rows if r.below_safety_stock == below_safety_stock]
        return paginate(rows, params)

    @app.get(
        "/inventory/{item_id}", response_model=InventoryOut, dependencies=protected,
        responses={**STANDARD_ERRORS, 404: {"model": ErrorResponse, "description": "No such item"}},
        tags=["inventory"],
    )
    def get_inventory(item_id: str):
        if item_id not in ds.items:
            raise ApiError(404, "item_not_found", f"item {item_id} does not exist")
        return inventory_row(item_id)

    @app.get("/receipts", response_model=Page[ReceiptOut], dependencies=protected, responses=STANDARD_ERRORS, tags=["inventory"])
    def list_receipts(params: PageParams = Depends(), item_id: str | None = None):
        """Purchase orders already placed and on their way."""
        rows = [ReceiptOut(**r.__dict__) for r in ds.scheduled_receipts if item_id is None or r.item_id == item_id]
        return paginate(rows, params)

    return app


def _default_app() -> FastAPI:
    # Lets `uvicorn mock_erp.app:app` work. Importing this module without ERP_API_KEY set
    # (as the tests do) must not fail, so the real app is only built when the key exists.
    return create_app() if os.environ.get("ERP_API_KEY") else FastAPI(title="Mock ERP (not configured)")


app = _default_app()
