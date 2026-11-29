from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.db import get_connection
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_liveness(client):
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["service"] == "catalog"


def test_readiness_uses_postgres(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_catalog_reads_products_from_postgres(client):
    response = client.get("/products")
    assert response.status_code == 200
    products = response.json()
    assert len(products) >= 2
    assert all(Decimal(p["price"]) > 0 and p["stock"] >= 0 for p in products)
    assert all(p["currency"] == "ARS" for p in products)


def test_pagination(client):
    first = client.get("/products", params={"limit": 1, "offset": 0}).json()
    second = client.get("/products", params={"limit": 1, "offset": 1}).json()
    assert len(first) == len(second) == 1
    assert first[0]["id"] < second[0]["id"]


def test_read_one_product(client):
    product = client.get("/products", params={"limit": 1}).json()[0]
    response = client.get(f"/products/{product['id']}")
    assert response.status_code == 200
    assert response.json() == product


def test_missing_product(client):
    assert client.get("/products/2147483647").status_code == 404


@pytest.mark.parametrize("url", [
    "/products?limit=0", "/products?limit=101", "/products?offset=-1",
    "/products/0", "/products/2147483648", "/products/not-an-id",
])
def test_invalid_input(client, url):
    assert client.get(url).status_code == 422


def test_database_failure_is_503_but_api_remains_alive(client):
    def unavailable():
        raise psycopg.OperationalError("simulated database failure")
    app.dependency_overrides[get_connection] = unavailable
    try:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Catalog temporarily unavailable"}
        assert client.get("/products").status_code == 503
        assert client.get("/health/live").status_code == 200
    finally:
        app.dependency_overrides.pop(get_connection, None)


def test_database_account_has_only_catalog_read_access():
    connections = get_connection()
    try:
        db = next(connections)
        permissions = db.execute(
            "SELECT current_user AS username, "
            "has_table_privilege(current_user, 'products', 'SELECT') AS can_read, "
            "has_table_privilege(current_user, 'products', 'INSERT') AS can_insert, "
            "has_table_privilege(current_user, 'products', 'UPDATE') AS can_update, "
            "has_table_privilege(current_user, 'products', 'DELETE') AS can_delete"
        ).fetchone()
        assert permissions["username"] == "catalog_app"
        assert permissions["can_read"]
        assert not any(permissions[name] for name in ("can_insert", "can_update", "can_delete"))
    finally:
        connections.close()
