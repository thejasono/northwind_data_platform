-- We build a dbt model that creates an inventory movement fact view at the movement grain. \
-- Movement grain” here means the table is at the individual inventory movement event level: one row per movement_id (i.e., per discrete receipt, adjustment, shipment, etc.). No aggregation—each row is a single movement event for one product at one point in time.
-- The goal is to expose a canonical record for each inventory change (movement_id, product_id, timestamps).
-- Each movement includes the quantity delta and business reason for the adjustment.
-- We surface both timestamp and date fields for precise and daily rollup analyses.
-- This provides a consistent inventory movement fact table for downstream reporting and joins.
-- “How is reason calculated?” It isn’t derived in this model. In dbt/models/staging/stg_inventory_movements.sql, reason is pulled straight from the raw JSON payload: payload->>'reason' as reason. So whatever upstream system writes into the raw inventory_movements payload becomes the reason value here.


{{ config(materialized='view') }} -- materialize as a view so inventory facts stay current

select
    -- expose inventory movement facts at the movement grain
    -- each row represents one inventory movement event (e.g., receipt, adjustment, shipment)
    movement_id,
    -- the product affected by this movement
    product_id,
    -- the precise timestamp of the movement event
    movement_ts,
    -- the date-only version of the movement timestamp (useful for daily rollups)
    movement_date,
    -- the quantity change (+/-) applied by this movement
    delta_qty,
    -- the business reason/category for the movement (e.g., restock, shrink, sale)
    -- (how is this calculated exactly?)
    reason
from {{ ref('stg_inventory_movements') }}
-- source is the staged inventory movements table, keeping raw logic centralized
