-- Se aplica tanto sobre una base existente como sobre una recien inicializada.
CREATE ROLE orders_app LOGIN PASSWORD :'orders_password';

CREATE TABLE orders (
    id UUID PRIMARY KEY,
    idempotency_key UUID NOT NULL UNIQUE,
    request_hash CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status TEXT NOT NULL DEFAULT 'created' CHECK (status = 'created'),
    currency CHAR(3) NOT NULL,
    total NUMERIC(16, 2) NOT NULL CHECK (total > 0)
);

CREATE TABLE order_items (
    order_id UUID NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    sku VARCHAR(32) NOT NULL,
    name VARCHAR(120) NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 99),
    unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price > 0),
    subtotal NUMERIC(16, 2) NOT NULL CHECK (subtotal > 0),
    PRIMARY KEY (order_id, product_id)
);

GRANT CONNECT ON DATABASE tienda TO orders_app;
GRANT USAGE ON SCHEMA public TO orders_app;
GRANT SELECT ON products TO orders_app;
GRANT UPDATE (stock) ON products TO orders_app;
GRANT SELECT, INSERT ON orders, order_items TO orders_app;
