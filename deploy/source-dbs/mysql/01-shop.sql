-- Source OLTP database "shop" (MySQL 8.0). Runs once on first start of an empty volume (database `shop` is created by the image).
-- src-gen (deploy/source-dbs/gen) keeps mutating these tables.
-- Every table has a primary key and updated_at (ON UPDATE CURRENT_TIMESTAMP).

USE shop;

CREATE TABLE IF NOT EXISTS customers (
    customer_id  INT NOT NULL PRIMARY KEY,
    name         VARCHAR(120) NOT NULL,
    email        VARCHAR(200) NOT NULL,
    region       VARCHAR(20)  NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS orders (
    order_id     INT NOT NULL PRIMARY KEY,
    customer_id  INT NOT NULL,
    status       VARCHAR(20) NOT NULL,
    total_cents  INT NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY orders_updated_at_idx (updated_at),
    CONSTRAINT orders_customer_fk FOREIGN KEY (customer_id) REFERENCES customers (customer_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS order_items (
    order_item_id INT NOT NULL PRIMARY KEY,
    order_id      INT NOT NULL,
    sku           VARCHAR(40) NOT NULL,
    qty           INT NOT NULL,
    price_cents   INT NOT NULL,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT order_items_order_fk FOREIGN KEY (order_id) REFERENCES orders (order_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Seed: 1200 customers, 1500 orders, 3 items per order.
SET SESSION cte_max_recursion_depth = 10000;

INSERT INTO customers (customer_id, name, email, region, created_at, updated_at)
WITH RECURSIVE seq (g) AS (SELECT 1 UNION ALL SELECT g + 1 FROM seq WHERE g < 1200)
SELECT g, CONCAT('Customer ', g), CONCAT('customer', g, '@example.test'),
       ELT(1 + (g MOD 4), 'north', 'south', 'east', 'west'),
       NOW() - INTERVAL g HOUR, NOW() - INTERVAL g HOUR
FROM seq;

INSERT INTO orders (order_id, customer_id, status, total_cents, created_at, updated_at)
WITH RECURSIVE seq (g) AS (SELECT 1 UNION ALL SELECT g + 1 FROM seq WHERE g < 1500)
SELECT g, 1 + (g * 7919) MOD 1200,
       ELT(1 + (g MOD 4), 'placed', 'paid', 'shipped', 'delivered'),
       500 + (g * 37) MOD 20000,
       NOW() - INTERVAL g MINUTE, NOW() - INTERVAL g MINUTE
FROM seq;

INSERT INTO order_items (order_item_id, order_id, sku, qty, price_cents, updated_at)
WITH RECURSIVE seq (g) AS (SELECT 1 UNION ALL SELECT g + 1 FROM seq WHERE g < 1500),
     ks (k) AS (SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3)
SELECT g * 10 + k, g, CONCAT('SKU-', 1 + (g * k * 13) MOD 300), 1 + (k MOD 3),
       100 + (g * k) MOD 5000, NOW()
FROM seq CROSS JOIN ks;
