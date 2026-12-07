"""A client for the (mock) ERP: pulls the customer's data over HTTP and builds a Dataset."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from copilot.models import (
    BomLine,
    CustomerOrder,
    Dataset,
    Item,
    ItemKind,
    ScheduledReceipt,
    Supplier,
)


MAX_PAGES = 200  # at 500 rows a page that is 100,000 rows per list; far more than any real answer, so a faulty or hostile ERP cannot keep us paging forever


class ErpError(Exception):
    """The ERP could not be reached or answered with an error."""


class ErpClient:
    def __init__(self, client: httpx.Client, api_key: str, page_size: int = 500) -> None:
        self._client = client
        self._headers = {"X-API-Key": api_key}
        self._page_size = page_size

    def ping(self) -> bool:
        try:
            return self._client.get("/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self._client.get(path, params=params, headers=self._headers, timeout=15)
        except httpx.HTTPError as exc:
            raise ErpError(f"could not reach the ERP: {exc}") from exc
        if response.status_code != 200:
            raise ErpError(f"ERP returned {response.status_code} for {path}")
        try:
            return response.json()
        except ValueError:
            raise ErpError(f"the ERP's answer for {path} is not JSON") from None

    def _all(self, path: str) -> list[dict[str, Any]]:
        """Read every page of a list endpoint."""
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            body = self._get(path, {"page": page, "page_size": self._page_size})
            rows.extend(body["data"])
            if page >= body["total_pages"]:
                return rows
            if page >= MAX_PAGES:
                raise ErpError(f"the ERP claims more than {MAX_PAGES} pages for {path}; refusing to read on")
            page += 1

    def load_dataset(self) -> Dataset:
        """Everything the planner needs. Whatever the ERP sends is untrusted: a malformed answer is an ErpError (which
        the API reports as a 503), never a crash, and the result is validated before it is used."""
        try:
            return self._load_dataset()
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ErpError(f"the ERP sent data in an unexpected shape ({type(exc).__name__}: {exc})") from exc

    def _load_dataset(self) -> Dataset:
        meta = self._get("/meta")
        suppliers = {
            d["id"]: Supplier(d["id"], d["name"], d["port"], d["country"], d["lead_time_days"])
            for d in self._all("/suppliers")
        }
        items = {
            d["id"]: Item(
                id=d["id"],
                name=d["name"],
                kind=ItemKind(d["kind"]),
                lead_time_days=d["lead_time_days"],
                lot_size=d["lot_size"],
                safety_stock=d["safety_stock"],
                supplier_id=d["supplier_id"],
                ship_mode=d["ship_mode"],
            )
            for d in self._all("/items")
        }
        ds = Dataset(
            plan_start=date.fromisoformat(meta["plan_start"]),
            suppliers=suppliers,
            items=items,
            bom=[BomLine(d["parent_id"], d["component_id"], d["qty_per"]) for d in self._all("/bom")],
            inventory={d["item_id"]: d["on_hand"] for d in self._all("/inventory")},
            customer_orders=[
                CustomerOrder(d["id"], d["customer"], d["item_id"], d["qty"], date.fromisoformat(d["due_date"]))
                for d in self._all("/orders")
            ],
            scheduled_receipts=[
                ScheduledReceipt(d["id"], d["item_id"], d["qty"], date.fromisoformat(d["due_date"]))
                for d in self._all("/receipts")
            ],
        )
        ds.validate()
        return ds
