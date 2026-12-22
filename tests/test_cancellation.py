"""Testy anulowania zamówienia (logika i obsługa w konsoli)."""

import json
import shutil
from datetime import datetime, timedelta

import pytest

import main
import storage
from cancellation import (
    INVALID_DATE_REASON,
    cancel_order,
    check_cancellation,
    requires_manual_refund,
)


NOW = datetime(2026, 12, 10, 12, 0, 0)


def make_order(status, minutes_ago=0, seconds_ago=0, payment_method="CARD", **overrides):
    """Buduje zamówienie testowe utworzone określony czas przed NOW."""
    created_at = NOW - timedelta(minutes=minutes_ago, seconds=seconds_ago)
    order = {
        "id": "ORD-0999",
        "customer_id": "CUS-001",
        "created_at": created_at.isoformat(timespec="seconds"),
        "status": status,
        "payment_method": payment_method,
        "delivery_method": "COURIER",
        "items": [{"product_id": "PRD-001", "quantity": 1, "unit_price": 100.0}],
        "total": 100.0,
    }
    order.update(overrides)
    return order


# --- Reguły statusów i limitów czasu (AC-01 – AC-09) -----------------------


@pytest.mark.parametrize("minutes_ago", [0, 5, 60 * 24 * 200])
def test_new_order_can_always_be_cancelled(minutes_ago):
    order = make_order("NEW", minutes_ago=minutes_ago)

    assert check_cancellation(order, NOW) == (True, None)


@pytest.mark.parametrize(
    ("status", "minutes", "seconds", "allowed"),
    [
        ("PAID", 0, 0, True),
        ("PAID", 29, 59, True),
        ("PAID", 30, 0, True),
        ("PAID", 30, 1, False),
        ("PROCESSING", 0, 0, True),
        ("PROCESSING", 15, 0, True),
        ("PROCESSING", 15, 1, False),
    ],
)
def test_time_limit_boundaries(status, minutes, seconds, allowed):
    order = make_order(status, minutes_ago=minutes, seconds_ago=seconds)

    result, reason = check_cancellation(order, NOW)

    assert result is allowed
    if not allowed:
        assert "limit" in reason.lower()


@pytest.mark.parametrize(
    ("status", "expected_reason"),
    [
        ("SHIPPED", "przekazane do dostawy"),
        ("DELIVERED", "dostarczone"),
        ("CANCELLED", "już anulowane"),
    ],
)
def test_non_cancellable_statuses_are_rejected_even_when_fresh(status, expected_reason):
    order = make_order(status, minutes_ago=0)

    allowed, reason = check_cancellation(order, NOW)

    assert allowed is False
    assert expected_reason in reason


@pytest.mark.parametrize("payment_method", ["CARD", "TRANSFER", "CASH_ON_DELIVERY"])
def test_payment_method_does_not_affect_permission(payment_method):
    order = make_order("PAID", minutes_ago=10, payment_method=payment_method)

    assert check_cancellation(order, NOW) == (True, None)


# --- Niepoprawna data utworzenia (AC-23, AC-24) -----------------------------


@pytest.mark.parametrize("status", ["PAID", "PROCESSING"])
@pytest.mark.parametrize("bad_value", [None, "", "   ", "wczoraj", "2026-13-40T10:00:00"])
def test_invalid_created_at_blocks_timed_statuses(status, bad_value):
    order = make_order(status, created_at=bad_value)

    assert check_cancellation(order, NOW) == (False, INVALID_DATE_REASON)


@pytest.mark.parametrize("status", ["PAID", "PROCESSING"])
def test_missing_created_at_field_blocks_timed_statuses(status):
    order = make_order(status)
    del order["created_at"]

    assert check_cancellation(order, NOW) == (False, INVALID_DATE_REASON)


@pytest.mark.parametrize("status", ["PAID", "PROCESSING"])
def test_future_created_at_is_treated_as_invalid(status):
    order = make_order(status, created_at=(NOW + timedelta(seconds=1)).isoformat())

    assert check_cancellation(order, NOW) == (False, INVALID_DATE_REASON)


