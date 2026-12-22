"""
Celery-задачи заказов: уведомления и синхронизация с 1С.

Обмен с 1С идёт через журнал операций (OneCOperation в БД): задачи — только
транспорт. Потерянная задача, рестарт воркера или Redis не теряют операцию —
её подберёт диспетчер (Celery Beat) по next_attempt_at / истёкшей аренде.
"""

import logging

from django.conf import settings
from django.utils import timezone

from config.optional_task import shared_task

logger = logging.getLogger(__name__)


def _task_result(outcome: dict) -> dict:
    return {k: v for k, v in outcome.items() if isinstance(v, (str, int, float, bool, type(None)))}


@shared_task(acks_late=True, autoretry_for=())
def process_onec_operation_task(operation_id):
    """Быстрый путь: одна попытка операции журнала сразу после commit."""
    from integrations.onec.operations import process_operation

    return _task_result(process_operation(operation_id))


@shared_task(acks_late=True, autoretry_for=())
def dispatch_onec_operations_task():
    """Celery Beat: восстановление аренд и обработка созревших операций журнала."""
    from integrations.onec.operations import _op_model, dispatch_due_operations
    from integrations.onec.orders import order_sync_enabled

    if not (order_sync_enabled() or getattr(settings, "ONE_C_SYNC_PARTNER_ON_REGISTER", False)):
        return {"skipped": True, "reason": "sync_disabled"}
    if not _op_model().objects.exists():
        return {"skipped": True, "reason": "no_operations"}
    stats = dispatch_due_operations()
    logger.info("onec_dispatch stage=run result=%s", stats)
    return stats


@shared_task(acks_late=True, autoretry_for=())
def sync_order_to_onec_task(order_id, paid=False, _attempt=0):
    """Совместимость: постановка/выполнение операции создания заказа."""
    from integrations.onec.orders import OneCOrderSyncError, sync_order_to_onec

    try:
        return _task_result(sync_order_to_onec(order_id, paid=bool(paid)))
    except OneCOrderSyncError as exc:
        # Повтор уже запланирован в журнале операций (next_attempt_at).
        return {"ok": False, "order_id": str(order_id), "code": exc.code, "retryable": exc.retryable}


@shared_task(acks_late=True, autoretry_for=())
def cancel_order_in_onec_task(order_id, _attempt=0):
    from integrations.onec.orders import OneCOrderSyncError, cancel_order_in_onec

    try:
        return _task_result(cancel_order_in_onec(order_id))
    except OneCOrderSyncError as exc:
        return {"ok": False, "order_id": str(order_id), "code": exc.code, "retryable": exc.retryable}


@shared_task(autoretry_for=())
def reconcile_onec_orders_task():
    """Сверка: недостающие операции журнала для заказов с ONE_C_RECONCILE_SINCE."""
    from django.core.cache import cache

    from integrations.onec.orders import reconcile_onec_orders

    lock_key = "onec:orders-reconcile"
    if not cache.add(lock_key, "1", timeout=600):
        return {"skipped": True, "reason": "locked"}
    try:
        stats = reconcile_onec_orders()
    finally:
        cache.delete(lock_key)
    logger.info("1C orders reconcile: %s", stats)
    return stats


def enqueue_order_sync(order_id, *, paid: bool = False) -> None:
    """Операция создания в журнале (outbox) + быстрый путь после commit."""
    try:
        from apps.orders.models import Order
        from integrations.onec.orders import schedule_order_sync

        order = Order.objects.filter(pk=order_id).first()
        if order is not None:
            schedule_order_sync(order, paid=bool(paid))
    except Exception:
        logger.exception("Failed to enqueue 1C sync for order=%s", order_id)


def enqueue_order_cancel(order_id) -> None:
    """После локальной отмены: если документ мог остаться в 1С — операция отмены."""
    try:
        cancel_order_in_onec_task.delay(str(order_id))
    except Exception:
        logger.exception("Failed to enqueue 1C cancel for order=%s", order_id)


@shared_task
def send_order_notifications(order_id):
    """
    Отправка уведомлений по заказу: email с подтверждением и ссылкой на оценку.

    Идемпотентность: при повторной доставке задачи (retry Celery) письмо не отправляется
    повторно, если уже стоит confirmation_email_sent_at.
    """
    from integrations.email_service import send_order_confirmation

    from .models import Order

    try:
        order = Order.objects.get(pk=order_id)
    except Order.DoesNotExist:
        logger.warning("send_order_notifications: order %s not found", order_id)
        return {"order_id": str(order_id), "sent": False, "reason": "not_found"}

    if order.confirmation_email_sent_at:
        logger.info(
            "send_order_notifications: skip duplicate for order %s (already sent at %s)",
            order.order_number,
            order.confirmation_email_sent_at,
        )
        return {
            "order_id": str(order_id),
            "sent": False,
            "skipped": True,
            "reason": "already_sent",
        }

    sent = send_order_confirmation(order)
    if sent:
        updated = Order.objects.filter(
            pk=order_id,
            confirmation_email_sent_at__isnull=True,
        ).update(confirmation_email_sent_at=timezone.now())
        if not updated:
            logger.warning(
                "send_order_notifications: race marking sent for order %s",
                order.order_number,
            )
    return {"order_id": str(order_id), "sent": bool(sent)}


@shared_task
def send_order_ready_notification(order_id):
    """
    Уведомление покупателю: заказ готов к выдаче.
    Идемпотентно по ready_notified_at. Не вызывать до confirm_arrival + status=ready.
    """
    from integrations.email_service import send_order_status_change

    from .models import Order

    try:
        order = Order.objects.get(pk=order_id)
    except Order.DoesNotExist:
        logger.warning("send_order_ready_notification: order %s not found", order_id)
        return {"order_id": str(order_id), "sent": False, "reason": "not_found"}

    if order.status != Order.STATUS_READY:
        return {"order_id": str(order_id), "sent": False, "reason": "not_ready"}
    if order.transfer_state == Order.TRANSFER_AWAITING_ARRIVAL:
        return {"order_id": str(order_id), "sent": False, "reason": "awaiting_arrival"}
    if order.ready_notified_at:
        return {
            "order_id": str(order_id),
            "sent": False,
            "skipped": True,
            "reason": "already_sent",
        }

    sent = send_order_status_change(order, old_status=Order.STATUS_PROCESSING)
    if sent:
        Order.objects.filter(pk=order_id, ready_notified_at__isnull=True).update(
            ready_notified_at=timezone.now()
        )
    return {"order_id": str(order_id), "sent": bool(sent)}
