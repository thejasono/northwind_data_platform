-- We build a dbt model that creates a product dimension view so product attributes stay current.
-- The goal is to produce a canonical product record (product_id, sku, unit_price, is_active, created_at, updated_at).
-- This provides a clean, consistent set of product attributes for joining into downstream marts and fact tables.
-- Keeping it as a view ensures changes in source product data are reflected immediately.

{{ config(materialized='view') }} -- materialize as a view so product attributes stay current

with products as (
    -- Pass through staged products for a clean dimension.
    -- This layer assumes stg_products has already standardized and cleaned raw source fields.
    select *
    from {{ ref('stg_products') }}
)

select
    -- Expose product attributes for joins in marts and reporting.
    product_id,  -- unique product identifier used in fact tables
    sku,         -- business-facing stock-keeping unit
    unit_price,  -- current price per unit (currency defined upstream)
    is_active,   -- flag indicating whether the product is currently available
    created_at,  -- when the product record was first created
    updated_at   -- when the product record was last modified
from products
