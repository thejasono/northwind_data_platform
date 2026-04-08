-- Snapshot contract test:
-- Goal: ensure staging models reflect the same row counts as raw tables
-- for the currently selected scope. Any mismatch fails the test.
-- depends_on: {{ ref('stg_customers') }}
-- depends_on: {{ ref('stg_products') }}
-- depends_on: {{ ref('stg_orders') }}
-- depends_on: {{ ref('stg_order_items') }}
-- depends_on: {{ ref('stg_inventory_movements') }}

{% set selection_mode = pipeline_run_selection_mode() %}

with
raw_counts as (
    -- Count raw rows per table for the selected scope at staging grain.
    select 'customers' as table_name, count(distinct (raw.payload->>'customer_id')::bigint) as row_count
    from {{ source('raw', 'customers') }} as raw
    {% if selection_mode == 'single' %}
    join {{ pipeline_selected_runs() }} as selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    where {{ pipeline_range_event_date_predicate("(raw.payload->>'created_at')::timestamptz") }}
    {% endif %}
    union all
    select 'products' as table_name, count(distinct (raw.payload->>'product_id')::bigint) as row_count
    from {{ source('raw', 'products') }} as raw
    {% if selection_mode == 'single' %}
    join {{ pipeline_selected_runs() }} as selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    where {{ pipeline_range_event_date_predicate("(raw.payload->>'created_at')::timestamptz") }}
    {% endif %}
    union all
    select 'orders' as table_name, count(distinct (raw.payload->>'order_id')::bigint) as row_count
    from {{ source('raw', 'orders') }} as raw
    {% if selection_mode == 'single' %}
    join {{ pipeline_selected_runs() }} as selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    where {{ pipeline_range_event_date_predicate("coalesce((raw.payload->>'order_ts')::timestamptz, (raw.payload->>'created_at')::timestamptz)") }}
    {% endif %}
    union all
    select 'order_items' as table_name, count(distinct (raw.payload->>'order_item_id')::bigint) as row_count
    from {{ source('raw', 'order_items') }} as raw
    {% if selection_mode == 'single' %}
    join {{ pipeline_selected_runs() }} as selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    where {{ pipeline_range_event_date_predicate("(raw.payload->>'created_at')::timestamptz") }}
    {% endif %}
    union all
    select 'inventory_movements' as table_name, count(distinct (raw.payload->>'movement_id')::bigint) as row_count
    from {{ source('raw', 'inventory_movements') }} as raw
    {% if selection_mode == 'single' %}
    join {{ pipeline_selected_runs() }} as selected_runs
        on raw.run_id = selected_runs.run_id
    {% else %}
    where {{ pipeline_range_event_date_predicate("coalesce((raw.payload->>'created_at')::timestamptz, (raw.payload->>'movement_ts')::timestamptz)") }}
    {% endif %}
),

stg_counts as (
    -- Count staged rows per table for the same scope.
    select 'customers' as table_name, count(*) as row_count
    from {{ ref('stg_customers') }}
    union all
    select 'products' as table_name, count(*) as row_count
    from {{ ref('stg_products') }}
    union all
    select 'orders' as table_name, count(*) as row_count
    from {{ ref('stg_orders') }}
    union all
    select 'order_items' as table_name, count(*) as row_count
    from {{ ref('stg_order_items') }}
    union all
    select 'inventory_movements' as table_name, count(*) as row_count
    from {{ ref('stg_inventory_movements') }}
)

select
    raw_counts.table_name
from raw_counts
join stg_counts
    on raw_counts.table_name = stg_counts.table_name
where raw_counts.row_count <> stg_counts.row_count
