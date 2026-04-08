#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

import psycopg2


@dataclass(frozen=True)
class SimulationConfig:
    dsn: str
    run_date: date
    orders_per_day: int = 25
    max_lines_per_order: int = 3


def _set_session(conn: psycopg2.extensions.connection) -> None:
    with conn.cursor() as cur:
        cur.execute("SET timezone = 'UTC';")
    conn.commit()


def _count_run_date_rows(
    conn: psycopg2.extensions.connection, *, run_date: date
) -> tuple[int, int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM app.orders WHERE order_ts::date = %s;",
            (run_date,),
        )
        orders = int(cur.fetchone()[0])
        cur.execute(
            "SELECT count(*) FROM app.inventory_movements WHERE movement_ts::date = %s;",
            (run_date,),
        )
        movements = int(cur.fetchone()[0])
    return orders, movements


def _delete_partial_run_date_rows(
    conn: psycopg2.extensions.connection, *, run_date: date
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM app.order_items
            WHERE order_id IN (
                SELECT order_id
                FROM app.orders
                WHERE order_ts::date = %s
            );
            """,
            (run_date,),
        )
        cur.execute(
            "DELETE FROM app.inventory_movements WHERE movement_ts::date = %s;",
            (run_date,),
        )
        cur.execute(
            "DELETE FROM app.orders WHERE order_ts::date = %s;",
            (run_date,),
        )


def _load_customer_ids(conn: psycopg2.extensions.connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute("SELECT customer_id FROM app.customers ORDER BY customer_id;")
        return [int(row[0]) for row in cur.fetchall()]


def _load_active_products(
    conn: psycopg2.extensions.connection,
) -> list[tuple[int, float]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT product_id, unit_price
            FROM app.products
            WHERE is_active = true
            ORDER BY product_id;
            """
        )
        return [(int(row[0]), float(row[1])) for row in cur.fetchall()]


def simulate_day(cfg: SimulationConfig) -> dict[str, int | str]:
    rng = random.Random(int(cfg.run_date.strftime("%Y%m%d")))
    conn = psycopg2.connect(cfg.dsn)
    conn.autocommit = False
    try:
        _set_session(conn)
        existing_orders, existing_movements = _count_run_date_rows(
            conn, run_date=cfg.run_date
        )
        if existing_orders > 0 and existing_movements > 0:
            summary = {
                "status": "skipped",
                "run_date": cfg.run_date.isoformat(),
                "orders": existing_orders,
                "movements": existing_movements,
            }
            print(json.dumps(summary, sort_keys=True))
            return summary

        if existing_orders > 0 or existing_movements > 0:
            _delete_partial_run_date_rows(conn, run_date=cfg.run_date)

        customer_ids = _load_customer_ids(conn)
        products = _load_active_products(conn)
        if not customer_ids:
            raise RuntimeError("app.customers is empty")
        if not products:
            raise RuntimeError("app.products has no active rows")

        orders_inserted = 0
        movements_inserted = 0
        base_ts = datetime.combine(cfg.run_date, time(9, 0), tzinfo=timezone.utc)

        with conn.cursor() as cur:
            for _ in range(cfg.orders_per_day):
                order_ts = base_ts + timedelta(
                    hours=rng.randint(0, 8), minutes=rng.randint(0, 59)
                )
                customer_id = rng.choice(customer_ids)
                status = rng.choice(("PAID", "SHIPPED", "PENDING"))
                cur.execute(
                    """
                    INSERT INTO app.orders (customer_id, status, order_ts, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING order_id;
                    """,
                    (customer_id, status, order_ts, order_ts, order_ts),
                )
                order_id = int(cur.fetchone()[0])
                orders_inserted += 1

                line_count = min(len(products), rng.randint(1, cfg.max_lines_per_order))
                for product_id, unit_price in rng.sample(products, k=line_count):
                    quantity = rng.randint(1, 4)
                    cur.execute(
                        """
                        INSERT INTO app.order_items (order_id, product_id, quantity, unit_price, updated_at)
                        VALUES (%s, %s, %s, %s, %s);
                        """,
                        (order_id, product_id, quantity, unit_price, order_ts),
                    )
                    cur.execute(
                        """
                        INSERT INTO app.inventory_movements (product_id, movement_ts, delta_qty, reason, updated_at)
                        VALUES (%s, %s, %s, %s, %s);
                        """,
                        (product_id, order_ts, -quantity, "ORDER_SHIPMENT", order_ts),
                    )
                    movements_inserted += 1

        conn.commit()
        summary = {
            "status": "generated",
            "run_date": cfg.run_date.isoformat(),
            "orders": orders_inserted,
            "movements": movements_inserted,
        }
        print(json.dumps(summary, sort_keys=True))
        return summary
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate deterministic current-day activity in app.* tables."
    )
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--run-date", required=True)
    parser.add_argument("--orders-per-day", type=int, default=25)
    parser.add_argument("--max-lines-per-order", type=int, default=3)
    args = parser.parse_args()

    simulate_day(
        SimulationConfig(
            dsn=args.dsn,
            run_date=date.fromisoformat(args.run_date),
            orders_per_day=args.orders_per_day,
            max_lines_per_order=args.max_lines_per_order,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
