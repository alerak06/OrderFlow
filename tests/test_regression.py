"""Testy regresji: istniejące funkcje po dodaniu anulowania (AC-18, AC-26 – AC-28)."""

from datetime import datetime

import pytest

from cancellation import cancel_order
from orders import (
    MANAGEABLE_ORDER_STATUSES,
    build_order_report,
    change_order_status,
    find_order_by_id,
)


NOW = datetime(2026, 12, 10, 12, 0, 0)


def make_order(order_id, status, total=100.0):
    return {
        "id": order_id,
        "customer_id": "CUS-001",
        "created_at": "2026-12-10T11:55:00",
        "status": status,
        "payment_method": "CARD",
        "delivery_method": "COURIER",
        "items": [],
        "total": total,
    }


def test_standard_status_change_does_not_offer_cancelled():
    assert "CANCELLED" not in MANAGEABLE_ORDER_STATUSES

    order = make_order("ORD-0001", "NEW")
    with pytest.raises(ValueError):
        change_order_status(order, "CANCELLED")
    assert order["status"] == "NEW"


def test_delivered_can_still_go_back_to_new():
    order = make_order("ORD-0001", "DELIVERED")

    change_order_status(order, "NEW")

    assert order["status"] == "NEW"


def test_cancelled_order_status_cannot_be_changed():
    order = make_order("ORD-0001", "NEW")
    cancel_order(order, NOW)

    with pytest.raises(ValueError):
        change_order_status(order, "NEW")
    assert order["status"] == "CANCELLED"


def test_cancelled_order_stays_visible_in_search_and_report():
    orders = [make_order("ORD-0001", "NEW", 50.0), make_order("ORD-0002", "PAID", 70.0)]
    cancel_order(orders[0], NOW)

    found = find_order_by_id(orders, "ord-0001")
    report = build_order_report(orders)

    assert found is orders[0]
    assert found["status"] == "CANCELLED"
    assert report["order_count"] == 2
    assert report["status_counts"]["CANCELLED"] == 1
    assert report["status_values"]["CANCELLED"] == 50.0
    assert report["total_value"] == 120.0
