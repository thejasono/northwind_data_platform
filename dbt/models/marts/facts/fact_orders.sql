-- We build a dbt model that creates an orders fact view at the order grain.
-- “Order grain” here means one row per order_id, with no aggregation beyond per-order totals.
-- The goal is to expose a canonical record for each order (order_id, customer_id, status, timestamps).
-- We compute order_amount by summing line-item extended_price from dbt/models/staging/stg_order_items.sql.
-- Missing order totals default to zero to keep orders without items in the fact table.
-- This provides a consistent orders fact table for downstream revenue reporting and joins.

{{ config(materialized='view') }} -- materialize as a view so order facts stay current

with orders as (
    -- pass through staged orders for the fact table grain (this is a direct copy of stg_orders)
    select *
    from {{ ref('stg_orders') }}
),
order_totals as (
    -- aggregate order item totals for each order
    -- we do this to roll up line-item revenue into a single order-level amount
    -- so the orders fact can stay at one row per order with a canonical order_amount
    -- this avoids repeating the same sum in downstream reports and keeps revenue consistent
    select
        oi.order_id,
        sum(oi.extended_price) as order_amount
    from {{ ref('stg_order_items') }} oi
    group by 1
)

select
    -- expose order facts with computed revenue and order metadata
    o.order_id,
    o.customer_id,
    o.status,
    o.order_ts,
    o.order_date,
    -- default missing totals to zero for outer joins (orders with no items still appear)
    coalesce(ot.order_amount, 0) as order_amount,
    o.created_at,
    o.updated_at
from orders o
left join order_totals ot
    -- keep all orders even if no items were recorded
    on o.order_id = ot.order_id
-- We can now combine the orders CTE with the aggregated totals to produce a single record per order,
-- including core order attributes and the computed order_amount for downstream analysis.