def test_new_order_with_invalid_date_can_be_cancelled():
    order = make_order("NEW", created_at="niepoprawna data")

    assert check_cancellation(order, NOW) == (True, None)


# --- Informacja o zwrocie (AC-19 – AC-21) -----------------------------------


@pytest.mark.parametrize(
    ("status", "payment_method", "expected"),
    [
        ("PAID", "CARD", True),
        ("PAID", "TRANSFER", True),
        ("PROCESSING", "CARD", True),
        ("PROCESSING", "TRANSFER", True),
        ("PAID", "CASH_ON_DELIVERY", False),
        ("PROCESSING", "CASH_ON_DELIVERY", False),
        ("NEW", "CARD", False),
        ("NEW", "TRANSFER", False),
        ("NEW", "CASH_ON_DELIVERY", False),
    ],
)
def test_manual_refund_matrix(status, payment_method, expected):
    order = make_order(status, minutes_ago=1, payment_method=payment_method)

    assert requires_manual_refund(order) is expected
    assert cancel_order(order, NOW) is expected


# --- Zmiana danych (AC-14, AC-17, AC-21) -------------------------------------


def test_cancel_changes_only_status():
    order = make_order("PAID", minutes_ago=10)
    before = dict(order)

    cancel_order(order, NOW)

    assert order["status"] == "CANCELLED"
    assert {key: value for key, value in order.items() if key != "status"} == {
        key: value for key, value in before.items() if key != "status"
    }
    assert set(order) == set(before)


def test_cancel_rechecks_rules_and_leaves_order_untouched_on_refusal():
    order = make_order("PROCESSING", minutes_ago=14)
    before = dict(order)

    assert check_cancellation(order, NOW)[0] is True
    with pytest.raises(ValueError, match="limit"):
        cancel_order(order, NOW + timedelta(minutes=2))

    assert order == before


