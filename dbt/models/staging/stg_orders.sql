{{ config(materialized='view') }}

{% set selection_mode = pipeline_run_selection_mode() %}

with selected_runs as (
    {% if selection_mode == 'single' %}
    select *
    from {{ pipeline_selected_runs() }}
    {% else %}
    select null::text as run_id, null::date as run_date, null::timestamptz as finished_at, null::timestamptz as run_ts
    where false
    {% endif %}
),
raw as (
    select
        raw.payload,
        raw.run_id,
        coalesce((raw.payload->>'order_ts')::timestamptz, (raw.payload->>'created_at')::timestamptz) as event_ts,
        selected_runs.run_date,
        selected_runs.finished_at,
        selected_runs.run_ts,
        raw.updated_at,
        raw.loaded_at
    from {{ source('raw', 'orders') }} as raw
    {% if selection_mode == 'single' %}
    join selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    left join selected_runs
        on false
    where {{ pipeline_range_event_date_predicate("coalesce((raw.payload->>'order_ts')::timestamptz, (raw.payload->>'created_at')::timestamptz)") }}
    {% endif %}
),
ranked as (
    select
        payload,
        row_number() over (
            partition by (payload->>'order_id')::bigint
            order by
                {% if selection_mode == 'range' %}
                event_ts desc nulls last,
                {% endif %}
                run_date desc,
                finished_at desc nulls last,
                run_ts desc nulls last,
                updated_at desc,
                loaded_at desc,
                run_id desc
        ) as row_num
    from raw
)

select
    (payload->>'order_id')::bigint as order_id,
    (payload->>'customer_id')::bigint as customer_id,
    upper(payload->>'status') as status,
    (payload->>'order_ts')::timestamptz as order_ts,
    (payload->>'order_ts')::timestamptz::date as order_date,
    (payload->>'created_at')::timestamptz as created_at,
    (payload->>'updated_at')::timestamptz as updated_at
from ranked
where row_num = 1
