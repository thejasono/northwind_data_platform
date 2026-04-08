-- We build a dbt model that creates a cohort retention and revenue aggregate view by cohort and activity month.
-- The goal is to measure how customer cohorts behave over time (active customers, orders, revenue).
-- We use each customer’s cohort_month from dim_customers to define their starting cohort.
-- We compute cohort sizes to serve as the denominator for retention rates.
-- We roll up order activity from fact_orders into monthly buckets and exclude cancelled orders.
-- This provides a consistent cohort-level time series for retention, order volume, and revenue analysis.

{{ config(materialized='view') }} -- materialize as a view to keep cohort metrics fresh

with cohorts as (
    -- pull each customer's cohort month for retention analysis
    -- this gives us a stable cohort assignment per customer
    -- cohort_month is the month when the customer’s first activity happened (first order if they have one,
    -- otherwise signup date), truncated to the first day of that month. It’s the customer’s cohort assignment.
    select
        customer_id,
        cohort_month
    from {{ ref('dim_customers') }}
),

cohort_sizes as (
    -- count customers per cohort to use as denominator
    -- used to calculate retention rates for each cohort_month
    -- from cohorts means we’re using the rows produced by the cohorts CTE. That CTE has one row per customer
    -- with their customer_id and cohort_month.
    -- count(*) is just counting rows in the cohorts CTE. Since there’s one row per customer, count(*) gives
    -- the number of customers in each cohort month.
    -- So cohort_sizes groups the customers by cohort_month and counts how many customers are in each cohort.
    -- That count becomes the denominator for retention rates.
    select
        cohort_month,
        count(*) as cohort_size
    from cohorts
    group by 1 -- we are grouping by cohort_month, and then counting the number of record that have the selected cohort_month (in our bucket so to speak) and then saving that number as the cohort_size.
),

activity as (
    -- roll up order activity by cohort and activity month
    -- we bucket orders into month-level activity periods for cohort tracking
    select
        c.cohort_month, -- yes, we’re pulling each customer’s cohort month so we can attribute their activity to the cohort they originated in
        date_trunc('month', o.order_date)::date as activity_month, -- correct—this buckets each order into its calendar month (first day of month, date-only)
        count(distinct o.customer_id) as active_customers, -- correct—counts how many unique customers had at least one qualifying order in that cohort/month
        count(distinct o.order_id) as orders_placed, -- correct—counts how many unique orders were placed in that cohort/month
        sum(o.order_amount) as revenue -- correct—total revenue from those orders in that cohort/month
    from {{ ref('fact_orders') }} o
    join cohorts c
        -- align orders to the originating cohort
        on o.customer_id = c.customer_id
    -- drop cancelled orders from retention and revenue metrics
    where o.status != 'CANCELLED' -- right—excludes cancelled orders from retention and revenue
    -- group by 1, 2 is positional syntax: 1 → c.cohort_month, 2 → activity_month
    -- so the aggregation is done per cohort_month and activity_month
    group by 1, 2
)
-- The end result is that activity provides the key metrics (active customers, orders placed, revenue) grouped first by cohort month, then by activity month.


select
    -- expose cohort-level activity and retention
    a.cohort_month,
    a.activity_month,
    a.active_customers,
    a.orders_placed,
    a.revenue,
    -- calculate retention as active customers divided by cohort size
    -- nullif guards against divide-by-zero for empty cohorts
    a.active_customers::numeric / nullif(s.cohort_size, 0) as retention_rate
from activity a
join cohort_sizes s
    -- add cohort size for retention calculation
    on a.cohort_month = s.cohort_month
-- we now combines the activity metrics with cohort sizes to produce the actual cohort-level output you care about. It:
-- Selects the aggregated activity metrics (active customers, orders placed, revenue) from the activity CTE.
-- Joins in the cohort size from cohort_sizes so you can compute retention.
-- Calculates retention_rate by dividing active customers by total cohort size for each cohort/month pair.
-- Produces the final, analysis-ready rows at the grain of cohort_month + activity_month, which is exactly what downstream reporting expects.
