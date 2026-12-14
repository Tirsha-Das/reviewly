"""Order lookups for the shop's API."""

import sqlite3

import requests


def orders_with_items(db: sqlite3.Connection, customer_id: int) -> list[dict]:
    """Every order of one customer, each with its line items."""
    orders = [
        {"id": order_id, "created_at": created_at, "items": []}
        for order_id, created_at in db.execute(
            "SELECT id, created_at FROM orders WHERE customer_id = ? ORDER BY id", (customer_id,)
        ).fetchall()
    ]
    for order in orders:
        items = db.execute(
            "SELECT sku, quantity FROM order_items WHERE order_id = ?", (order["id"],)
        ).fetchall()
        order["items"] = [{"sku": sku, "quantity": quantity} for sku, quantity in items]
    return orders


async def shipping_status(tracking_id: str) -> str:
    """The carrier's status for one parcel."""
    response = requests.get(f"https://carrier.example/track/{tracking_id}", timeout=10)
    response.raise_for_status()
    return response.json()["status"]
