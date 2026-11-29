import logging
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

from app.db import get_connection
from app.models import OrderInput, OrderResponse
from app.orders import OrderError, create_order, read_order

app = FastAPI(title="Tienda Cloud - Pedidos", version="0.1.0")
logger = logging.getLogger("orders")
Database = Annotated[psycopg.Connection, Depends(get_connection)]


@app.exception_handler(OrderError)
async def order_error(_request: Request, error: OrderError):
    return JSONResponse(status_code=error.status, content={"detail": {"code": error.code, "message": error.message}})


@app.exception_handler(psycopg.Error)
async def database_error(_request: Request, error: psycopg.Error):
    logger.warning("Database request failed: %s", type(error).__name__)
    return JSONResponse(status_code=503, content={"detail": {"code": "database_unavailable", "message": "No pudimos consultar los pedidos. Volvé a intentar."}})


@app.get("/health/live", tags=["health"])
def live():
    return {"status": "ok", "service": "orders", "version": app.version}


@app.get("/health/ready", tags=["health"])
def ready(connection: Database):
    connection.execute("SELECT 1 FROM orders LIMIT 1")
    connection.execute("SELECT 1 FROM products LIMIT 1")
    return {"status": "ready", "service": "orders"}


@app.post("/orders", response_model=OrderResponse, status_code=201, tags=["orders"])
def post_order(
    request: OrderInput,
    response: Response,
    connection: Database,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
):
    order, created = create_order(connection, request, idempotency_key)
    response.status_code = 201 if created else 200
    return order


@app.get("/orders/{order_id}", response_model=OrderResponse, tags=["orders"])
def get_order(order_id: UUID, connection: Database):
    return read_order(connection, order_id)
