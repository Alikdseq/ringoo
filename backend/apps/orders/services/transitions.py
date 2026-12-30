"""
Единый FSM переходов статуса заказа (fulfillment).

Статус оплаты (Order.payment_status / Payment) — отдельно; не смешивать.
"""

from __future__ import annotations

import logging

from django.db import transaction

from apps.orders.models import Order

logger = logging.getLogger(__name__)


class OrderTransitionError(Exception):
    def __init__(self, message: str, *, code: str = "invalid_transition"):
        self.message = message
        self.code = code
        super().__init__(message)


ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    Order.STATUS_NEW: frozenset({Order.STATUS_PROCESSING, Order.STATUS_CLOSED}),
    Order.STATUS_PROCESSING: frozenset({Order.STATUS_READY, Order.STATUS_CLOSED}),
    Order.STATUS_READY: frozenset({Order.STATUS_CLOSED}),
    Order.STATUS_CLOSED: frozenset(),
}


def normalize_status(status: str) -> str:
    """Legacy DB/API codes → текущий FSM."""
    if status in ("confirmed", "in_progress"):
        return Order.STATUS_PROCESSING
    if status in ("completed", "cancelled"):
        return Order.STATUS_CLOSED
    return status


def allowed_targets(current_status: str) -> frozenset[str]:
    return ALLOWED_TRANSITIONS.get(normalize_status(current_status), frozenset())


def _normalize_target(new_status: str, closure_result: str | None) -> tuple[str, str | None]:
    if new_status in ("confirmed", "in_progress"):
        return Order.STATUS_PROCESSING, None
    if new_status == "completed":
        return Order.STATUS_CLOSED, closure_result or Order.CLOSURE_COMPLETED
    if new_status == "cancelled":
        return Order.STATUS_CLOSED, Order.CLOSURE_CANCELLED
    return new_status, closure_result


