from __future__ import annotations

ORDER_SORT_WHITELIST: dict[str, str] = {
    "order_ts": "o.order_ts ASC, o.order_id ASC",
    "order_ts asc": "o.order_ts ASC, o.order_id ASC",
    "order_ts desc": "o.order_ts DESC, o.order_id DESC",
    "created_at": "o.created_at ASC, o.order_id ASC",
    "created_at asc": "o.created_at ASC, o.order_id ASC",
    "created_at desc": "o.created_at DESC, o.order_id DESC",
    "updated_at": "o.updated_at ASC, o.order_id ASC",
    "updated_at asc": "o.updated_at ASC, o.order_id ASC",
    "updated_at desc": "o.updated_at DESC, o.order_id DESC",
}

INVENTORY_LEVEL_SORT_WHITELIST: dict[str, str] = {
    "product_id": "product_id ASC",
    "product_id asc": "product_id ASC",
    "product_id desc": "product_id DESC",
    "quantity_on_hand": "qty ASC, product_id ASC",
    "quantity_on_hand asc": "qty ASC, product_id ASC",
    "quantity_on_hand desc": "qty DESC, product_id ASC",
}

DAILY_REVENUE_SORT_WHITELIST: dict[str, str] = {
    "date": "revenue_date ASC",
    "date asc": "revenue_date ASC",
    "date desc": "revenue_date DESC",
}

COHORT_RETENTION_SORT_WHITELIST: dict[str, str] = {
    "cohort_month": "cohort_month ASC",
    "cohort_month asc": "cohort_month ASC",
    "cohort_month desc": "cohort_month DESC",
    "activity_month": "activity_month ASC",
    "activity_month asc": "activity_month ASC",
    "activity_month desc": "activity_month DESC",
    "active_customers": "active_customers ASC, activity_month ASC",
    "active_customers asc": "active_customers ASC, activity_month ASC",
    "active_customers desc": "active_customers DESC, activity_month ASC",
    "orders_placed": "orders_placed ASC, activity_month ASC",
    "orders_placed asc": "orders_placed ASC, activity_month ASC",
    "orders_placed desc": "orders_placed DESC, activity_month ASC",
    "revenue": "revenue ASC, activity_month ASC",
    "revenue asc": "revenue ASC, activity_month ASC",
    "revenue desc": "revenue DESC, activity_month ASC",
    "retention_rate": "retention_rate ASC, activity_month ASC",
    "retention_rate asc": "retention_rate ASC, activity_month ASC",
    "retention_rate desc": "retention_rate DESC, activity_month ASC",
}

INVENTORY_RISK_SORT_WHITELIST: dict[str, str] = {
    "product_id": "product_id ASC",
    "product_id asc": "product_id ASC",
    "product_id desc": "product_id DESC",
    "risk_score": "risk_score ASC, product_id ASC",
    "risk_score asc": "risk_score ASC, product_id ASC",
    "risk_score desc": "risk_score DESC, product_id ASC",
}

PIPELINE_RUN_SORT_WHITELIST: dict[str, str] = {
    "run_ts": "run_ts DESC, run_id DESC",
    "run_ts asc": "run_ts ASC, run_id ASC",
    "run_ts desc": "run_ts DESC, run_id DESC",
    "run_date": "run_date DESC, run_id DESC",
    "run_date asc": "run_date ASC, run_id ASC",
    "run_date desc": "run_date DESC, run_id DESC",
}
