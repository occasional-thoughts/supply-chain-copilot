"""Tests for the mock ERP service."""

import pytest
from fastapi.testclient import TestClient

from mock_erp.app import create_app

from .conftest import ERP_HEADERS


def test_health_needs_no_key(erp):
    assert erp.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/meta", "/items", "/suppliers", "/bom", "/orders", "/inventory", "/receipts", "/orders/SO-00001"])
def test_every_data_endpoint_rejects_a_missing_key(erp, path):
    response = erp.get(path)
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": "missing or invalid API key"}}


def test_a_wrong_key_is_rejected(erp):
    assert erp.get("/orders", headers={"X-API-Key": "nope"}).status_code == 401


def test_orders_are_paginated_with_totals(erp):
    body = erp.get("/orders", headers=ERP_HEADERS, params={"page": 1, "page_size": 50}).json()
    assert len(body["data"]) == 50
    assert body["total"] == 2084
    assert body["total_pages"] == 42  # 2084 / 50, rounded up
    last = erp.get("/orders", headers=ERP_HEADERS, params={"page": 42, "page_size": 50}).json()
    assert len(last["data"]) == 2084 - 41 * 50


def test_a_page_beyond_the_end_is_empty_not_an_error(erp):
    body = erp.get("/orders", headers=ERP_HEADERS, params={"page": 999, "page_size": 100}).json()
    assert body["data"] == [] and body["total"] == 2084


def test_pagination_limits_are_enforced(erp):
    for params in ({"page": 0}, {"page_size": 0}, {"page_size": 501}):
        response = erp.get("/orders", headers=ERP_HEADERS, params=params)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


def test_paging_through_everything_returns_every_order_exactly_once(erp):
    seen = []
    page = 1
    while True:
        body = erp.get("/orders", headers=ERP_HEADERS, params={"page": page, "page_size": 300}).json()
        seen += [o["id"] for o in body["data"]]
        if page >= body["total_pages"]:
            break
        page += 1
    assert len(seen) == 2084 and len(set(seen)) == 2084


def test_orders_can_be_filtered(erp):
    body = erp.get("/orders", headers=ERP_HEADERS, params={"item_id": "FG-001", "page_size": 500}).json()
    assert body["total"] > 0 and all(o["item_id"] == "FG-001" for o in body["data"])

    window = erp.get("/orders", headers=ERP_HEADERS, params={"due_from": "2027-02-01", "due_to": "2027-02-07", "page_size": 500}).json()
    assert window["total"] > 0 and all("2027-02-01" <= o["due_date"] <= "2027-02-07" for o in window["data"])

    soon = erp.get("/orders", headers=ERP_HEADERS, params={"status": "due_soon", "page_size": 500}).json()
    assert soon["total"] > 0 and all(o["status"] == "due_soon" for o in soon["data"])


def test_unknown_status_filter_is_a_clear_422(erp):
    response = erp.get("/orders", headers=ERP_HEADERS, params={"status": "bogus"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_filter"


def test_bad_date_filter_is_a_422_that_names_the_field(erp):
    response = erp.get("/orders", headers=ERP_HEADERS, params={"due_from": "not-a-date"})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "query.due_from"


def test_single_order_and_not_found(erp):
    assert erp.get("/orders/SO-00001", headers=ERP_HEADERS).json()["id"] == "SO-00001"
    missing = erp.get("/orders/SO-99999", headers=ERP_HEADERS)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "order_not_found"


def test_inventory_and_receipts(erp):
    item = erp.get("/inventory/RM-001", headers=ERP_HEADERS).json()
    assert item["item_id"] == "RM-001" and item["on_hand"] >= 0
    assert erp.get("/inventory/NOPE", headers=ERP_HEADERS).status_code == 404
    assert erp.get("/receipts", headers=ERP_HEADERS).json()["total"] > 0
    low = erp.get("/inventory", headers=ERP_HEADERS, params={"below_safety_stock": True}).json()
    assert all(row["below_safety_stock"] for row in low["data"])


def test_unknown_route_uses_the_standard_error_format(erp):
    response = erp.get("/nothing-here", headers=ERP_HEADERS)
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_app_refuses_to_start_without_a_key(monkeypatch, dataset):
    monkeypatch.delenv("ERP_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ERP_API_KEY"):
        create_app(dataset=dataset)


def test_unexpected_errors_do_not_leak_details(dataset):
    app = create_app(dataset=dataset, api_key="k")

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret database password is hunter2")

    response = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 500
    assert "hunter2" not in response.text
    assert response.json()["error"]["code"] == "internal_error"
