import re
import sqlite3
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from .db import get_db


api = Blueprint("api", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# CREATED -> ALLOCATED -> SHIPPED -> DELIVERED
# CANCELLED only from CREATED or ALLOCATED. No transition from DELIVERED/CANCELLED.
ALLOWED_TRANSITIONS = {
    "CREATED": {"ALLOCATED", "CANCELLED"},
    "ALLOCATED": {"SHIPPED", "CANCELLED"},
    "SHIPPED": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def error_response(message, status, **extra):
    body = {"error": message}
    body.update(extra)
    return jsonify(body), status


def serialize_order(db, order_id):
    order = db.execute(
        "SELECT order_id, customer_email, status, created_at FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if order is None:
        return None

    items = db.execute(
        "SELECT sku, quantity FROM order_items WHERE order_id = ? ORDER BY id",
        (order_id,),
    ).fetchall()
    return {
        "order_id": order["order_id"],
        "customer_email": order["customer_email"],
        "status": order["status"],
        "created_at": order["created_at"],
        "items": [dict(item) for item in items],
    }


def _is_valid_quantity(value):
    # Reject bool (bool is a subclass of int), float, numeric strings, zero, negatives.
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _validate_create_payload(payload):
    if not isinstance(payload, dict):
        return "Request body must be a JSON object"

    order_id = payload.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return "order_id is required and must be a non-empty string"

    customer_email = payload.get("customer_email")
    if not isinstance(customer_email, str) or not EMAIL_RE.match(customer_email):
        return "customer_email is required and must be a plausibly valid email address"

    items = payload.get("items")
    if not isinstance(items, list) or len(items) == 0:
        return "items must be a non-empty array"

    seen_skus = set()
    for item in items:
        if not isinstance(item, dict):
            return "each item must be an object with sku and quantity"
        sku = item.get("sku")
        if not isinstance(sku, str) or not sku.strip():
            return "each item requires a non-empty sku"
        if sku in seen_skus:
            return f"duplicate sku in order: {sku}"
        seen_skus.add(sku)
        if not _is_valid_quantity(item.get("quantity")):
            return f"quantity for {sku} must be a positive integer"

    return None


@api.get("/health")
def health():
    return jsonify({"status": "ok"})


@api.post("/api/orders")
def create_order():
    payload = request.get_json(silent=True)
    if payload is None:
        return error_response("Malformed JSON body", 400)

    validation_error = _validate_create_payload(payload)
    if validation_error:
        return error_response(validation_error, 400)

    order_id = payload["order_id"]
    customer_email = payload["customer_email"]
    items = payload["items"]

    db = get_db()

    existing = db.execute(
        "SELECT 1 FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    if existing is not None:
        return error_response("Order already exists", 409, order_id=order_id)

    # Validate stock availability for every item before writing anything,
    # so a failure partway through never leaves a partial order behind.
    for item in items:
        sku = item["sku"]
        quantity = item["quantity"]
        inventory = db.execute(
            "SELECT available_quantity FROM inventory WHERE sku = ?", (sku,)
        ).fetchone()
        if inventory is None:
            return error_response("Unknown sku", 400, sku=sku)
        if inventory["available_quantity"] < quantity:
            return error_response("Insufficient inventory", 409, sku=sku)

    try:
        db.execute(
            "INSERT INTO orders(order_id, customer_email, status, created_at) VALUES (?, ?, ?, ?)",
            (order_id, customer_email, "CREATED", utc_now()),
        )
        for item in items:
            sku = item["sku"]
            quantity = item["quantity"]
            db.execute(
                "UPDATE inventory SET available_quantity = available_quantity - ? WHERE sku = ?",
                (quantity, sku),
            )
            db.execute(
                "INSERT INTO order_items(order_id, sku, quantity) VALUES (?, ?, ?)",
                (order_id, sku, quantity),
            )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return error_response("Order already exists", 409, order_id=order_id)
    except Exception:
        db.rollback()
        raise

    return jsonify({"order": serialize_order(db, order_id)}), 201


@api.get("/api/orders/<order_id>")
def get_order(order_id):
    db = get_db()
    order = serialize_order(db, order_id)
    if order is None:
        return error_response("Order not found", 404)
    return jsonify({"order": order}), 200


@api.post("/api/orders/<order_id>/events")
def add_event(order_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return error_response("Malformed JSON body", 400)

    event_id = payload.get("event_id")
    new_status = payload.get("status")

    if not isinstance(event_id, str) or not event_id.strip():
        return error_response("event_id is required and must be a non-empty string", 400)
    if not isinstance(new_status, str) or not new_status.strip():
        return error_response("status is required and must be a non-empty string", 400)

    db = get_db()

    order = db.execute(
        "SELECT order_id, status FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    if order is None:
        return error_response("Order not found", 404)

    existing_event = db.execute(
        "SELECT order_id, new_status FROM order_events WHERE event_id = ?",
        (event_id,),
    ).fetchone()

    if existing_event is not None:
        same_order_and_status = (
            existing_event["order_id"] == order_id
            and existing_event["new_status"] == new_status
        )
        if same_order_and_status:
            return (
                jsonify(
                    {
                        "event_id": event_id,
                        "duplicate": True,
                        "order": serialize_order(db, order_id),
                    }
                ),
                200,
            )
        return error_response(
            "event_id already used for a different order or status", 409
        )

    if new_status not in ALLOWED_TRANSITIONS.get(order["status"], set()):
        return error_response(
            "Invalid status transition",
            409,
            **{"from": order["status"], "to": new_status},
        )

    try:
        db.execute(
            "INSERT INTO order_events(event_id, order_id, new_status, created_at) VALUES (?, ?, ?, ?)",
            (event_id, order_id, new_status, utc_now()),
        )
        db.execute(
            "UPDATE orders SET status = ? WHERE order_id = ?", (new_status, order_id)
        )

        if new_status == "CANCELLED":
            items = db.execute(
                "SELECT sku, quantity FROM order_items WHERE order_id = ?",
                (order_id,),
            ).fetchall()
            for item in items:
                db.execute(
                    "UPDATE inventory SET available_quantity = available_quantity + ? WHERE sku = ?",
                    (item["quantity"], item["sku"]),
                )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return (
        jsonify(
            {
                "event_id": event_id,
                "duplicate": False,
                "order": serialize_order(db, order_id),
            }
        ),
        200,
    )


@api.get("/api/reports/fulfilment")
def fulfilment_report():
    db = get_db()

    totals = db.execute(
        """
        SELECT
            COUNT(*) AS total_orders,
            SUM(CASE WHEN status = 'DELIVERED' THEN 1 ELSE 0 END) AS delivered_orders,
            SUM(CASE WHEN status = 'CANCELLED' THEN 1 ELSE 0 END) AS cancelled_orders,
            SUM(CASE WHEN status IN ('CREATED', 'ALLOCATED', 'SHIPPED') THEN 1 ELSE 0 END) AS pending_orders
        FROM orders
        """
    ).fetchone()

    # Quantity aggregates are computed separately from `totals` (and from each
    # other) so that the one-to-many join against order_items never inflates
    # order counts, and delivered quantity is never mixed with ordered quantity.
    ordered_qty = db.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS qty FROM order_items"
    ).fetchone()

    delivered_qty = db.execute(
        """
        SELECT COALESCE(SUM(oi.quantity), 0) AS qty
        FROM order_items oi
        JOIN orders o ON o.order_id = oi.order_id
        WHERE o.status = 'DELIVERED'
        """
    ).fetchone()

    return jsonify(
        {
            "total_orders": totals["total_orders"] or 0,
            "delivered_orders": totals["delivered_orders"] or 0,
            "cancelled_orders": totals["cancelled_orders"] or 0,
            "pending_orders": totals["pending_orders"] or 0,
            "total_ordered_quantity": ordered_qty["qty"] or 0,
            "total_delivered_quantity": delivered_qty["qty"] or 0,
        }
    )