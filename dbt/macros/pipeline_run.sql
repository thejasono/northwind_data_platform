{% macro pipeline_run_date_literal(override) %}
  {% set escaped_override = override | replace("'", "''") %}
  {{ return("'" ~ escaped_override ~ "'::date") }}
{% endmacro %}

{% macro pipeline_run_id_literal(override) %}
  {% set escaped_override = override | replace("'", "''") %}
  {{ return("'" ~ escaped_override ~ "'") }}
{% endmacro %}

{% macro pipeline_run_selection_mode() %}
  {% set mode = var('dbt_run_selection_mode', env_var('DBT_RUN_SELECTION_MODE', 'single')) | trim | lower %}
  {% if mode not in ['single', 'range'] %}
    {{ exceptions.raise_compiler_error("dbt_run_selection_mode must be one of: single, range.") }}
  {% endif %}
  {{ return(mode) }}
{% endmacro %}

{% macro pipeline_range_start_date() %}
  {% set value = var('dbt_range_start_date', env_var('DBT_RANGE_START_DATE', '')) | trim %}
  {% if value == '' %}
    {{ exceptions.raise_compiler_error("Range mode requires dbt_range_start_date (or DBT_RANGE_START_DATE).") }}
  {% endif %}
  {{ return(value) }}
{% endmacro %}

{% macro pipeline_range_end_date() %}
  {% set value = var('dbt_range_end_date', env_var('DBT_RANGE_END_DATE', '')) | trim %}
  {% if value == '' %}
    {{ exceptions.raise_compiler_error("Range mode requires dbt_range_end_date (or DBT_RANGE_END_DATE).") }}
  {% endif %}
  {{ return(value) }}
{% endmacro %}

{% macro pipeline_range_event_date_predicate(event_ts_sql) %}
  {% set start_date = pipeline_range_start_date() %}
  {% set end_date = pipeline_range_end_date() %}
  {% if start_date > end_date %}
    {{ exceptions.raise_compiler_error("Range mode requires dbt_range_start_date <= dbt_range_end_date.") }}
  {% endif %}
  {{ return("(" ~ event_ts_sql ~ ")::date between " ~ pipeline_run_date_literal(start_date) ~ " and " ~ pipeline_run_date_literal(end_date)) }}
{% endmacro %}

{% macro pipeline_run_success_filters(run_alias='') %}
  {% set prefix = run_alias ~ '.' if run_alias else '' %}
  {{ prefix }}status = 'SUCCESS'
  and coalesce({{ prefix }}dbt_status, 'SKIPPED') in ('SUCCESS', 'SKIPPED')
  and (
    {{ prefix }}run_id = 'seed'
    or exists (
      select 1
      from jsonb_each_text(coalesce({{ prefix }}rows_loaded, '{}'::jsonb)) as row_counts(key, value)
      where coalesce(nullif(value, ''), '0')::bigint > 0
    )
  )
{% endmacro %}

{% macro pipeline_selected_runs() %}
  {% set mode = pipeline_run_selection_mode() %}

  {% if mode == 'single' %}
    (
      select pr.run_id, pr.run_date, pr.finished_at, pr.run_ts
      from {{ source('raw', 'pipeline_runs') }} pr
      where pr.run_id = {{ pipeline_run_id() }}
    )
  {% else %}
    {% set start_date = pipeline_range_start_date() %}
    {% set end_date = pipeline_range_end_date() %}
    {% if start_date > end_date %}
      {{ exceptions.raise_compiler_error("Range mode requires dbt_range_start_date <= dbt_range_end_date.") }}
    {% endif %}
    (
      select pr.run_id, pr.run_date, pr.finished_at, pr.run_ts
      from {{ source('raw', 'pipeline_runs') }} pr
      where {{ pipeline_run_success_filters('pr') }}
        and pr.run_date between {{ pipeline_run_date_literal(start_date) }} and {{ pipeline_run_date_literal(end_date) }}
    )
  {% endif %}
{% endmacro %}

{% macro pipeline_run_id() %}
  {% set override = var("run_id", none) %}

  {% if override %}
    {{ return(pipeline_run_id_literal(override)) }}
  {% endif %}

  (
    select run_id
    from {{ source('raw', 'pipeline_runs') }}
    where {{ pipeline_run_success_filters() }}

    {% if var("run_date", none) %}
      and run_date = {{ pipeline_run_date_literal(var("run_date")) }}
    {% endif %}

    order by finished_at desc nulls last, run_ts desc
    limit 1
  )
{% endmacro %}
