from __future__ import annotations

from decimal import Decimal

import psycopg2


def test_metrics_endpoints_match_materialized_warehouse_views(
    warehouse_client, warehouse_prepared_db
):
    with psycopg2.connect(warehouse_prepared_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT min(revenue_date), max(revenue_date) FROM analytics.agg_daily_revenue;"
        )
        start, end = cur.fetchone()
        assert start is not None and end is not None

        cur.execute(
            """
            SELECT revenue_date, gross_revenue
            FROM analytics.agg_daily_revenue
            WHERE revenue_date BETWEEN %s AND %s
            ORDER BY revenue_date;
            """,
            (start, end),
        )
        expected_revenue = cur.fetchall()

        cur.execute("SELECT max(as_of_date) FROM analytics.agg_inventory_risk;")
        latest_date = cur.fetchone()[0]
        cur.execute(
            """
            SELECT product_id, as_of_date, risk_score, running_balance
            FROM analytics.agg_inventory_risk
            WHERE as_of_date = %s
            ORDER BY product_id;
            """,
            (latest_date,),
        )
        expected_inventory = cur.fetchall()

    revenue = warehouse_client.get(
        "/api/v1/analytics/daily-revenue",
        params={"from": start.isoformat(), "to": end.isoformat(), "limit": 500, "offset": 0},
    )
    assert revenue.status_code == 200
    revenue_payload = revenue.json()["results"]
    assert len(revenue_payload) == len(expected_revenue)
    for payload, (revenue_date, amount) in zip(revenue_payload, expected_revenue):
        assert payload["date"] == revenue_date.isoformat()
        assert Decimal(str(payload["revenue"])) == amount

    inventory = warehouse_client.get(
        "/api/v1/analytics/inventory-risk",
        params={"as_of": latest_date.isoformat(), "limit": 500, "offset": 0},
    )
    assert inventory.status_code == 200
    inventory_payload = inventory.json()["results"]
    assert len(inventory_payload) == len(expected_inventory)
    for payload, (product_id, as_of_date, risk_score, running_balance) in zip(
        inventory_payload, expected_inventory
    ):
        assert payload["product_id"] == product_id
        assert payload["as_of"] == as_of_date.isoformat()
        assert float(payload["risk_score"]) == float(risk_score)
        assert int(payload["running_balance"]) == int(running_balance)



def test_cohort_retention_endpoint_matches_warehouse_view_contract(
    warehouse_client, warehouse_prepared_db
):
    with psycopg2.connect(warehouse_prepared_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT min(cohort_month) FROM analytics.agg_customer_cohorts;")
        cohort_month = cur.fetchone()[0]
        cur.execute(
            """
            SELECT
                cohort_month,
                activity_month,
                active_customers,
                orders_placed,
                revenue,
                retention_rate
            FROM analytics.agg_customer_cohorts
            WHERE cohort_month = %s
            ORDER BY activity_month;
            """,
            (cohort_month,),
        )
        expected_rows = cur.fetchall()
    assert cohort_month is not None

    response = warehouse_client.get(
        "/api/v1/analytics/cohort-retention",
        params={"cohort_month": cohort_month.strftime("%Y-%m"), "limit": 500, "offset": 0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_count"] == len(expected_rows)
    assert len(body["results"]) == len(expected_rows)
    for payload, (
        expected_cohort_month,
        activity_month,
        active_customers,
        orders_placed,
        revenue,
        retention_rate,
    ) in zip(body["results"], expected_rows):
        assert payload["cohort_month"] == expected_cohort_month.strftime("%Y-%m")
        assert payload["activity_month"] == activity_month.strftime("%Y-%m")
        assert payload["active_customers"] == int(active_customers)
        assert payload["orders_placed"] == int(orders_placed)
        assert Decimal(str(payload["revenue"])) == revenue
        assert float(payload["retention_rate"]) == float(retention_rate)
        assert "retained_customers" not in payload
