from __future__ import annotations

from datetime import date, datetime, timedelta

import psycopg2


def test_orders_crud_and_inventory_side_effects(seeded_client, seeded_app_db):
    create_payload = {
        "customer_id": 1,
        "status": "PAID",
        "order_ts": (date.today() - timedelta(days=1)).isoformat(),
        "items": [
            {"product_id": 1, "quantity": 1, "unit_price": "25.50"},
            {"product_id": 2, "quantity": 2, "unit_price": "10.00"},
        ],
    }

    created = seeded_client.post("/api/v1/orders", json=create_payload)
    assert created.status_code == 201
    order_id = created.json()["order_id"]

    fetched = seeded_client.get(f"/api/v1/orders/{order_id}")
    assert fetched.status_code == 200
    assert fetched.json()["customer_id"] == create_payload["customer_id"]
    assert len(fetched.json()["items"]) == 2

    listed = seeded_client.get(
        "/api/v1/orders",
        params={"customer_id": create_payload["customer_id"], "limit": 5, "offset": 0},
    )
    assert listed.status_code == 200
    listing_body = listed.json()
    assert any(order["order_id"] == order_id for order in listing_body["results"])
    assert listing_body["total_count"] >= len(listing_body["results"])

    movement = seeded_client.post(
        "/api/v1/inventory/movements",
        json={
            "product_id": 1,
            "delta_qty": 5,
            "reason": "ADJUSTMENT",
            "movement_ts": date.today().isoformat(),
        },
    )
    assert movement.status_code == 201

    levels = seeded_client.get("/api/v1/inventory/levels")
    assert levels.status_code == 200
    assert any(level["product_id"] == 1 for level in levels.json()["results"])

    with psycopg2.connect(seeded_app_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT SUM(delta_qty) FROM app.inventory_movements WHERE product_id = %s;",
            (1,),
        )
        assert cur.fetchone()[0] is not None



def test_order_creation_rolls_back_on_item_failure(seeded_client, seeded_app_db):
    payload = {
        "customer_id": 1,
        "status": "PAID",
        "order_ts": date.today().isoformat(),
        "items": [{"product_id": 999999, "quantity": 1, "unit_price": "10.00"}],
    }

    with psycopg2.connect(seeded_app_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM app.orders WHERE customer_id = %s;",
            (payload["customer_id"],),
        )
        before_count = cur.fetchone()[0]

    response = seeded_client.post("/api/v1/orders", json=payload)
    assert response.status_code >= 400

    with psycopg2.connect(seeded_app_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM app.orders WHERE customer_id = %s;",
            (payload["customer_id"],),
        )
        after_count = cur.fetchone()[0]

    assert before_count == after_count



def test_orders_list_supports_sorting_and_cursor_navigation(seeded_client):
    first = seeded_client.get(
        "/api/v1/orders", params={"limit": 3, "offset": 0, "sort": "order_ts desc"}
    )
    assert first.status_code == 200
    first_body = first.json()
    timestamps = [datetime.fromisoformat(order["order_ts"]) for order in first_body["results"]]
    assert timestamps == sorted(timestamps, reverse=True)

    updated_at = seeded_client.get(
        "/api/v1/orders", params={"limit": 3, "offset": 0, "sort": "updated_at"}
    )
    assert updated_at.status_code == 200
    updated_times = [
        datetime.fromisoformat(order["updated_at"]) for order in updated_at.json()["results"]
    ]
    assert updated_times == sorted(updated_times)

    cursor_page = seeded_client.get(
        "/api/v1/orders", params={"limit": 2, "sort": "order_ts desc"}
    )
    assert cursor_page.status_code == 200
    cursor_payload = cursor_page.json()
    assert "next_cursor" in cursor_payload

    if cursor_payload["next_cursor"]:
        second = seeded_client.get(
            "/api/v1/orders",
            params={
                "limit": 2,
                "cursor": cursor_payload["next_cursor"],
                "sort": "order_ts desc",
            },
        )
        assert second.status_code == 200
        assert second.json()["prev_cursor"] is not None

    invalid_combo = seeded_client.get(
        "/api/v1/orders",
        params={"limit": 2, "offset": 1, "cursor": cursor_payload["next_cursor"] or "x"},
    )
    assert invalid_combo.status_code == 400
    assert invalid_combo.json()["detail"]["code"] == "invalid_pagination_combination"



def test_order_patch_requires_if_match_and_enforces_transition(seeded_client):
    payload = {
        "customer_id": 1,
        "status": "PENDING",
        "order_ts": date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "10.00"}],
    }
    created = seeded_client.post("/api/v1/orders", json=payload)
    order_id = created.json()["order_id"]

    missing = seeded_client.patch(f"/api/v1/orders/{order_id}", json={"status": "PAID"})
    assert missing.status_code == 428

    fetched = seeded_client.get(f"/api/v1/orders/{order_id}")
    etag = fetched.headers["etag"]

    invalid = seeded_client.patch(
        f"/api/v1/orders/{order_id}",
        headers={"If-Match": etag},
        json={"status": "SHIPPED"},
    )
    assert invalid.status_code == 400

    paid = seeded_client.patch(
        f"/api/v1/orders/{order_id}",
        headers={"If-Match": etag},
        json={"status": "PAID"},
    )
    assert paid.status_code == 200
    assert paid.json()["status"] == "PAID"

    stale = seeded_client.patch(
        f"/api/v1/orders/{order_id}",
        headers={"If-Match": etag},
        json={"status": "SHIPPED"},
    )
    assert stale.status_code == 412



def test_order_cancel_requires_reason(seeded_client):
    payload = {
        "customer_id": 1,
        "status": "PENDING",
        "order_ts": date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "10.00"}],
    }

    created = seeded_client.post("/api/v1/orders", json=payload)
    order_id = created.json()["order_id"]
    etag = seeded_client.get(f"/api/v1/orders/{order_id}").headers["etag"]

    missing_reason = seeded_client.patch(
        f"/api/v1/orders/{order_id}",
        headers={"If-Match": etag},
        json={"status": "CANCELLED"},
    )
    assert missing_reason.status_code == 400

    cancelled = seeded_client.patch(
        f"/api/v1/orders/{order_id}",
        headers={"If-Match": etag},
        json={"status": "CANCELLED", "cancellation_reason": "Client request"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
