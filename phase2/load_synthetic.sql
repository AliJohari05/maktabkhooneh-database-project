-- =====================================================================
-- load_synthetic.sql  |  Phase 2: load the SYNTHETIC data produced by generator/generate.py
-- Adds rows only (nothing real is deleted). Everything runs in ONE transaction:
-- if any statement fails, nothing is loaded.
--   psql -v ON_ERROR_STOP=1 -d project_db -f load_synthetic.sql
-- Run it from the project root (\copy paths are relative). Rows are tagged
-- data_origin = 'synthetic' (column default).
-- =====================================================================
\encoding UTF8

BEGIN;

\copy users (user_id, full_name, email, password_hash, phone, created_at) FROM 'data/synthetic/users.csv' WITH (FORMAT csv, HEADER true)
\copy discount_code (code_id, code, percent, expires_at, max_uses)        FROM 'data/synthetic/discount_code.csv' WITH (FORMAT csv, HEADER true)
\copy orders (order_id, user_id, code_id, created_at, status)             FROM 'data/synthetic/orders.csv' WITH (FORMAT csv, HEADER true)
\copy order_item (order_id, course_id, price_at_purchase)                 FROM 'data/synthetic/order_item.csv' WITH (FORMAT csv, HEADER true)
\copy payment (order_id, method, amount, status, paid_at)                 FROM 'data/synthetic/payment.csv' WITH (FORMAT csv, HEADER true)
\copy enrollment (user_id, course_id, enrolled_at, order_id)              FROM 'data/synthetic/enrollment.csv' WITH (FORMAT csv, HEADER true)
\copy lesson_progress (user_id, course_id, chapter_no, lesson_no, completed_at) FROM 'data/synthetic/lesson_progress.csv' WITH (FORMAT csv, HEADER true)
\copy review (review_id, user_id, course_id, rating, comment, created_at) FROM 'data/synthetic/review.csv' WITH (FORMAT csv, HEADER true)
\copy review_like (user_id, review_id)                                    FROM 'data/synthetic/review_like.csv' WITH (FORMAT csv, HEADER true)

-- we inserted explicit ids: move the identity counters past them
SELECT setval(pg_get_serial_sequence('users',         'user_id'),  COALESCE((SELECT MAX(user_id)  FROM users), 0) + 1, false);
SELECT setval(pg_get_serial_sequence('orders',        'order_id'), COALESCE((SELECT MAX(order_id) FROM orders), 0) + 1, false);
SELECT setval(pg_get_serial_sequence('discount_code', 'code_id'),  COALESCE((SELECT MAX(code_id)  FROM discount_code), 0) + 1, false);
SELECT setval(pg_get_serial_sequence('review',        'review_id'),COALESCE((SELECT MAX(review_id) FROM review), 0) + 1, false);

COMMIT;
ANALYZE;

-- ---------------------------------------------------------------------
-- Sanity checks: both must return 0 rows
-- ---------------------------------------------------------------------
-- (1) a paid order whose successful payment differs from items - discount
SELECT o.order_id
FROM orders o
JOIN (SELECT order_id, SUM(price_at_purchase) AS t FROM order_item GROUP BY order_id) i USING (order_id)
LEFT JOIN discount_code d ON d.code_id = o.code_id
LEFT JOIN payment p ON p.order_id = o.order_id AND p.status = 'success'
WHERE o.status = 'paid'
  AND COALESCE(p.amount, -1) <> ROUND(i.t * (100 - COALESCE(d.percent, 0)) / 100.0);

-- (2) a paid order without exactly one successful payment, or a non-paid order with one
SELECT o.order_id
FROM orders o
LEFT JOIN (SELECT order_id, COUNT(*) AS n FROM payment WHERE status = 'success' GROUP BY order_id) p USING (order_id)
WHERE (o.status = 'paid') <> (COALESCE(p.n, 0) = 1);

-- Rows per table (real vs synthetic)
SELECT * FROM record_counts ORDER BY table_name;
