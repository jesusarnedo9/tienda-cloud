import os
from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row


def required(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Falta la variable de entorno {name}")
    return value


# La API recibe estas variables de Compose. No lee archivos .env por su cuenta.
CONNECTION_SETTINGS = {
    "host": required("DB_HOST"),
    "port": int(required("DB_PORT")),
    "dbname": required("DB_NAME"),
    "user": required("DB_USER"),
    "password": required("DB_PASSWORD"),
    "connect_timeout": 3,
    "application_name": "tienda-cloud-orders",
    "row_factory": dict_row,
    "options": "-c statement_timeout=5000 -c lock_timeout=3000",
}


def get_connection() -> Iterator[psycopg.Connection]:
    # El contexto cierra la conexion al terminar cada solicitud.
    with psycopg.connect(**CONNECTION_SETTINGS) as connection:
        yield connection
