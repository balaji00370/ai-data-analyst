CREATE TABLE regions (
    region_id   int PRIMARY KEY,
    region_name text NOT NULL
);
CREATE TABLE products (
    product_id   int PRIMARY KEY,
    product_name text NOT NULL,
    category     text NOT NULL,
    unit_price   numeric(10,2) NOT NULL   -- INR
);
CREATE TABLE customers (
    customer_id   int PRIMARY KEY,
    customer_name text NOT NULL,
    segment       text NOT NULL,
    region_id     int NOT NULL REFERENCES regions,
    signup_date   date NOT NULL
);
CREATE TABLE sales (
    sale_id     int PRIMARY KEY,
    order_date  date NOT NULL,
    product_id  int NOT NULL REFERENCES products,
    customer_id int NOT NULL REFERENCES customers,
    quantity    int NOT NULL CHECK (quantity > 0),
    revenue     numeric(12,2) NOT NULL    -- INR
);
CREATE INDEX sales_order_date_idx ON sales (order_date);

CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.query_history (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    question   text NOT NULL,
    sql        text NOT NULL,
    row_count  int NOT NULL,
    insight    text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
