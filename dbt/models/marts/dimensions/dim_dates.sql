-- We build a dbt model that creates a date dimension view covering every day in the activity window.
-- The goal is to generate a canonical calendar table that spans the min/max dates across orders and inventory movements.
-- Each day is enriched with standard date attributes (year, month, day, month/quarter/year starts).
-- We also include readable labels for reporting (YYYY-MM and YYYY-MM-DD).
-- This provides a consistent time spine for downstream analysis, time-bucketing, and joining facts to dates.

{{ config(materialized='view') }} -- materialize as a view to keep the calendar aligned to source data

with date_bounds as (
    -- Identify the full date range we need for the calendar.
    -- We look across BOTH orders and inventory movements to ensure the calendar covers all relevant activity.
    select
        -- min_date: the earliest order_date we can find.
        -- current_date is a built-in SQL function provided by the database (e.g., Postgres, Snowflake, BigQuery).
        -- It returns the database server’s current date at query execution time.
        -- If stg_orders has no rows (or all order_date are NULL), min(o.order_date) will be NULL.
        -- coalesce(...) then falls back to current_date so we still get a valid date range and generate_series doesn’t break.
        coalesce(min(o.order_date), current_date) as min_date,

        -- max_date: the latest date across orders or inventory movements.
        -- We use greatest(...) to choose the latest of the two sources.
        -- If either source has no data, max(...) can be NULL, so we fall back to current_date.
        -- Same logic: it only becomes NULL when the source table is empty or all date values are NULL.
        greatest(
            coalesce(max(o.order_date), current_date),
            coalesce(max(m.movement_date), current_date)
        ) as max_date
    from {{ ref('stg_orders') }} as o
    full outer join {{ ref('stg_inventory_movements') }} as m
        -- full outer join ensures we include dates from both sources,
        -- even if one table has no matching dates for the other.
        -- This captures the widest possible date range.
        on o.order_date = m.movement_date
),
calendar as (
    -- Generate a continuous daily series across the min/max bounds.
    -- generate_series produces a row per day between min_date and max_date (inclusive).
    -- This is what will be used in the main view
    select
        generate_series(min_date, max_date, interval '1 day')::date as date_day
        -- ::date drops any time component, ensuring we store a clean date
    from date_bounds
)

select
    -- Each row represents a single calendar day enriched with useful date attributes.
    date_day,

    -- Basic numeric date parts for easy grouping and filtering
    extract(year from date_day)::int as year,     -- e.g. 2024
    extract(month from date_day)::int as month,   -- 1–12
    extract(day from date_day)::int as day,       -- 1–31

    -- Start-of-period dates for time-bucketing
    date_trunc('month', date_day)::date as month_start,     -- first day of the month
    date_trunc('quarter', date_day)::date as quarter_start, -- first day of the quarter
    date_trunc('year', date_day)::date as year_start,       -- first day of the year

    -- Readable labels for reporting and dashboards
    to_char(date_day, 'YYYY-MM') as month_label,        -- e.g. "2024-05"
    to_char(date_day, 'YYYY-MM-DD') as date_label       -- e.g. "2024-05-17"
from calendar
