-- Assert run_date literal generation is compatible with ::date casting for safe ISO dates.
-- Singular dbt test passes when this query returns zero rows.
{% set run_date_safe = "2024-01-15" %}

select 1 as should_be_zero_rows
where {{ pipeline_run_date_literal(run_date_safe) }} <> date '2024-01-15'
