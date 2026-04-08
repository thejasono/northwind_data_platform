from datetime import date, datetime, timezone


def test_create_order_rejects_invalid_status(seeded_client):
    payload = {
        "customer_id": 123,
        "status": "NOT_REAL",
        "order_ts": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "9.99"}],
    }
    resp = seeded_client.post("/api/v1/orders", json=payload)
    assert resp.status_code == 400
    assert "Invalid status" in resp.json()["detail"]["message"]


def test_create_order_rejects_zero_or_negative_quantities(client):
    zero_qty_payload = {
        "customer_id": 123,
        "status": "PENDING",
        "order_ts": date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": 0, "unit_price": "9.99"}],
    }
    zero_resp = client.post("/api/v1/orders", json=zero_qty_payload)
    assert zero_resp.status_code == 422

    negative_payload = {
        "customer_id": 123,
        "status": "PENDING",
        "order_ts": date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": -1, "unit_price": "9.99"}],
    }
    negative_resp = client.post("/api/v1/orders", json=negative_payload)
    assert negative_resp.status_code == 422


def test_list_orders_rejects_invalid_filters(client):
    resp = client.get("/api/v1/orders", params={"limit": 0, "offset": 0})
    assert resp.status_code == 422

    negative_offset = client.get("/api/v1/orders", params={"limit": 1, "offset": -5})
    assert negative_offset.status_code == 422

    invalid_customer = client.get(
        "/api/v1/orders", params={"customer_id": 0, "limit": 1, "offset": 0}
    )
    assert invalid_customer.status_code == 422


def test_inventory_movement_requires_valid_reason(client):
    payload = {
        "product_id": 1,
        "delta_qty": 5,
        "reason": "unknown",
        "movement_ts": datetime.now(timezone.utc).isoformat(),
    }
    resp = client.post("/api/v1/inventory/movements", json=payload)
    assert resp.status_code == 422
    assert "enum" in resp.json()["detail"]["errors"][0]["type"]


def test_inventory_movement_rejects_long_reason(client):
    long_reason = "X" * 200
    payload = {
        "product_id": 1,
        "delta_qty": 5,
        "reason": long_reason,
        "movement_ts": datetime.now(timezone.utc).isoformat(),
    }
    resp = client.post("/api/v1/inventory/movements", json=payload)
    assert resp.status_code == 422
    assert "enum" in resp.json()["detail"]["errors"][0]["type"]


def test_create_order_inserts_and_returns_created_order(seeded_client, db_connection):
    payload = {
        "customer_id": 1,
        "status": "PAID",
        "order_ts": datetime.now(timezone.utc).isoformat(),
        "items": [
            {"product_id": 1, "quantity": 2, "unit_price": "15.00"},
            {"product_id": 2, "quantity": 1, "unit_price": "25.00"},
        ],
    }

    resp = seeded_client.post("/api/v1/orders", json=payload)

    assert resp.status_code == 201
    body = resp.json()
    assert body["customer_id"] == payload["customer_id"]
    assert body["status"] == payload["status"]
    assert len(body["items"]) == len(payload["items"])

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT customer_id, status FROM app.orders WHERE order_id = %s;",
            (body["order_id"],),
        )
        db_row = cur.fetchone()
    assert db_row == (payload["customer_id"], payload["status"])

    with db_connection.cursor() as cur:
        cur.execute(
            """
            SELECT product_id, quantity, unit_price
            FROM app.order_items
            WHERE order_id = %s
            ORDER BY order_item_id;
            """,
            (body["order_id"],),
        )
        order_items = cur.fetchall()

    assert len(order_items) == len(payload["items"])
    assert [item[0] for item in order_items] == [
        i["product_id"] for i in payload["items"]
    ]
    assert [item[1] for item in order_items] == [
        i["quantity"] for i in payload["items"]
    ]
    assert [str(item[2]) for item in order_items] == [
        i["unit_price"] for i in payload["items"]
    ]


def test_list_endpoints_reject_invalid_sort(client):
    orders = client.get("/api/v1/orders", params={"sort": "bad_sort"})
    assert orders.status_code == 400

    inventory = client.get("/api/v1/inventory/levels", params={"sort": "bad_sort"})
    assert inventory.status_code == 400

    daily_revenue = client.get(
        "/api/v1/analytics/daily-revenue",
        params={"from": "2024-01-01", "to": "2024-01-05", "sort": "bad_sort"},
    )
    assert daily_revenue.status_code == 400
