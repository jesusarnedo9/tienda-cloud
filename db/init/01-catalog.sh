#!/usr/bin/env bash
# PostgreSQL ejecuta este archivo solo al inicializar un volumen vacio.
(
set -euo pipefail
: "${CATALOG_DB_PASSWORD:?Falta CATALOG_DB_PASSWORD}"

psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set catalog_password="$CATALOG_DB_PASSWORD" <<'SQL'
CREATE ROLE catalog_app LOGIN PASSWORD :'catalog_password';

CREATE TABLE products (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku VARCHAR(32) NOT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL,
    price NUMERIC(12, 2) NOT NULL CHECK (price > 0),
    currency CHAR(3) NOT NULL DEFAULT 'ARS',
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    active BOOLEAN NOT NULL DEFAULT TRUE
);

-- Datos ficticios para practicar el flujo de la tienda.
INSERT INTO products (sku, name, description, price, stock) VALUES
('TEC-001', 'Teclado mecanico', 'Teclado compacto para escritorio.', 45000.00, 20),
('TEC-002', 'Mouse inalambrico', 'Mouse ergonomico con conexion USB.', 18000.00, 35),
('TEC-003', 'Auriculares', 'Auriculares con microfono integrado.', 32000.00, 15),
('TEC-004', 'Hub USB-C', 'Adaptador de puertos para notebook.', 27000.00, 12),
('TEC-005', 'Soporte de notebook', 'Soporte regulable de escritorio.', 22000.00, 18);

GRANT CONNECT ON DATABASE tienda TO catalog_app;
GRANT USAGE ON SCHEMA public TO catalog_app;
GRANT SELECT ON products TO catalog_app;
SQL
)