@transaction.atomic
def transition_order_status(
    order: Order,
    new_status: str,
    *,
    reason: str = "",
    closure_result: str | None = None,
    allow_paid_cancel: bool = False,
    allow_system_override: bool = False,
    skip_onec_cancel: bool = False,
    allow_completed_cancel: bool = False,
) -> Order:
    """
    Идемпотентно при том же целевом состоянии.
    closed+cancelled → cancel_order_and_release_stock (release резерва).
    closed+completed → release резерва и списание quantity на складе-источнике
    каждой позиции (снимок 1С это списание учитывает, см. stock_ops.deducted_since).
    skip_onec_cancel=True — отмена пришла из 1С (не слать cancel обратно).
    allow_completed_cancel=True (только вместе со skip_onec_cancel) — отмена из 1С
    уже выданного заказа: списанный при выдаче товар возвращается на склад-источник.
    """
    new_status, closure_result = _normalize_target(new_status, closure_result)

    locked = Order.objects.select_for_update().prefetch_related("items").get(pk=order.pk)
    current_raw = locked.status
    current = normalize_status(current_raw)

    if new_status == Order.STATUS_CLOSED:
        if closure_result not in (
            Order.CLOSURE_COMPLETED,
            Order.CLOSURE_CANCELLED,
        ):
            raise OrderTransitionError(
                "Для status=closed обязателен result (completed|cancelled)",
                code="closure_result_required",
            )

    # Идемпотентность
    same_closed = (
        new_status == Order.STATUS_CLOSED
        and normalize_status(locked.status) == Order.STATUS_CLOSED
        and (
            locked.closure_result == closure_result
            or (locked.status == "cancelled" and closure_result == Order.CLOSURE_CANCELLED)
            or (locked.status == "completed" and closure_result == Order.CLOSURE_COMPLETED)
        )
    )
    same_open = new_status != Order.STATUS_CLOSED and normalize_status(locked.status) == new_status
    if same_closed or same_open:
        # Подтянуть legacy-код в новый при совпадении смысла
        if locked.status != new_status or (
            new_status == Order.STATUS_CLOSED and locked.closure_result != closure_result
        ):
            locked.status = new_status
            locked.closure_result = closure_result if new_status == Order.STATUS_CLOSED else None
            locked.save(update_fields=["status", "closure_result", "updated_at"])
        # Повтор completed/cancelled: снять «застрявший» резерв идемпотентно
        # (ключи release:order:… уже не дадут двойного снятия).
        if same_closed:
            from integrations.onec.orders import release_order_item_reservations

            if closure_result == Order.CLOSURE_COMPLETED:
                from integrations.onec.operations import on_order_fulfilled

                on_order_fulfilled(locked)
            release_order_item_reservations(
                locked,
                reason=(
                    "order_completed_release" if closure_result == Order.CLOSURE_COMPLETED else "order_cancel_release"
                ),
            )
            # Идемпотентная дозапись purchase (UniqueConstraint по dedupe_key).
            if closure_result == Order.CLOSURE_COMPLETED:
                try:
                    from apps.products.catalog_analytics import record_purchase_events

                    record_purchase_events(locked)
                except Exception:
                    logger.exception(
                        "catalog purchase analytics failed for order %s (idempotent)",
                        locked.pk,
                    )
                from apps.payments.settlement import ensure_settlement_receipt_operation

                ensure_settlement_receipt_operation(locked)
        return locked

    if (
        locked.cancel_request_status == Order.CANCEL_REQUEST_PENDING
        and not (new_status == Order.STATUS_CLOSED and closure_result == Order.CLOSURE_CANCELLED)
        and not skip_onec_cancel
        and not allow_system_override
    ):
        raise OrderTransitionError(
            "Отмена заказа ожидает подтверждения 1С — смена статуса недоступна",
            code="cancel_pending",
        )

    if (
        allow_completed_cancel
        and skip_onec_cancel
        and locked.is_fulfilled()
        and new_status == Order.STATUS_CLOSED
        and closure_result == Order.CLOSURE_CANCELLED
    ):
        from apps.orders.services import cancel_order_and_release_stock
        from integrations.onec.orders import restock_order_items_at_source

        cancelled = cancel_order_and_release_stock(
            locked,
            reason=reason or "completed_order_cancel",
            allow_paid=True,
            skip_onec_cancel=True,
        )
        restock_order_items_at_source(cancelled, reason=reason or "completed_order_cancel_restock")
        return cancelled

    if current == Order.STATUS_CLOSED and not allow_system_override:
        raise OrderTransitionError(
            f"Заказ уже завершён ({locked.display_status_code()})",
            code="order_closed",
        )

    if new_status not in allowed_targets(current_raw) and not allow_system_override:
        raise OrderTransitionError(
            f"Недопустимый переход статуса: {current_raw} → {new_status}",
            code="invalid_transition",
        )

    if allow_system_override and current == Order.STATUS_CLOSED and new_status != Order.STATUS_CLOSED:
        # Revive: снимаем результат закрытия
        locked.closure_result = None

    # Stage 5: нельзя перевести в «готов», пока товар со склада не подтверждён в магазине.
    if new_status == Order.STATUS_READY:
        transfer_state = getattr(locked, "transfer_state", Order.TRANSFER_NONE) or Order.TRANSFER_NONE
        if transfer_state == Order.TRANSFER_AWAITING_ARRIVAL:
            raise OrderTransitionError(
                "Товар ещё не поступил в магазин выдачи. Сначала подтвердите прибытие.",
                code="transfer_awaiting_arrival",
            )

    if new_status == Order.STATUS_CLOSED and closure_result == Order.CLOSURE_CANCELLED:
        from apps.orders.services import cancel_order_and_release_stock

        return cancel_order_and_release_stock(
            locked,
            reason=reason or "status_transition_cancel",
            allow_paid=allow_paid_cancel,
            skip_onec_cancel=skip_onec_cancel,
        )

    locked.status = new_status
    update_fields = ["status", "updated_at"]
    if new_status == Order.STATUS_CLOSED:
        locked.closure_result = closure_result
        update_fields.append("closure_result")
    elif locked.closure_result is not None:
        locked.closure_result = None
        update_fields.append("closure_result")

    locked.save(update_fields=update_fields)
    logger.info(
        "Order %s status %s → %s%s%s",
        locked.order_number,
        current_raw,
        new_status,
        f"/{closure_result}" if closure_result else "",
        f" ({reason})" if reason else "",
    )

    # Выдача заказа: резерв закрывается и проданное списывается там, где было зарезервировано.
    if new_status == Order.STATUS_CLOSED and closure_result == Order.CLOSURE_COMPLETED:
        from integrations.onec.operations import on_order_fulfilled
        from integrations.onec.orders import deduct_order_items_at_source, release_order_item_reservations

        # Выдача во время ожидающей отмены: отмена в 1С не отправляется, запрос снимается.
        on_order_fulfilled(locked)
        release_order_item_reservations(locked, reason=reason or "order_completed_release")
        deduct_order_items_at_source(locked, reason=reason or "order_completed_deduction")
        try:
            from apps.products.catalog_analytics import record_purchase_events

            record_purchase_events(locked)
        except Exception:
            logger.exception("catalog purchase analytics failed for order %s", locked.pk)
        from apps.payments.settlement import ensure_settlement_receipt_operation

        ensure_settlement_receipt_operation(locked)

    # Уведомление «готов к выдаче» — только после реального перехода в ready
    # и не раньше подтверждения прибытия (gate выше).
    if new_status == Order.STATUS_READY and locked.ready_notified_at is None:
        order_pk = locked.pk

        def _enqueue_ready_notify():
            try:
                from apps.orders.tasks import send_order_ready_notification

                send_order_ready_notification.delay(str(order_pk))
            except Exception:
                logger.exception(
                    "failed to enqueue ready notification for order %s", order_pk
                )

        transaction.on_commit(_enqueue_ready_notify)

    return locked
