-- We build a dbt model that creates a daily product inventory risk score view at the product-day grain.
-- “Product-day grain” here means one row per product_id per date_day, with no aggregation beyond daily totals.
-- The goal is to compute a running on-hand balance for each product across the date spine.
-- We do this by expanding every product across every date, then left joining daily net movements.
-- We compute a cumulative (running) balance per product using a window sum over ordered dates.
-- Finally, we translate the running balance into a simple risk tier to flag low or negative stock levels.
-- This provides a consistent, analysis-ready risk signal for each product on each day.

{{ config(materialized='view') }} -- materialize as a view so risk scores stay current

with product_days as (
    -- build a daily grain per product to compute running balances
    -- cross join creates one row for every product and every date in dim_dates
    select
        p.product_id,
        d.date_day
    from {{ ref('dim_products') }} as p
    -- cross join to expand to all product-day combinations
    cross join {{ ref('dim_dates') }} as d -- so we cross join here, which means we generate every possible product_id and d.date combination from dim_products and dim_dates (cartesian product). So if dim_dates has 3 dates, we generate 3 records per product, where each record has that product and one of the dates.

),
movements as (
    -- aggregate inventory movement deltas by product and day
    -- this rolls up all movement events into a single daily net change per product
    select
        product_id, -- grab the product_id
        movement_date, -- time at which the movement occurred
        sum(delta_qty) as net_movement -- and here we sum the delta_qty values for each product_id + movement_date group; this gives the net inventory change for that product on that date (not a count of records). If there are multiple movement events for the same product on the same date, their deltas are added together. Example: if product_id=10 has two movements on 2024-01-05 with delta_qty +3 and -1, then net_movement for that day is +2.
    from {{ ref('fact_inventory_movements') }}
    group by 1, 2 -- group by product id, then date of the movement change. 
),
balances as (
    -- compute running inventory balance per product and day
    -- we window-sum net_movement over time to get on-hand balance as of each date
    select
        pd.product_id, -- the product we’re tracking.
        pd.date_day as as_of_date, -- the date as of which we want the balance (i.e., “what’s the balance on this date?”).
        coalesce( -- so we do a coalesce (which ensures that there are no NULL values over our window function)
            sum(m.net_movement) over ( -- so we are calculating the aggregate sum function for net_movement as the extra column
                partition by pd.product_id -- and we are doing it for each product_id separately
                order by pd.date_day -- we are ordering by time
                rows between unbounded preceding and current row -- include all rows from the beginning up to the current row—this is what makes it a running total.
                --- what does this mean. We are essentially for each product_id we create an extra column that contains the cumulative sum of the net_movement for each record that has the product_id (ordered by time) so for example if we have three records that have net movements of +1 +2 +5 and are product id 1, this function will add an extra column called running_balance and it will arrange these records by time so the end result is +1 + 3 + 8 for the running balance (with the records ordered by date_day ASC)
            ),
            0 -- and coalesce ensures that the window function (running balance) either gets a value or is 0
        ) as running_balance

    from product_days pd -- product_days is the earlier CTE that creates every product × every date; that’s the full grid of days for each product.
    left join movements m -- keep all product-day rows, even when there’s no movement; an inner join would drop days with no movement, which would break the daily balance.
        -- align movement deltas to each product-day; days without movement get nulls
        on pd.product_id = m.product_id -- matches the product.
        and pd.date_day = m.movement_date -- matches the date (so you align each movement to the right day).

)

-- and this the actual query
select
    -- expose balance and a simple risk score for each product-day
    b.product_id, -- grab the product_id
    b.as_of_date, -- what date is this for 
    b.running_balance, -- the running balance
    -- derive risk tiers based on on-hand balance thresholds
    -- negative balance = high risk (1.0), low balance (<= 5) = medium risk (0.5), else low risk (0.0)
    -- and we use a case when to essentially create a risk score, by creating 3 different groups for the score
    case 
        when b.running_balance < 0 then 1.0 -- high_risk
        when b.running_balance <= 5 then 0.5 -- medium_risk
        else 0.0 -- low_risk
    end as risk_score
from balances b
