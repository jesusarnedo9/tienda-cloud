from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.db import CONNECTION_SETTINGS, get_connection
from app.main import app


@pytest.fixture(autouse=True)
def isolated_database_only():
    assert CONNECTION_SETTINGS["host"] == "test-db", "Estas pruebas solo pueden modificar la base test-db"


@pytest.fixture
def database():
    with psycopg.connect(**CONNECTION_SETTINGS) as connection:
        with connection.transaction(force_rollback=True):
            yield connection


@pytest.fixture
def client(database):
    def connection_override():
        yield database
    app.dependency_overrides[get_connection] = connection_override
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_connection, None)


@pytest.fixture
def products(database):
    return database.execute("SELECT id, price, stock FROM products WHERE active = TRUE ORDER BY id").fetchall()


def headers(key=None):
    return {"Idempotency-Key": str(key or uuid4())}


def payload(product, quantity=1):
    return {"items": [{"product_id": product["id"], "quantity": quantity}]}


def test_health(client):
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200


def test_order_uses_database_prices_and_reduces_stock(client, database, products):
    request = {"items": [{"product_id": products[0]["id"], "quantity": 2}, {"product_id": products[1]["id"], "quantity": 1}]}
    response = client.post("/orders", json=request, headers=headers())
    assert response.status_code == 201
    order = response.json()
    assert order["status"] == "created"
    assert Decimal(order["total"]) == products[0]["price"] * 2 + products[1]["price"]
    assert Decimal(order["items"][0]["unit_price"]) == products[0]["price"]
    stocks = database.execute("SELECT id, stock FROM products ORDER BY id").fetchall()
    assert stocks[0]["stock"] == products[0]["stock"] - 2
    assert stocks[1]["stock"] == products[1]["stock"] - 1
    assert client.get(f'/orders/{order["id"]}').json() == order


def test_same_request_key_returns_same_order_without_second_discount(client, database, products):
    key = headers()
    first = client.post("/orders", json=payload(products[0]), headers=key)
    second = client.post("/orders", json=payload(products[0]), headers=key)
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json() == second.json()
    stock = database.execute("SELECT stock FROM products WHERE id = %s", (products[0]["id"],)).fetchone()["stock"]
    assert stock == products[0]["stock"] - 1


def test_idempotency_key_cannot_be_reused_with_another_quantity(client, products):
    key = headers()
    assert client.post("/orders", json=payload(products[0]), headers=key).status_code == 201
    response = client.post("/orders", json=payload(products[0], 2), headers=key)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "idempotency_conflict"


def test_order_of_request_items_does_not_create_another_order(client, products):
    key = headers()
    request = {"items": [{"product_id": product["id"], "quantity": 1} for product in products[:2]]}
    first = client.post("/orders", json=request, headers=key)
    request["items"].reverse()
    second = client.post("/orders", json=request, headers=key)
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_insufficient_stock_leaves_all_products_and_orders_unchanged(client, database, products):
    before = database.execute("SELECT count(*) AS n FROM orders").fetchone()["n"]
    request = {"items": [{"product_id": products[0]["id"], "quantity": 1}, {"product_id": products[1]["id"], "quantity": products[1]["stock"] + 1}]}
    response = client.post("/orders", json=request, headers=headers())
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "insufficient_stock"
    assert database.execute("SELECT count(*) AS n FROM orders").fetchone()["n"] == before
    assert database.execute("SELECT stock FROM products WHERE id = %s", (products[0]["id"],)).fetchone()["stock"] == products[0]["stock"]


def test_unavailable_product_does_not_create_an_order(client):
    response = client.post("/orders", json={"items": [{"product_id": 2147483647, "quantity": 1}]}, headers=headers())
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "product_unavailable"


