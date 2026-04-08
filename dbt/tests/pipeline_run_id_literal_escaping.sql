-- Assert run_id literal escaping keeps SQL valid when run_id contains single quotes.
-- Singular dbt test passes when this query returns zero rows.
{% set run_id_with_quote = "run'id" %}

select 1 as should_be_zero_rows
where {{ pipeline_run_id_literal(run_id_with_quote) }} <> 'run''id'
