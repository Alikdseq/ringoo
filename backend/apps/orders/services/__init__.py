"""Сервисные операции над заказами (отмена, резерв, обезличивание)."""

from __future__ import annotations

import logging

from django.db import transaction

from apps.orders.models import Order

logger = logging.getLogger(__name__)


class OrderCancelError(Exception):
    """Бизнес-отказ в отмене заказа (FUNC-002 / FUNC-009)."""

    def __init__(self, message: str, *, code: str = "cancel_denied"):
        self.message = message
        self.code = code
        super().__init__(message)


class TransferConfirmError(Exception):
    """Отказ в подтверждении прибытия со склада (Stage 5)."""

    def __init__(self, message: str, *, code: str = "transfer_confirm_denied"):
        self.message = message
        self.code = code
        super().__init__(message)


def order_has_successful_payment(order: Order) -> bool:
    """
    Успешная/блокирующая онлайн-оплата: отмена без refund flow запрещена.
    Наличные / карта при получении не создают Payment.STATUS_PAID.
    """
    from apps.payments.models import Payment

    return order.payments.filter(
        status__in=(
            Payment.STATUS_PAID,
            Payment.STATUS_NEEDS_REVIEW,
        )
    ).exists()


def customer_may_cancel_order(order: Order) -> bool:
    """Статусы + отсутствие успешной оплаты."""
    from apps.orders.services.transitions import normalize_status

    if normalize_status(order.status) not in (
        Order.STATUS_NEW,
        Order.STATUS_PROCESSING,
    ):
        return False
    if order.is_cancelled():
        return False
    if order.cancel_request_status != Order.CANCEL_REQUEST_NONE:
        return False
    if order_has_successful_payment(order):
        return False
    if order.payment_status == Order.PAYMENT_STATUS_PAID:
        return False
    return True


@transaction.atomic
def cancel_order_and_release_stock(
    order: Order,
    *,
    reason: str = "",
    allow_paid: bool = False,
    skip_onec_cancel: bool = False,
) -> Order:
    """
    Единый путь отмены заказа (FUNC-002 / SEC-003).

    Документ заказа мог попасть в 1С → в журнале ставится операция отмены, заказ
    остаётся активным с cancel_request_status=pending (резерв не снимается), пока
    1С не подтвердит cancelled/alreadyCancelled; затем этот же путь вызывается
    с skip_onec_cancel=True. Иначе: status=closed + result=cancelled → release резерва.

    Идемпотентно для уже отменённых и для уже запрошенной отмены.
    skip_onec_cancel: отмена пришла из 1С или подтверждена 1С — не слать cancel обратно.
    """
    locked = Order.objects.select_for_update().prefetch_related("items", "payments").get(pk=order.pk)
    was_active = not locked.is_cancelled()

    if (
        was_active
        and not allow_paid
        and locked.cancel_request_status != Order.CANCEL_REQUEST_PENDING
        and (order_has_successful_payment(locked) or locked.payment_status == Order.PAYMENT_STATUS_PAID)
    ):
        raise OrderCancelError(
            "Заказ уже оплачен. Для отмены и возврата обратитесь в поддержку.",
            code="paid_order_cancel_forbidden",
        )

    if was_active and not skip_onec_cancel:
        from integrations.onec.operations import CANCEL_BLOCKED, CANCEL_PENDING, request_onec_cancel

        decision = request_onec_cancel(locked, reason=reason, allow_paid=allow_paid)
        if decision == CANCEL_PENDING:
            return locked
        if decision == CANCEL_BLOCKED:
            raise OrderCancelError(
                "1С не подтвердила отмену заказа. Обратитесь в поддержку.",
                code="onec_cancel_rejected",
            )
    elif was_active:
        from integrations.onec.operations import on_order_cancelled_externally

        on_order_cancelled_externally(locked)

    if was_active:
        locked.status = Order.STATUS_CLOSED
        locked.closure_result = Order.CLOSURE_CANCELLED
        locked.cancel_request_status = Order.CANCEL_REQUEST_NONE
        locked.save(update_fields=["status", "closure_result", "cancel_request_status", "updated_at"])
        logger.info(
            "Order %s cancelled%s",
            locked.order_number,
            f" ({reason})" if reason else "",
        )

        from integrations.onec.orders import release_order_item_reservations

        release_order_item_reservations(locked, reason=reason or "order_cancel_release")

        if not skip_onec_cancel:
            order_pk = locked.pk

            def _enqueue_onec_cancel():
                from apps.orders.tasks import enqueue_order_cancel

                enqueue_order_cancel(order_pk)

            transaction.on_commit(_enqueue_onec_cancel)

    return locked


@transaction.atomic
def confirm_order_transfer_arrival(order: Order) -> Order:
    """
    Сотрудник подтверждает прибытие товара со внутреннего склада в магазин выдачи.
    Не меняет status и не шлёт уведомление о готовности.

    Идемпотентно при transfer_state=arrived.
    Запрещено для terminal/cancelled и для заказов без awaiting_arrival.
    """
    locked = Order.objects.select_for_update().get(pk=order.pk)

    if locked.is_cancelled() or locked.is_fulfilled() or locked.status == Order.STATUS_CLOSED:
        raise TransferConfirmError(
            "Нельзя подтвердить прибытие для закрытого или отменённого заказа.",
            code="order_terminal",
        )

    if locked.transfer_state == Order.TRANSFER_ARRIVED:
        return locked

    if locked.transfer_state == Order.TRANSFER_NONE:
        raise TransferConfirmError(
            "Для этого заказа перемещение со склада не требуется.",
            code="transfer_not_required",
        )

    if locked.transfer_state != Order.TRANSFER_AWAITING_ARRIVAL:
        raise TransferConfirmError(
            f"Недопустимое состояние перемещения: {locked.transfer_state}.",
            code="invalid_transfer_state",
        )

    from django.utils import timezone

    locked.transfer_state = Order.TRANSFER_ARRIVED
    locked.transfer_arrived_at = timezone.now()
    locked.save(update_fields=["transfer_state", "transfer_arrived_at", "updated_at"])
    logger.info("Order %s transfer arrival confirmed", locked.order_number)
    return locked
