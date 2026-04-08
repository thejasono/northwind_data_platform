-- We build a dbt model that creates a customer dimension view enriched with each customer’s first activity timestamp and a cohort month.
-- The goal is to produce a canonical customer record (customer_id, email, created_at, updated_at)
-- Plus their earliest known engagement (first order timestamp or signup/created time)
-- Alongside the cohort month (the month bucket of that first activity)-- This lets us group customers into consistent time-based cohorts for downstream analysis (retention, LTV, conversion by cohort, etc.)



{{ config(materialized='view') }} -- materialize as a view so customer attributes stay current

with customers as (
    -- pass through staged customers for a clean dimension
    select *
    from {{ ref('stg_customers') }}
),
first_orders as (
    -- find each customer's first order timestamp by taking min(order_ts) from stg_orders, grouped by customer_id.
    select
        customer_id,
        min(order_ts) as first_order_ts
    from {{ ref('stg_orders') }}
    group by 1
)

select
    -- surface customer attributes and cohort metadata
    c.customer_id,
    c.email,
    -- prefer first order timestamp, fallback to signup time
    coalesce(f.first_order_ts, c.created_at) as first_activity_at, -- returns the first non‑NULL value from its arguments. aka use the first order timestamp if it exists, otherwise fall back to the customer’s signup time.
    -- This gives every customer a “first_activity_at” even if they never placed an order.

    -- bucket customers into monthly cohorts
    date_trunc('month', coalesce(f.first_order_ts, c.created_at))::date as cohort_month, -- ok so we return the first non-NULL value for the first order timestamp and if that faisl we fallback to the customer's signup time
    -- we then truncate this result using date_trunc("month") and it rounds a timestampd  own to the first day of that month at 00:00
    -- And ::date removes the time portion leaving just the month
    -- so cohort_moth just produces the month at which either first order timestamp or the customers sign up time
    c.created_at,
    c.updated_at
from customers c
left join first_orders f
    -- keep all customers even without orders
    on c.customer_id = f.customer_id

-- Ok but what is the point of this query (which becomes a view/what data are we trying to get here?)