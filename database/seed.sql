-- Sample data. Dates are relative to today, so "this quarter" always has rows.
SELECT setseed(0.42);

INSERT INTO regions VALUES (1,'North'),(2,'South'),(3,'East'),(4,'West');

INSERT INTO products VALUES
 (1,'Analytics Pro','Analytics',4999), (2,'DataPilot','Data Tools',3999),
 (3,'InsightX','Analytics',3499),      (4,'ReportGenie','Reporting',2499),
 (5,'DashBoardly','Reporting',1999),   (6,'QueryCraft','Data Tools',1499),
 (7,'ChartNest','Visualization',999),  (8,'MetricMind','Visualization',1299);

INSERT INTO customers
SELECT i, 'Customer ' || i,
       (ARRAY['Enterprise','SMB','Startup'])[1 + (i % 3)],
       1 + floor(random() * 4)::int,
       current_date - (760 + floor(random() * 365)::int)
FROM generate_series(1, 200) AS i;

-- 4000 sales over the last two years; low-numbered products sell more.
WITH picks AS (
    SELECT i,
           current_date - floor(random() * 730)::int AS order_date,
           1 + floor(power(random(), 1.7) * 8)::int AS product_id,
           1 + floor(random() * 200)::int AS customer_id,
           1 + floor(random() * 5)::int AS quantity
    FROM generate_series(1, 4000) AS i
)
INSERT INTO sales
SELECT k.i, k.order_date, k.product_id, k.customer_id, k.quantity, k.quantity * p.unit_price
FROM picks k JOIN products p USING (product_id);
