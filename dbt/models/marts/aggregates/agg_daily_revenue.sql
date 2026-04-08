-- We build a dbt model that creates a daily revenue aggregate view at the day grain.
-- “Day grain” here means one row per revenue_date (one record per calendar day), with daily rollups only.
-- The goal is to expose canonical daily revenue metrics (order_count, gross_revenue, total_quantity).
-- We join order items to orders so we can use item-level prices/quantities with order-level dates and statuses.
-- We include only paid/active lifecycle statuses (PAID, SHIPPED, PENDING) to keep revenue reporting clean.
-- This provides a consistent daily revenue time series for dashboards, trend analysis, and joins to dates.

{{ config(materialized='view') }} -- materialize as a view to keep daily revenue fresh

select
    -- roll up revenue to a daily grain
    o.order_date as revenue_date, -- the calendar date used as the daily grouping key
    count(distinct o.order_id) as order_count, -- number of unique orders per day
    sum(oi.extended_price) as gross_revenue, -- total item revenue summed across all line items per day
    sum(oi.quantity) as total_quantity -- total units sold across all line items per day
from {{ ref('fact_order_items') }} oi
join {{ ref('fact_orders') }} o
    -- attach order-level status and dates to items so we can group by order_date and filter by status
    on oi.order_id = o.order_id
-- include only active order statuses for revenue reporting
-- this excludes cancelled/invalid orders from daily revenue metrics
where o.status in ('PAID', 'SHIPPED', 'PENDING')
group by 1 -- positional syntax: group by revenue_date
