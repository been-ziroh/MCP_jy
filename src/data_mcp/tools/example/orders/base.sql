-- Independent synthetic shop dataset. One row represents one order.
-- All values use named parameters. Dates include both endpoints in Asia/Seoul.
SELECT
    o.order_id,
    o.order_no,
    o.customer_id,
    o.center_id,
    o.status,
    o.amount,
    o.created_at
FROM public.demo_orders AS o
WHERE (%(customer_ids)s::int[] IS NULL OR o.customer_id = ANY(%(customer_ids)s::int[]))
  AND (%(center_ids)s::int[] IS NULL OR o.center_id = ANY(%(center_ids)s::int[]))
  AND (%(statuses)s::text[] IS NULL OR o.status = ANY(%(statuses)s::text[]))
  AND (%(created_from)s::date IS NULL
       OR o.created_at >= (%(created_from)s::date::timestamp AT TIME ZONE 'Asia/Seoul'))
  AND (%(created_from)s::date IS NULL
       OR o.created_at < ((COALESCE(%(created_to)s::date,
           (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date) + 1)::timestamp
           AT TIME ZONE 'Asia/Seoul'))
