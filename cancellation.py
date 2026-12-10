"""Reguły anulowania zamówienia przez Dział Obsługi Klienta.

Moduł zawiera wyłącznie logikę biznesową: nie czyta wejścia, nie wypisuje
komunikatów i nie zapisuje danych. Bieżący czas jest przekazywany jako
parametr ``now``, dzięki czemu reguły można testować bez zależności od zegara.
"""

from datetime import datetime, timedelta


CANCELLED_STATUS = "CANCELLED"

CANCELLATION_TIME_LIMITS = {
    "PAID": timedelta(minutes=30),
    "PROCESSING": timedelta(minutes=15),
}

NON_CANCELLABLE_REASONS = {
    "SHIPPED": "Zamówienie zostało już przekazane do dostawy.",
    "DELIVERED": "Zamówienie zostało już dostarczone.",
    "CANCELLED": "Zamówienie jest już anulowane.",
}

REFUND_PAYMENT_METHODS = {"CARD", "TRANSFER"}
REFUND_STATUSES = {"PAID", "PROCESSING"}

INVALID_DATE_REASON = "Nie można ocenić limitu czasu: niepoprawna data utworzenia."


def parse_created_at(order):
    """Zwraca datę utworzenia zamówienia albo None, gdy jest brak lub błąd."""
    value = order.get("created_at")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def format_limit(limit):
    """Zwraca limit w minutach do komunikatu dla pracownika."""
    return f"{int(limit.total_seconds() // 60)} min"


def check_cancellation(order, now):
    """Sprawdza, czy zamówienie można anulować w chwili ``now``.

    Zwraca krotkę ``(allowed, reason)``. Gdy anulowanie jest dozwolone,
    ``reason`` ma wartość None. Funkcja nie zmienia zamówienia.
    Status jest sprawdzany przed czasem.
    """
    status = order.get("status")

    if status in NON_CANCELLABLE_REASONS:
        return False, NON_CANCELLABLE_REASONS[status]

    if status == "NEW":
        return True, None

    limit = CANCELLATION_TIME_LIMITS.get(status)
    if limit is None:
        return False, f"Nie można anulować zamówienia o statusie {status}."

    created_at = parse_created_at(order)
    if created_at is None:
        return False, INVALID_DATE_REASON

    elapsed = now - created_at
    if elapsed < timedelta(0):
        return False, INVALID_DATE_REASON

    if elapsed > limit:
        return False, (
            f"Minął limit czasu na anulowanie zamówienia o statusie {status} "
            f"({format_limit(limit)} od utworzenia)."
        )

    return True, None


def requires_manual_refund(order):
    """Mówi, czy po anulowaniu trzeba ręcznie zwrócić środki klientowi.

    Wynik zależy od statusu sprzed anulowania, więc funkcję trzeba wywołać
    przed zmianą statusu na CANCELLED.
    """
    return (
        order.get("payment_method") in REFUND_PAYMENT_METHODS
        and order.get("status") in REFUND_STATUSES
    )


def cancel_order(order, now):
    """Anuluje zamówienie po ponownym sprawdzeniu reguł.

    Zgłasza ValueError z przyczyną, gdy anulowanie nie jest dozwolone.
    Zmienia wyłącznie pole ``status``. Zwraca True, gdy pracownik powinien
    dostać informację o ręcznym zwrocie środków.
    """
    allowed, reason = check_cancellation(order, now)
    if not allowed:
        raise ValueError(reason)

    refund_needed = requires_manual_refund(order)
    order["status"] = CANCELLED_STATUS
    return refund_needed
