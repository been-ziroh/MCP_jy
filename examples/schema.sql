-- Local demo only. Run as the PostgreSQL bootstrap owner in database app.
-- Every field and record in this demo is synthetic.
CREATE TABLE public.demo_orders (
    order_id bigint PRIMARY KEY,
    order_no text NOT NULL UNIQUE,
    customer_id integer NOT NULL,
    center_id integer NOT NULL,
    status text NOT NULL CHECK (status IN ('CREATED', 'SHIPPED', 'CANCELED')),
    amount numeric(12, 2) NOT NULL CHECK (amount >= 0),
    created_at timestamptz NOT NULL
);
CREATE INDEX demo_orders_created_at_idx ON public.demo_orders (created_at);

-- This public password belongs exclusively to the disposable local demo.
CREATE ROLE demo_reader LOGIN PASSWORD 'demo_only';
GRANT CONNECT ON DATABASE app TO demo_reader;
GRANT USAGE ON SCHEMA public TO demo_reader;
GRANT SELECT ON public.demo_orders TO demo_reader;
ALTER ROLE demo_reader SET default_transaction_read_only = on;
