-- Handwritten fictional orders, without names or contact information.
-- Jan-Mar 2026 inclusive, using KST boundaries, yields 9 orders / 270000.00.
-- January = 3 / 60000, February = 3 / 90000, March = 3 / 120000.
-- The two adjacent boundary records must be excluded from that date range.
-- Totals include CANCELED records unless statuses explicitly filters them.
INSERT INTO public.demo_orders
    (order_id, order_no, customer_id, center_id, status, amount, created_at)
VALUES
    (1,  'DEMO-001', 1, 1, 'SHIPPED',   999, '2025-12-31 23:59:59+09'),
    (2,  'DEMO-002', 1, 1, 'SHIPPED', 10000, '2026-01-01 00:00:00+09'),
    (3,  'DEMO-003', 2, 2, 'CREATED', 20000, '2026-01-15 12:00:00+09'),
    (4,  'DEMO-004', 1, 2, 'CANCELED',30000, '2026-01-31 23:59:59+09'),
    (5,  'DEMO-005', 2, 1, 'SHIPPED', 20000, '2026-02-01 00:00:00+09'),
    (6,  'DEMO-006', 3, 2, 'CREATED', 30000, '2026-02-14 12:00:00+09'),
    (7,  'DEMO-007', 1, 1, 'CANCELED',40000, '2026-02-28 23:59:59+09'),
    (8,  'DEMO-008', 3, 1, 'SHIPPED', 30000, '2026-03-01 00:00:00+09'),
    (9,  'DEMO-009', 2, 2, 'CREATED', 40000, '2026-03-15 12:00:00+09'),
    (10, 'DEMO-010', 1, 2, 'SHIPPED', 50000, '2026-03-31 23:59:59+09'),
    (11, 'DEMO-011', 3, 1, 'CREATED',   999, '2026-04-01 00:00:00+09');
