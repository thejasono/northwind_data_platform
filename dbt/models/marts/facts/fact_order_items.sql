-- We build a dbt model that creates an order item fact view at the line-item grain.
-- “Line-item grain” here means one row per order_item_id (each product line on an order), with no aggregation.
-- The goal is to expose a canonical record for each item on an order (order_item_id, order_id, product_id, quantities, prices).
-- We enrich each line item with order-level metadata (customer_id, status, timestamps) from stg_orders.
-- This provides both precise line-item detail and order context for downstream reporting and joins.
-- Order attributes come from dbt/models/staging/stg_orders.sql, while line-item fields come from dbt/models/staging/stg_order_items.sql.

{{ config(materialized='view') }} -- materialize as a view so order item facts stay current

with order_items as (
    -- so we grab/pass through all the staged order items in a CTE (so this is just a copy of stg_order_items)
    select *
    from {{ ref('stg_order_items') }}
),

orders as (
    -- bring order metadata to enrich line items
    select
        order_id,
        customer_id,
        status,
        order_ts,
        order_date
    from {{ ref('stg_orders') }}
)
-- We then create a separate CTE that grabs stg_orders so we can attach order metadata to each line item.
-- So at this point we have the order_items and orders themselves, ready to join.

select
    -- expose order item facts with order attributes
    oi.order_item_id,
    oi.order_id,
    o.customer_id,
    oi.product_id,
    o.status,
    o.order_ts,
    o.order_date,
    oi.quantity,
    oi.unit_price,
    oi.extended_price
from order_items oi
left join orders o
    -- keep all line items even if order data is missing
    on oi.order_id = o.order_id
-- We can now combine these two CTEs with a left join (meaning we prioritize the order_items first and append the order records where relevant) to build out full records of order-item facts with order context. So the end result is a view that contains the complete details of every single order item available (alongside specific details about the order).
