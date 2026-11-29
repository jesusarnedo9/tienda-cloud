import logging
from decimal import Decimal
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import get_connection

app = FastAPI(title="Tienda Cloud - Catalogo", version="0.1.0")
logger = logging.getLogger("catalog")
Database = Annotated[psycopg.Connection, Depends(get_connection)]


class Product(BaseModel):
    id: int
    sku: str
    name: str
    description: str
    price: Decimal
    currency: str
    stock: int


@app.exception_handler(psycopg.Error)
async def database_error(_request: Request, error: psycopg.Error) -> JSONResponse:
    # Registramos el tipo de error, sin devolver credenciales ni detalles SQL.
    logger.warning("Database request failed: %s", type(error).__name__)
    return JSONResponse(status_code=503, content={"detail": "Catalog temporarily unavailable"})


@app.get("/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok", "service": "catalog", "version": app.version}


@app.get("/health/ready", tags=["health"])
def ready(connection: Database) -> dict[str, str]:
    connection.execute("SELECT 1 FROM products LIMIT 1")
    return {"status": "ready", "service": "catalog"}


@app.get("/products", response_model=list[Product], tags=["products"])
def list_products(
    connection: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return connection.execute(
        "SELECT id, sku, name, description, price, currency, stock "
        "FROM products WHERE active = TRUE ORDER BY id LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


@app.get("/products/{product_id}", response_model=Product, tags=["products"])
def get_product(
    product_id: Annotated[int, Path(ge=1, le=2147483647)], connection: Database
):
    product = connection.execute(
        "SELECT id, sku, name, description, price, currency, stock "
        "FROM products WHERE active = TRUE AND id = %s",
        (product_id,),
    ).fetchone()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product