# --- Obsługa w konsoli: handle_order_cancellation ----------------------------


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Kopia danych w katalogu tymczasowym; prawdziwe data/ nie jest zapisywane."""
    for source in (storage.PROJECT_DIRECTORY / "data").glob("*.json"):
        shutil.copy(source, tmp_path / source.name)
    monkeypatch.setattr(storage, "DATA_DIRECTORY", tmp_path)
    return tmp_path


def read_orders(directory):
    with (directory / "orders.json").open(encoding="utf-8") as file:
        return json.load(file)


def write_orders(directory, orders):
    with (directory / "orders.json").open("w", encoding="utf-8") as file:
        json.dump(orders, file, ensure_ascii=False, indent=2)


def add_test_order(directory, order):
    orders = read_orders(directory)
    orders.append(order)
    write_orders(directory, orders)


def fake_inputs(monkeypatch, answers):
    """Podmienia input; zapisuje zadane pytania, żeby testy mogły je sprawdzić."""
    remaining = list(answers)
    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        return remaining.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def fixed_now(monkeypatch, *moments):
    """Podmienia bieżący czas; kolejne wywołania zwracają kolejne wartości."""
    remaining = list(moments)

    def fake_now():
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    monkeypatch.setattr(main, "get_current_datetime", fake_now)


@pytest.mark.parametrize("answer", ["t", "T", " tak ", "TAK"])
def test_handler_cancels_after_confirmation(data_dir, monkeypatch, capsys, answer):
    add_test_order(data_dir, make_order("PAID", minutes_ago=5, payment_method="CARD"))
    fixed_now(monkeypatch, NOW)
    fake_inputs(monkeypatch, ["ord-0999", answer])

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    saved = next(order for order in read_orders(data_dir) if order["id"] == "ORD-0999")
    assert saved["status"] == "CANCELLED"
    assert "Zamówienie: ORD-0999" in output
    assert "Status: PAID" in output
    assert "Płatność: CARD" in output
    assert "ORD-0999 zostało anulowane. Status: CANCELLED." in output
    assert "Zwrot środków" in output


def test_handler_shows_no_refund_message_for_cash_on_delivery(data_dir, monkeypatch, capsys):
    add_test_order(
        data_dir,
        make_order("PAID", minutes_ago=5, payment_method="CASH_ON_DELIVERY"),
    )
    fixed_now(monkeypatch, NOW)
    fake_inputs(monkeypatch, ["ORD-0999", "t"])

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert "zostało anulowane" in output
    assert "Zwrot środków" not in output


@pytest.mark.parametrize("answer", ["n", "", "x", "nie", "yes"])
def test_handler_does_not_save_without_clear_confirmation(data_dir, monkeypatch, capsys, answer):
    add_test_order(data_dir, make_order("NEW"))
    before = (data_dir / "orders.json").read_bytes()
    fixed_now(monkeypatch, NOW)
    fake_inputs(monkeypatch, ["ORD-0999", answer])

    main.handle_order_cancellation()

    assert "Anulowanie przerwane" in capsys.readouterr().out
    assert (data_dir / "orders.json").read_bytes() == before


def test_handler_rejects_before_asking_for_confirmation(data_dir, monkeypatch, capsys):
    add_test_order(data_dir, make_order("SHIPPED"))
    before = (data_dir / "orders.json").read_bytes()
    fixed_now(monkeypatch, NOW)
    prompts = fake_inputs(monkeypatch, ["ORD-0999"])

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert "Nie można anulować zamówienia ORD-0999" in output
    assert "przekazane do dostawy" in output
    assert len(prompts) == 1
    assert (data_dir / "orders.json").read_bytes() == before


def test_handler_rechecks_limit_after_confirmation(data_dir, monkeypatch, capsys):
    add_test_order(data_dir, make_order("PAID", minutes_ago=29))
    before = (data_dir / "orders.json").read_bytes()
    fixed_now(monkeypatch, NOW, NOW + timedelta(minutes=2))
    fake_inputs(monkeypatch, ["ORD-0999", "t"])

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert "Minął limit czasu" in output
    assert "zostało anulowane" not in output
    assert (data_dir / "orders.json").read_bytes() == before


@pytest.mark.parametrize(
    ("order_id", "expected"),
    [
        ("12345", "format ORD-0001"),
        ("ORD-9999", "Nie znaleziono zamówienia o ID ORD-9999"),
    ],
)
def test_handler_reports_bad_or_unknown_id(data_dir, monkeypatch, capsys, order_id, expected):
    before = (data_dir / "orders.json").read_bytes()
    fake_inputs(monkeypatch, [order_id])

    main.handle_order_cancellation()

    assert expected in capsys.readouterr().out
    assert (data_dir / "orders.json").read_bytes() == before


def test_save_failure_is_reported_and_file_is_unchanged(data_dir, monkeypatch, capsys):
    add_test_order(data_dir, make_order("NEW"))
    before = (data_dir / "orders.json").read_bytes()
    fixed_now(monkeypatch, NOW)

    def failing_replace(self, target):
        raise OSError("dysk niedostępny")

    monkeypatch.setattr(type(data_dir), "replace", failing_replace)
    fake_inputs(monkeypatch, ["6", "ORD-0999", "t", "0"])

    main.main()

    output = capsys.readouterr().out
    assert "Błąd danych: Nie można zapisać pliku orders.json." in output
    assert (data_dir / "orders.json").read_bytes() == before


def test_menu_option_six_starts_cancellation(data_dir, monkeypatch, capsys):
    add_test_order(data_dir, make_order("NEW"))
    fixed_now(monkeypatch, NOW)
    fake_inputs(monkeypatch, ["6", "ORD-0999", "t", "0"])

    main.main()

    output = capsys.readouterr().out
    assert "6. Anuluj zamówienie" in output
    saved = next(order for order in read_orders(data_dir) if order["id"] == "ORD-0999")
    assert saved["status"] == "CANCELLED"
