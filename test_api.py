import os
os.environ["DATABASE_URL"] = "sqlite:///./test_inventory.db"
os.environ["API_KEY"] = "test-key"

from fastapi.testclient import TestClient
import pytest
from main import app
from database import engine, Base

Base.metadata.create_all(bind=engine)
client = TestClient(app)
HEADERS = {"x-api-key": "test-key"}


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_create_product():
    r = client.post("/products", json={
        "sku": "TEST-001",
        "name": "Test Product",
        "category": "Test",
        "cost": 100,
        "price": 150,
        "stock_qty": 20,
        "reorder_threshold": 5,
    }, headers=HEADERS)
    assert r.status_code == 201
    assert r.json()["sku"] == "TEST-001"


def test_duplicate_sku_rejected():
    r = client.post("/products", json={
        "sku": "TEST-001", "name": "X", "category": "X",
        "cost": 10, "price": 20, "stock_qty": 5, "reorder_threshold": 2,
    }, headers=HEADERS)
    assert r.status_code == 400


def test_low_stock_filter():
    r = client.get("/products?low_stock=true")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_order_creation_and_stock_decrement():
    p = client.post("/products", json={
        "sku": "TEST-ORD-1", "name": "Order Test", "category": "Test",
        "cost": 50, "price": 100, "stock_qty": 10, "reorder_threshold": 2,
    }, headers=HEADERS).json()

    r = client.post("/orders", json={
        "customer_id": "CUST-001",
        "items": [{"product_id": p["id"], "qty": 3}],
    }, headers=HEADERS)
    assert r.status_code == 201
    order = r.json()
    assert order["status"] == "pending"
    assert order["items"][0]["qty"] == 3

    # Stock should have decremented from 10 → 7
    updated = client.get("/products").json()
    match = [x for x in updated if x["id"] == p["id"]][0]
    assert match["stock_qty"] == 7


def test_order_insufficient_stock_rolls_back():
    p = client.post("/products", json={
        "sku": "TEST-ORD-2", "name": "Low Stock", "category": "Test",
        "cost": 50, "price": 100, "stock_qty": 2, "reorder_threshold": 1,
    }, headers=HEADERS).json()

    r = client.post("/orders", json={
        "customer_id": "CUST-002",
        "items": [{"product_id": p["id"], "qty": 5}],
    }, headers=HEADERS)
    assert r.status_code == 400

    # Stock must remain unchanged (rollback)
    updated = client.get("/products").json()
    match = [x for x in updated if x["id"] == p["id"]][0]
    assert match["stock_qty"] == 2


def test_status_transition_valid():
    p = client.post("/products", json={
        "sku": "TEST-ORD-3", "name": "Status Test", "category": "Test",
        "cost": 10, "price": 20, "stock_qty": 5, "reorder_threshold": 1,
    }, headers=HEADERS).json()

    order = client.post("/orders", json={
        "customer_id": "CUST-003",
        "items": [{"product_id": p["id"], "qty": 1}],
    }, headers=HEADERS).json()

    r = client.patch(f"/orders/{order['id']}/status",
                     json={"status": "shipped"}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "shipped"

    r2 = client.patch(f"/orders/{order['id']}/status",
                      json={"status": "delivered"}, headers=HEADERS)
    assert r2.status_code == 200
    assert r2.json()["status"] == "delivered"

    # Invalid transition: delivered → pending
    r3 = client.patch(f"/orders/{order['id']}/status",
                      json={"status": "pending"}, headers=HEADERS)
    assert r3.status_code == 400


def test_analytics_top_products():
    r = client.get("/analytics/top-products")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_analytics_stock_alerts():
    r = client.get("/analytics/stock-alerts")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_auth_required_for_create():
    r = client.post("/products", json={
        "sku": "NOAUTH-1", "name": "X", "category": "X",
        "cost": 1, "price": 2, "stock_qty": 1, "reorder_threshold": 0,
    })
    assert r.status_code == 401
