# Defect Report

## 1. Order creation was not atomic

**Symptom:** `create_order` committed after inserting the order row, then
committed again after each item. If a later item failed (e.g. insufficient
inventory), the order row and any already-processed items/inventory
deductions remained committed in the database — an order could exist in a
partial, invalid state.

**Root cause:** Multiple `db.commit()` calls inside the write loop instead of
one transaction covering the whole operation.

**Fix:** All availability checks now run first (read-only, no writes). Only
if every item can be satisfied does the function perform the order insert
and all item/inventory writes, followed by a single `db.commit()`. Any
exception triggers `db.rollback()`.

**Proving test:** `test_insufficient_inventory_rejects_and_rolls_back_entire_order`
— creates an order where one item would succeed and another fails, then
asserts the order does not exist afterward (`GET` returns 404) and the
report shows zero orders.

## 2. Exact stock quantity was incorrectly rejected

**Symptom:** `inventory["available_quantity"] <= quantity` rejected an order
that requested exactly the available stock.

**Root cause:** Off-by-one comparison operator (`<=` instead of `<`).

**Fix:** Changed the check to `available_quantity < quantity`, which only
rejects when there is genuinely not enough stock.

**Proving test:** `test_create_order_with_exact_available_stock_is_accepted`
— orders exactly the seeded quantity of `SKU-HEADSET` (3) and asserts `201`.

## 3. Status transitions allowed skipping a stage

**Symptom:** `CREATED` allowed a direct jump to `SHIPPED`, bypassing
`ALLOCATED`, contrary to the required `CREATED -> ALLOCATED -> SHIPPED ->
DELIVERED` flow.

**Root cause:** The `ALLOWED_TRANSITIONS` map included `SHIPPED` as a valid
target directly from `CREATED`.

**Fix:** Rebuilt the transition map to only allow the next single step in
the sequence (plus cancellation from `CREATED`/`ALLOCATED`).

**Proving test:** `test_skipping_a_status_is_rejected` — attempts
`CREATED -> SHIPPED` directly and asserts `409`.

## 4. Cancellation was allowed after shipment

**Symptom:** `SHIPPED` allowed a transition to `CANCELLED`, but the spec
requires cancellation only from `CREATED` or `ALLOCATED`.

**Root cause:** Same transition map as above included `CANCELLED` as a
valid target from `SHIPPED`.

**Fix:** `SHIPPED` now only allows `DELIVERED`.

**Proving test:** `test_cancel_after_shipment_is_rejected`.

## 5. `GET /api/orders/{id}` returned 200 for a missing order

**Symptom:** A non-existent `order_id` returned HTTP `200` with
`{"order": null}` instead of `404`.

**Root cause:** `serialize_order`'s `None` result was serialized directly
without a not-found check.

**Fix:** The route now checks for `None` and returns a `404` JSON error.

**Proving test:** `test_get_unknown_order_returns_404`.

## 6. No input validation on order creation

**Symptom:** Missing/invalid `order_id`, `customer_email`, `items`, `sku`,
or `quantity` caused either a `500` (e.g. `KeyError` on a missing `sku`) or
silently accepted invalid data (e.g. a boolean or negative quantity, since
`int(True)` succeeds and `int(-1)` succeeds).

**Root cause:** No validation existed before the payload was used directly
in SQL statements.

**Fix:** Added `_validate_create_payload`, which checks types/non-emptiness
of `order_id` and `customer_email` (basic email pattern), that `items` is a
non-empty list of objects each with a valid `sku` and a positive integer
`quantity` (explicitly rejecting `bool`, since `bool` is a subclass of
`int` in Python), and rejects duplicate SKUs within one order. Also added a
`silent=True` malformed-JSON check returning `400`.

**Proving tests:** `test_malformed_json_returns_400`,
`test_invalid_quantity_types_are_rejected`.

## 7. Duplicate `order_id` could raise an uncaught `IntegrityError`

**Symptom:** Because `order_id` is a `PRIMARY KEY`, inserting a duplicate
would raise `sqlite3.IntegrityError`, producing an unhandled `500` instead
of the required `409`.

**Root cause:** No pre-check or exception handling around the insert.

**Fix:** Added an explicit pre-check `SELECT` for an existing `order_id`
(fast path, returns 409 immediately) plus a `try/except
sqlite3.IntegrityError` around the write as a safety net against races.

**Proving test:** `test_duplicate_order_id_is_rejected`.

## 8. No idempotency handling for duplicate `event_id`

**Symptom:** Resubmitting the same `event_id` had no special handling —
side effects (status update, inventory restoration on cancel) could repeat.

**Root cause:** `order_events` was never queried before inserting a new
event.

**Fix:** Before applying a transition, the handler looks up any existing
row with the same `event_id`. If it matches the same `order_id` and
`status`, it returns `200` with `"duplicate": true` and performs no writes.
If the `event_id` was used for a different order or a different status, it
returns `409`.

**Proving tests:**
`test_duplicate_event_id_same_order_and_status_is_idempotent`,
`test_reusing_event_id_for_different_order_returns_409`,
`test_reusing_event_id_for_different_status_same_order_returns_409`.

## 9. Event processing was not a single transaction

**Symptom:** Event insert, status update, and inventory restoration were
each committed separately — a failure partway through (e.g. during
inventory restoration) could leave the order's status updated without the
inventory actually being restored.

**Root cause:** Multiple `db.commit()` calls inside `add_event`, mirroring
defect #1.

**Fix:** All three writes now happen before a single `db.commit()`, with
`db.rollback()` on any exception.

**Proving test:** `test_cancellation_restores_inventory_exactly_once`
(cancels an order, then verifies the exact restored quantity is available
again for a new order).

## 10. Fulfilment report double-counted via join fan-out

**Symptom:** The original query joined `orders` to both `order_items` and
`order_events` in one `SELECT`. Because both joins are one-to-many, each
order's row was duplicated once per item × per event, inflating
`total_orders` (via `COUNT`) and `total_ordered_quantity` (via `SUM`) far
beyond the correct values.

**Root cause:** A single multi-join query used for logically independent
aggregates (order counts vs. item quantities), with an unnecessary
`order_events` join that wasn't even used in the output.

**Fix:** Split into three independent queries: one against `orders` alone
for the count-based fields, one against `order_items` for total ordered
quantity, and one against `order_items` joined to `orders` filtered to
`DELIVERED` for delivered quantity. No query joins more than the two tables
it actually needs, and none of them fan out order rows.

**Proving test:** `test_report_reflects_orders_in_different_statuses`
(creates three orders in different end states and asserts each report
field exactly).