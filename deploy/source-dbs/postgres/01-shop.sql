-- Source OLTP database "shop" (Postgres). Seeded once on first start of an empty volume.
-- src-gen (deploy/source-dbs/gen) keeps mutating these tables so replication has changes to chase.
-- Every table has a primary key and updated_at (bumped on every update by trigger).

CREATE TABLE IF NOT EXISTS customers (
    customer_id  integer PRIMARY KEY,
    name         text        NOT NULL,
    email        text        NOT NULL,
    region       text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orders (
    order_id     integer PRIMARY KEY,
    customer_id  integer     NOT NULL REFERENCES customers (customer_id),
    status       text        NOT NULL,
    total_cents  integer     NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS order_items (
    order_item_id integer PRIMARY KEY,
    order_id      integer NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
    sku           text    NOT NULL,
    qty           integer NOT NULL,
    price_cents   integer NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION shop_touch_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS customers_touch ON customers;
CREATE TRIGGER customers_touch BEFORE UPDATE ON customers FOR EACH ROW EXECUTE FUNCTION shop_touch_updated_at();
DROP TRIGGER IF EXISTS orders_touch ON orders;
CREATE TRIGGER orders_touch BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION shop_touch_updated_at();
DROP TRIGGER IF EXISTS order_items_touch ON order_items;
CREATE TRIGGER order_items_touch BEFORE UPDATE ON order_items FOR EACH ROW EXECUTE FUNCTION shop_touch_updated_at();

CREATE INDEX IF NOT EXISTS orders_updated_at_idx ON orders (updated_at);

-- Seed: 1200 customers, 1500 orders, ~3 items per order.
INSERT INTO customers (customer_id, name, email, region, created_at, updated_at)
SELECT g,
       'Customer ' || g,
       'customer' || g || '@example.test',
       (ARRAY['north', 'south', 'east', 'west'])[1 + (g % 4)],
       now() - (g || ' hours')::interval,
       now() - (g || ' hours')::interval
FROM generate_series(1, 1200) AS g
ON CONFLICT DO NOTHING;

INSERT INTO orders (order_id, customer_id, status, total_cents, created_at, updated_at)
SELECT g,
       1 + (g * 7919) % 1200,
       (ARRAY['placed', 'paid', 'shipped', 'delivered'])[1 + (g % 4)],
       500 + (g * 37) % 20000,
       now() - (g || ' minutes')::interval,
       now() - (g || ' minutes')::interval
FROM generate_series(1, 1500) AS g
ON CONFLICT DO NOTHING;

INSERT INTO order_items (order_item_id, order_id, sku, qty, price_cents, updated_at)
SELECT g * 10 + k,
       g,
       'SKU-' || (1 + (g * k * 13) % 300),
       1 + (k % 3),
       100 + (g * k) % 5000,
       now()
FROM generate_series(1, 1500) AS g
CROSS JOIN generate_series(1, 3) AS k
ON CONFLICT DO NOTHING;
