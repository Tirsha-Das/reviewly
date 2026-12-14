"""Order lookups for the shop's API."""

import sqlite3

import httpx


def orders_with_items(db: sqlite3.Connection, customer_id: int) -> list[dict]:
    """Every order of one customer, each with its line items, in one query."""
    rows = db.execute(
        "SELECT o.id, o.created_at, i.sku, i.quantity "
        "FROM orders o LEFT JOIN order_items i ON i.order_id = o.id "
        "WHERE o.customer_id = ? ORDER BY o.id",
        (customer_id,),
    ).fetchall()
    orders: dict[int, dict] = {}
    for order_id, created_at, sku, quantity in rows:
        order = orders.setdefault(order_id, {"id": order_id, "created_at": created_at, "items": []})
        if sku is not None:
            order["items"].append({"sku": sku, "quantity": quantity})
    return list(orders.values())


async def shipping_status(client: httpx.AsyncClient, tracking_id: str) -> str:
    """The carrier's status for one parcel."""
    response = await client.get(f"https://carrier.example/track/{tracking_id}", timeout=10)
    response.raise_for_status()
    return response.json()["status"]
