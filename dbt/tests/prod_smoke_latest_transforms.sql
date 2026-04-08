-- Singular dbt prod-smoke test. Passes when this query returns zero rows.
-- Compare aggregates to business-date maxima from selected staging runs.
with expected as (
    select
        (select max(movement_date) from {{ ref('stg_inventory_movements') }}) as expected_as_of_date,
        (select max(order_date) from {{ ref('fact_order_items') }}) as expected_revenue_date
),
actual as (
    select
        (select max(as_of_date) from {{ ref('agg_inventory_risk') }}) as max_as_of_date,
        (select max(revenue_date) from {{ ref('agg_daily_revenue') }}) as max_revenue_date
)
select
    expected.expected_as_of_date,
    expected.expected_revenue_date,
    actual.max_as_of_date,
    actual.max_revenue_date
from expected
cross join actual
where (
        expected.expected_as_of_date is not null
        and (
            actual.max_as_of_date is null
            or actual.max_as_of_date < expected.expected_as_of_date
        )
    )
   or (
        expected.expected_revenue_date is not null
        and (
            actual.max_revenue_date is null
            or actual.max_revenue_date < expected.expected_revenue_date
        )
    )
