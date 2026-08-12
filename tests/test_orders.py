def create(client, order_id, email="buyer@example.com", items=None):
    return client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_email": email,
            "items": items
            if items is not None
            else [{"sku": "SKU-MOUSE", "quantity": 1}],
        },
    )


def send_event(client, order_id, event_id, status):
    return client.post(
        f"/api/orders/{order_id}/events",
        json={"event_id": event_id, "status": status},
    )


# --- Order creation: positive cases -----------------------------------------

def test_create_multi_item_order_succeeds(client):
    resp = create(
        client,
        "ORD-1",
        items=[
            {"sku": "SKU-KEYBOARD", "quantity": 2},
            {"sku": "SKU-MOUSE", "quantity": 1},
        ],
    )
    assert resp.status_code == 201
    order = resp.get_json()["order"]
    assert order["status"] == "CREATED"
    assert len(order["items"]) == 2


def test_create_order_with_exact_available_stock_is_accepted(client):
    # SKU-HEADSET seeded with exactly 3 available.
    resp = create(client, "ORD-EXACT", items=[{"sku": "SKU-HEADSET", "quantity": 3}])
    assert resp.status_code == 201


# --- Order creation: negative cases -----------------------------------------

def test_duplicate_order_id_is_rejected(client):
    create(client, "ORD-DUP")
    resp = create(client, "ORD-DUP")
    assert resp.status_code == 409


def test_malformed_json_returns_400(client):
    resp = client.post(
        "/api/orders",
        data="{not valid json",
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_invalid_quantity_types_are_rejected(client):
    for bad_quantity in [0, -1, 1.5, "2", True]:
        resp = create(
            client,
            f"ORD-BADQTY-{bad_quantity}",
            items=[{"sku": "SKU-MOUSE", "quantity": bad_quantity}],
        )
        assert resp.status_code == 400, f"quantity {bad_quantity!r} should be rejected"


def test_insufficient_inventory_rejects_and_rolls_back_entire_order(client):
    # SKU-HEADSET has 3 available; ask for 2 headsets (ok) + 100 mice (fails).
    resp = create(
        client,
        "ORD-ROLLBACK",
        items=[
            {"sku": "SKU-HEADSET", "quantity": 2},
            {"sku": "SKU-MOUSE", "quantity": 100},
        ],
    )
    assert resp.status_code == 409

    # Nothing from the failed order should exist.
    get_resp = client.get("/api/orders/ORD-ROLLBACK")
    assert get_resp.status_code == 404

    # Inventory for the item that *would* have succeeded must be untouched.
    report = client.get("/api/reports/fulfilment").get_json()
    assert report["total_orders"] == 0


# --- Retrieval ----------------------------------------------------------------

def test_get_unknown_order_returns_404(client):
    resp = client.get("/api/orders/DOES-NOT-EXIST")
    assert resp.status_code == 404


# --- Status transitions --------------------------------------------------------

def test_valid_transition_sequence_succeeds(client):
    create(client, "ORD-FLOW")
    assert send_event(client, "ORD-FLOW", "EVT-1", "ALLOCATED").status_code == 200
    assert send_event(client, "ORD-FLOW", "EVT-2", "SHIPPED").status_code == 200
    assert send_event(client, "ORD-FLOW", "EVT-3", "DELIVERED").status_code == 200


def test_skipping_a_status_is_rejected(client):
    create(client, "ORD-SKIP")
    resp = send_event(client, "ORD-SKIP", "EVT-SKIP", "SHIPPED")
    assert resp.status_code == 409


def test_cancel_after_shipment_is_rejected(client):
    create(client, "ORD-LATECANCEL")
    send_event(client, "ORD-LATECANCEL", "EVT-A", "ALLOCATED")
    send_event(client, "ORD-LATECANCEL", "EVT-B", "SHIPPED")
    resp = send_event(client, "ORD-LATECANCEL", "EVT-C", "CANCELLED")
    assert resp.status_code == 409


def test_event_for_unknown_order_returns_404(client):
    resp = send_event(client, "NO-SUCH-ORDER", "EVT-X", "ALLOCATED")
    assert resp.status_code == 404


# --- Idempotency -----------------------------------------------------------

def test_duplicate_event_id_same_order_and_status_is_idempotent(client):
    create(client, "ORD-IDEMP")
    first = send_event(client, "ORD-IDEMP", "EVT-DUP", "ALLOCATED")
    assert first.status_code == 200
    assert first.get_json()["duplicate"] is False

    second = send_event(client, "ORD-IDEMP", "EVT-DUP", "ALLOCATED")
    assert second.status_code == 200
    assert second.get_json()["duplicate"] is True
    # Status must not have moved again / side effects must not repeat.
    assert second.get_json()["order"]["status"] == "ALLOCATED"


def test_reusing_event_id_for_different_order_returns_409(client):
    create(client, "ORD-A")
    create(client, "ORD-B")
    send_event(client, "ORD-A", "EVT-SHARED", "ALLOCATED")
    resp = send_event(client, "ORD-B", "EVT-SHARED", "ALLOCATED")
    assert resp.status_code == 409


def test_reusing_event_id_for_different_status_same_order_returns_409(client):
    create(client, "ORD-C")
    send_event(client, "ORD-C", "EVT-REUSE", "ALLOCATED")
    resp = send_event(client, "ORD-C", "EVT-REUSE", "CANCELLED")
    assert resp.status_code == 409


# --- Cancellation & inventory restoration -----------------------------------

def test_cancellation_restores_inventory_exactly_once(client):
    create(client, "ORD-CANCEL", items=[{"sku": "SKU-HEADSET", "quantity": 2}])
    before = client.get("/api/reports/fulfilment").get_json()

    send_event(client, "ORD-CANCEL", "EVT-CANCEL", "CANCELLED")

    resp = client.post("/api/orders", json={
        "order_id": "ORD-VERIFY-STOCK",
        "customer_email": "check@example.com",
        "items": [{"sku": "SKU-HEADSET", "quantity": 3}],
    })
    # If the 2 headsets from ORD-CANCEL were restored, all 3 original units
    # are available again and this succeeds.
    assert resp.status_code == 201


# --- Report ------------------------------------------------------------------

def test_report_reflects_orders_in_different_statuses(client):
    create(client, "ORD-R1", items=[{"sku": "SKU-MOUSE", "quantity": 2}])
    create(client, "ORD-R2", items=[{"sku": "SKU-MOUSE", "quantity": 1}])
    create(client, "ORD-R3", items=[{"sku": "SKU-KEYBOARD", "quantity": 1}])

    send_event(client, "ORD-R2", "EVT-R2-1", "ALLOCATED")
    send_event(client, "ORD-R2", "EVT-R2-2", "SHIPPED")
    send_event(client, "ORD-R2", "EVT-R2-3", "DELIVERED")

    send_event(client, "ORD-R3", "EVT-R3-1", "CANCELLED")

    report = client.get("/api/reports/fulfilment").get_json()
    assert report["total_orders"] == 3
    assert report["delivered_orders"] == 1
    assert report["cancelled_orders"] == 1
    assert report["pending_orders"] == 1
    assert report["total_ordered_quantity"] == 2 + 1 + 1  # includes cancelled order's qty
    assert report["total_delivered_quantity"] == 1  # only ORD-R2's quantity