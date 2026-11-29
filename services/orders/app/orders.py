import hashlib
import json
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg

from app.models import OrderInput, OrderResponse


class OrderError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def read_order(connection: psycopg.Connection, order_id: UUID) -> OrderResponse:
    order = connection.execute(
        "SELECT id, created_at, status, currency, total FROM orders WHERE id = %s",
        (order_id,),
    ).fetchone()
    if order is None:
        raise OrderError(404, "order_not_found", "No encontramos ese pedido.")
    order["items"] = connection.execute(
        "SELECT product_id, sku, name, quantity, unit_price, subtotal "
        "FROM order_items WHERE order_id = %s ORDER BY product_id",
        (order_id,),
    ).fetchall()
    return OrderResponse.model_validate(order)


def create_order(connection: psycopg.Connection, request: OrderInput, key: UUID):
    quantities = {item.product_id: item.quantity for item in request.items}
    canonical = json.dumps(sorted(quantities.items()), separators=(",", ":"))
    request_hash = hashlib.sha256(canonical.encode()).hexdigest()
    lock_key = int.from_bytes(hashlib.sha256(key.bytes).digest()[:8], "big", signed=True)

    # Pedido, detalle y descuento de stock se confirman juntos o se revierten juntos.
    with connection.transaction():
        # Dos reintentos con la misma clave no pueden crear dos pedidos.
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
        existing = connection.execute(
            "SELECT id, request_hash FROM orders WHERE idempotency_key = %s", (key,)
        ).fetchone()
        if existing is not None:
            if existing["request_hash"] != request_hash:
                raise OrderError(409, "idempotency_conflict", "Esta solicitud ya se utilizó con otro carrito.")
            return read_order(connection, existing["id"]), False

        # El orden de bloqueo es siempre el mismo para reducir conflictos entre pedidos.
        products = connection.execute(
            "SELECT id, sku, name, price, currency, stock, active FROM products "
            "WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            (sorted(quantities),),
        ).fetchall()
        if len(products) != len(quantities) or any(not product["active"] for product in products):
            raise OrderError(409, "product_unavailable", "Un producto ya no está disponible. Revisá el carrito.")
        currencies = {product["currency"] for product in products}
        if len(currencies) != 1:
            raise OrderError(409, "mixed_currencies", "Los productos deben tener la misma moneda.")
        for product in products:
            if product["stock"] < quantities[product["id"]]:
                raise OrderError(409, "insufficient_stock", f'No hay stock suficiente de {product["name"]}.')

        # Los precios salen de PostgreSQL: el navegador solo envía IDs y cantidades.
        total = sum((product["price"] * quantities[product["id"]] for product in products), Decimal("0.00"))
        order_id = uuid4()
        connection.execute(
            "INSERT INTO orders (id, idempotency_key, request_hash, currency, total) "
            "VALUES (%s, %s, %s, %s, %s)",
            (order_id, key, request_hash, products[0]["currency"], total),
        )
        for product in products:
            quantity = quantities[product["id"]]
            connection.execute("UPDATE products SET stock = stock - %s WHERE id = %s", (quantity, product["id"]))
            connection.execute(
                "INSERT INTO order_items (order_id, product_id, sku, name, quantity, unit_price, subtotal) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (order_id, product["id"], product["sku"], product["name"], quantity, product["price"], product["price"] * quantity),
            )
        result = read_order(connection, order_id)
    return result, True