@pytest.mark.parametrize("items", [
    [], [{"product_id": 1, "quantity": 0}], [{"product_id": 1, "quantity": 100}],
    [{"product_id": 1, "quantity": -1}], [{"product_id": 1, "quantity": True}],
    [{"product_id": 1, "quantity": "1"}], [{"product_id": "1", "quantity": 1}],
    [{"product_id": 0, "quantity": 1}], [{"product_id": 1, "quantity": 1, "unit_price": "0.01"}],
    [{"product_id": 1, "quantity": 1}, {"product_id": 1, "quantity": 1}],
    [{"product_id": item + 1, "quantity": 1} for item in range(21)],
])
def test_invalid_cart_is_rejected(client, items):
    assert client.post("/orders", json={"items": items}, headers=headers()).status_code == 422


def test_missing_or_invalid_idempotency_key_is_rejected(client, products):
    assert client.post("/orders", json=payload(products[0])).status_code == 422
    assert client.post("/orders", json=payload(products[0]), headers={"Idempotency-Key": "invalid"}).status_code == 422


def test_browser_cannot_supply_order_total(client, products):
    request = payload(products[0])
    request["total"] = "0.01"
    assert client.post("/orders", json=request, headers=headers()).status_code == 422


def test_missing_and_invalid_order_identifiers(client):
    assert client.get(f"/orders/{uuid4()}").status_code == 404
    assert client.get("/orders/invalid").status_code == 422


def test_orders_account_has_only_required_table_permissions(database):
    result = database.execute(
        "SELECT current_user AS username, "
        "has_column_privilege(current_user, 'products', 'stock', 'UPDATE') AS stock_update, "
        "has_column_privilege(current_user, 'products', 'price', 'UPDATE') AS price_update, "
        "has_table_privilege(current_user, 'products', 'DELETE') AS product_delete, "
        "has_table_privilege(current_user, 'orders', 'INSERT') AS order_insert, "
        "has_table_privilege(current_user, 'orders', 'DELETE') AS order_delete, "
        "has_table_privilege(current_user, 'schema_migrations', 'SELECT') AS migration_read"
    ).fetchone()
    assert result["username"] == "orders_app"
    assert result["stock_update"] and result["order_insert"]
    assert not any(result[name] for name in ("price_update", "product_delete", "order_delete", "migration_read"))


def test_database_failure_returns_503_but_liveness_remains_200(client):
    previous = app.dependency_overrides[get_connection]
    def unavailable():
        raise psycopg.OperationalError("simulated failure")
    app.dependency_overrides[get_connection] = unavailable
    try:
        assert client.get("/health/ready").status_code == 503
        assert client.get("/health/live").status_code == 200
    finally:
        app.dependency_overrides[get_connection] = previous


def concurrent_orders(same_key):
    assert not app.dependency_overrides
    with psycopg.connect(**CONNECTION_SETTINGS) as connection:
        product = connection.execute("SELECT id, stock FROM products ORDER BY id DESC LIMIT 1").fetchone()
        connection.execute("UPDATE products SET stock = 3 WHERE id = %s", (product["id"],))
    shared_key = uuid4()
    request = payload(product)
    try:
        with TestClient(app) as client:
            def submit(_):
                return client.post("/orders", json=request, headers=headers(shared_key if same_key else uuid4()))
            with ThreadPoolExecutor(max_workers=6) as executor:
                responses = list(executor.map(submit, range(12)))
        with psycopg.connect(**CONNECTION_SETTINGS) as connection:
            remaining = connection.execute("SELECT stock FROM products WHERE id = %s", (product["id"],)).fetchone()["stock"]
        return responses, remaining
    finally:
        # Solo sobre test-db: restaurar el fixture para permitir repetir estas pruebas.
        with psycopg.connect(**CONNECTION_SETTINGS) as connection:
            connection.execute("UPDATE products SET stock = %s WHERE id = %s", (product["stock"], product["id"]))


def test_simultaneous_orders_never_sell_more_than_available_stock():
    responses, remaining = concurrent_orders(same_key=False)
    assert [response.status_code for response in responses].count(201) == 3
    assert [response.status_code for response in responses].count(409) == 9
    assert remaining == 0


def test_simultaneous_retries_create_only_one_order():
    responses, remaining = concurrent_orders(same_key=True)
    assert [response.status_code for response in responses].count(201) == 1
    assert [response.status_code for response in responses].count(200) == 11
    assert len({response.json()["id"] for response in responses}) == 1
    assert remaining == 2
