"""
Второй фискальный чек ЮKassa: полный расчёт с зачётом предоплаты.

Триггер — closed+completed. HTTP к ЮKassa выполняется вне транзакции заказа.
Повтор использует сохранённый Idempotence-Key и снимок чека.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.orders.models import Order
from apps.payments.models import Payment, SettlementReceipt
from apps.payments.services import PaymentError
from apps.payments.yookassa_receipt import build_settlement_receipt, receipt_fingerprint
from integrations.yookassa.client import YooKassaClient, YooKassaError

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 8
_SENDING_STALE = timedelta(minutes=10)


def _backoff(attempts: int) -> timedelta:
    minutes = min(60, 2 ** max(0, attempts - 1))
    return timedelta(minutes=minutes)


def _paid_yookassa_payment(order: Order) -> Payment | None:
    return (
        Payment.objects.filter(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
        )
        .order_by("-paid_at", "-created_at")
        .first()
    )


def ensure_settlement_receipt_operation(
    order: Order,
    *,
    onec_event_id: str = "",
) -> SettlementReceipt | None:
    """
    Создать операцию второго чека в текущей транзакции.
    Не вызывает ЮKassa. Повтор для того же заказа возвращает существующую строку.
    """
    if order.payment_type != Order.PAYMENT_ONLINE:
        return None
    if not (order.status == Order.STATUS_CLOSED and order.closure_result == Order.CLOSURE_COMPLETED):
        return None
    if order.payment_status == Order.PAYMENT_STATUS_REFUNDED:
        return None

    existing = SettlementReceipt.objects.filter(order=order).first()
    if existing:
        if onec_event_id and not existing.onec_event_id:
            SettlementReceipt.objects.filter(pk=existing.pk, onec_event_id="").update(onec_event_id=onec_event_id[:128])
        return existing

    payment = _paid_yookassa_payment(order)
    if payment is None or not payment.yookassa_payment_id:
        logger.warning(
            "settlement_skipped_unpaid order=%s payment_status=%s",
            order.order_number,
            order.payment_status,
        )
        return None
    if payment.status == Payment.STATUS_REFUNDED:
        return None

    snapshot: dict[str, Any] = {}
    error_code = ""
    error_message = ""
    status = SettlementReceipt.STATUS_PENDING
    try:
        snapshot = build_settlement_receipt(
            first_receipt=payment.receipt_snapshot if isinstance(payment.receipt_snapshot, dict) else {},
            payment_id=payment.yookassa_payment_id,
            payment_amount=payment.amount,
        )
    except PaymentError as exc:
        error_code = exc.code
        error_message = exc.message[:512]
        # Настройки могут появиться позже: операция остаётся видимой и будет пересобрана до первой отправки.
        status = SettlementReceipt.STATUS_FAILED if exc.code not in {
            "receipt_tax_settings_missing",
            "receipt_snapshot_missing",
        } else SettlementReceipt.STATUS_PENDING
        if exc.code == "receipt_snapshot_missing":
            status = SettlementReceipt.STATUS_FAILED

    try:
        receipt = SettlementReceipt.objects.create(
            order=order,
            payment=payment,
            yookassa_payment_id=payment.yookassa_payment_id,
            onec_event_id=(onec_event_id or "")[:128],
            receipt_snapshot=snapshot,
            amount=Decimal(payment.amount).quantize(Decimal("0.01")),
            currency="RUB",
            idempotence_key=str(uuid.uuid4()),
            status=status,
            error_code=error_code,
            last_error=error_message,
            next_attempt_at=timezone.now(),
        )
    except IntegrityError:
        return SettlementReceipt.objects.filter(order=order).first()

    logger.info(
        "settlement_created order=%s receipt=%s status=%s code=%s",
        order.order_number,
        receipt.pk,
        receipt.status,
        error_code or "-",
    )
    if receipt.status == SettlementReceipt.STATUS_PENDING and receipt.receipt_snapshot:
        receipt_id = str(receipt.pk)

        def _enqueue():
            from apps.payments.tasks import send_settlement_receipt_task

            try:
                send_settlement_receipt_task.delay(receipt_id)
            except Exception:
                logger.exception("settlement enqueue failed receipt=%s", receipt_id)

        transaction.on_commit(_enqueue)
    return receipt


def _is_settlement_receipt(remote: dict[str, Any], payment_id: str) -> bool:
    if str(remote.get("type") or "") != "payment":
        return False
    if str(remote.get("payment_id") or "") != payment_id:
        return False
    items = remote.get("items")
    if not isinstance(items, list) or not items:
        return False
    if any(str(item.get("payment_mode") or "") != "full_payment" for item in items if isinstance(item, dict)):
        return False
    settlements = remote.get("settlements")
    if not isinstance(settlements, list):
        return False
    return any(isinstance(row, dict) and row.get("type") == "prepayment" for row in settlements)


def _apply_remote(locked: SettlementReceipt, remote: dict[str, Any]) -> SettlementReceipt:
    remote_id = str(remote.get("id") or "").strip()
    remote_status = str(remote.get("status") or "").strip().lower()
    if remote_id:
        locked.yookassa_receipt_id = remote_id[:64]
    if remote_status:
        locked.external_status = remote_status[:16]
    locked.ambiguous = False
    locked.last_error = ""
    locked.error_code = ""
    if remote_status == "succeeded":
        locked.status = SettlementReceipt.STATUS_SUCCEEDED
        locked.registered_at = locked.registered_at or timezone.now()
        locked.next_attempt_at = None
    elif remote_status == "canceled":
        locked.status = SettlementReceipt.STATUS_CANCELED
        locked.next_attempt_at = None
        locked.last_error = "ЮKassa не зарегистрировала чек"
        locked.error_code = "receipt_canceled"
    else:
        locked.status = SettlementReceipt.STATUS_PENDING
        locked.next_attempt_at = timezone.now() + timedelta(minutes=3)
    locked.save()
    return locked


def _find_existing_remote(api: YooKassaClient, locked: SettlementReceipt) -> dict[str, Any] | None:
    if locked.yookassa_receipt_id:
        remote = api.get_receipt(locked.yookassa_receipt_id)
        if _is_settlement_receipt(remote, locked.yookassa_payment_id) or str(remote.get("id") or "") == locked.yookassa_receipt_id:
            return remote
    listed = api.list_receipts(payment_id=locked.yookassa_payment_id)
    items = listed.get("items") if isinstance(listed, dict) else None
    if not isinstance(items, list):
        return None
    matches = [row for row in items if isinstance(row, dict) and _is_settlement_receipt(row, locked.yookassa_payment_id)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        locked.status = SettlementReceipt.STATUS_AMBIGUOUS
        locked.ambiguous = True
        locked.error_code = "receipt_duplicate_remote"
        locked.last_error = "У платежа найдено несколько чеков зачёта предоплаты"
        locked.next_attempt_at = None
        locked.save()
        return None
    return None


def _mark_retry(locked: SettlementReceipt, *, code: str, message: str, ambiguous: bool) -> SettlementReceipt:
    locked.attempts = locked.attempts + 1
    locked.error_code = code[:64]
    locked.last_error = message[:512]
    if ambiguous and locked.attempts >= _max_attempts():
        locked.status = SettlementReceipt.STATUS_AMBIGUOUS
        locked.ambiguous = True
        locked.next_attempt_at = None
    else:
        locked.status = SettlementReceipt.STATUS_PENDING
        locked.ambiguous = ambiguous
        locked.next_attempt_at = timezone.now() + _backoff(locked.attempts)
    locked.save()
    return locked


def _max_attempts() -> int:
    return int(getattr(settings, "YOOKASSA_SETTLEMENT_MAX_ATTEMPTS", _MAX_ATTEMPTS) or _MAX_ATTEMPTS)


def send_settlement_receipt(receipt_id: str, *, client: YooKassaClient | None = None) -> SettlementReceipt | None:
    """Отправить или сверить один второй чек. Параллельный вызов не создаёт второй ключ."""
    with transaction.atomic():
        locked = SettlementReceipt.objects.select_for_update().filter(pk=receipt_id).first()
        if locked is None:
            return None
        if locked.status in (SettlementReceipt.STATUS_SUCCEEDED, SettlementReceipt.STATUS_CANCELED):
            return locked
        if locked.status == SettlementReceipt.STATUS_FAILED and locked.error_code != "receipt_tax_settings_missing":
            return locked
        if locked.status == SettlementReceipt.STATUS_SENDING and locked.updated_at > timezone.now() - _SENDING_STALE:
            return locked
        if locked.next_attempt_at and locked.next_attempt_at > timezone.now() and locked.status == SettlementReceipt.STATUS_PENDING:
            return locked
        payment = Payment.objects.select_for_update().get(pk=locked.payment_id)
        if payment.status != Payment.STATUS_PAID or payment.yookassa_payment_id != locked.yookassa_payment_id:
            locked.status = SettlementReceipt.STATUS_FAILED
            locked.error_code = "payment_not_paid"
            locked.last_error = "Исходный платёж не подтверждён"
            locked.save(update_fields=["status", "error_code", "last_error", "updated_at"])
            return locked
        if not locked.receipt_snapshot:
            try:
                snapshot = build_settlement_receipt(
                    first_receipt=payment.receipt_snapshot if isinstance(payment.receipt_snapshot, dict) else {},
                    payment_id=payment.yookassa_payment_id or "",
                    payment_amount=payment.amount,
                )
            except PaymentError as exc:
                locked.error_code = exc.code
                locked.last_error = exc.message[:512]
                locked.status = (
                    SettlementReceipt.STATUS_PENDING
                    if exc.code == "receipt_tax_settings_missing"
                    else SettlementReceipt.STATUS_FAILED
                )
                locked.next_attempt_at = timezone.now() + timedelta(minutes=15)
                locked.save()
                return locked
            locked.receipt_snapshot = snapshot
        # Флаг ambiguous на pending означает «ответ мог потеряться»: сначала сверка, затем тот же ключ.
        # Статус ambiguous означает, что результат установить не удалось: повторный POST запрещён.
        already_ambiguous = locked.status == SettlementReceipt.STATUS_AMBIGUOUS
        has_remote_id = bool(locked.yookassa_receipt_id)
        payment_external_id = locked.yookassa_payment_id
        prior_attempts = locked.attempts
        locked.status = SettlementReceipt.STATUS_SENDING
        locked.sent_at = locked.sent_at or timezone.now()
        locked.save(update_fields=["status", "sent_at", "receipt_snapshot", "updated_at"])
        payload = dict(locked.receipt_snapshot)
        idempotence_key = locked.idempotence_key

    api = client or YooKassaClient()
    try:
        if already_ambiguous or has_remote_id:
            with transaction.atomic():
                current = SettlementReceipt.objects.select_for_update().get(pk=receipt_id)
                found = _find_existing_remote(api, current)
                if found:
                    return _apply_remote(current, found)
                if already_ambiguous or current.ambiguous:
                    current.status = SettlementReceipt.STATUS_AMBIGUOUS
                    current.ambiguous = True
                    current.next_attempt_at = None
                    current.save(update_fields=["status", "ambiguous", "next_attempt_at", "updated_at"])
                    return current
                if has_remote_id and not found:
                    current.status = SettlementReceipt.STATUS_PENDING
                    current.next_attempt_at = timezone.now() + timedelta(minutes=3)
                    current.save(update_fields=["status", "next_attempt_at", "updated_at"])
                    return current
        # Перед повторной отправкой сверяем список: ответ мог потеряться после принятия.
        if prior_attempts > 0 or already_ambiguous or locked.ambiguous:
            found = _find_existing_remote(api, SettlementReceipt.objects.get(pk=receipt_id))
            if found:
                with transaction.atomic():
                    current = SettlementReceipt.objects.select_for_update().get(pk=receipt_id)
                    return _apply_remote(current, found)
        remote = api.create_receipt(body=payload, idempotence_key=idempotence_key)
    except YooKassaError as exc:
        return _handle_send_error(receipt_id, api, exc)

    remote_payment = str(remote.get("payment_id") or "").strip()
    if remote_payment and remote_payment != payment_external_id:
        with transaction.atomic():
            current = SettlementReceipt.objects.select_for_update().get(pk=receipt_id)
            current.status = SettlementReceipt.STATUS_AMBIGUOUS
            current.ambiguous = True
            current.error_code = "receipt_payment_mismatch"
            current.last_error = "Ответ ЮKassa относится к другому платежу"
            current.save()
            return current
    with transaction.atomic():
        current = SettlementReceipt.objects.select_for_update().get(pk=receipt_id)
        current.attempts = current.attempts + 1
        return _apply_remote(current, remote)


def _handle_send_error(receipt_id: str, api: YooKassaClient, exc: YooKassaError) -> SettlementReceipt:
    temporary = exc.code == "yookassa_unreachable" or (exc.http_status or 0) >= 500 or exc.http_status == 429
    with transaction.atomic():
        current = SettlementReceipt.objects.select_for_update().get(pk=receipt_id)
        if temporary:
            try:
                found = _find_existing_remote(api, current)
            except YooKassaError:
                found = None
            if found:
                return _apply_remote(current, found)
            return _mark_retry(
                current,
                code=exc.code or "yookassa_unreachable",
                message=exc.message,
                ambiguous=True,
            )
        current.attempts = current.attempts + 1
        current.status = SettlementReceipt.STATUS_FAILED
        current.error_code = (exc.code or "yookassa_http_error")[:64]
        current.last_error = (exc.message or "Ошибка API ЮKassa")[:512]
        current.next_attempt_at = None
        current.save()
        return current


def reconcile_settlement_receipts(*, limit: int = 50, client: YooKassaClient | None = None) -> dict[str, int]:
    """Подобрать незавершённые операции, включая зависшие sending и ambiguous."""
    now = timezone.now()
    stale_before = now - _SENDING_STALE
    qs = (
        SettlementReceipt.objects.filter(
            status__in=(
                SettlementReceipt.STATUS_PENDING,
                SettlementReceipt.STATUS_SENDING,
                SettlementReceipt.STATUS_AMBIGUOUS,
                SettlementReceipt.STATUS_FAILED,
            )
        )
        .exclude(status=SettlementReceipt.STATUS_FAILED, receipt_snapshot={})
        .order_by("created_at")
    )
    processed = 0
    for receipt in qs[:limit]:
        if receipt.status == SettlementReceipt.STATUS_SENDING and receipt.updated_at > stale_before:
            continue
        if receipt.status == SettlementReceipt.STATUS_PENDING and receipt.next_attempt_at and receipt.next_attempt_at > now:
            continue
        if receipt.status == SettlementReceipt.STATUS_FAILED and receipt.error_code not in {
            "receipt_tax_settings_missing",
        }:
            continue
        if receipt.status == SettlementReceipt.STATUS_FAILED:
            SettlementReceipt.objects.filter(pk=receipt.pk, status=SettlementReceipt.STATUS_FAILED).update(
                status=SettlementReceipt.STATUS_PENDING,
                next_attempt_at=now,
            )
        send_settlement_receipt(str(receipt.pk), client=client)
        processed += 1
    return {"processed": processed}


def remember_first_receipt_id(payment: Payment, *, client: YooKassaClient | None = None) -> None:
    """Сохранить ID первого чека, если API уже вернул список чеков платежа."""
    if payment.yookassa_receipt_id or not payment.yookassa_payment_id:
        return
    api = client or YooKassaClient()
    try:
        listed = api.list_receipts(payment_id=payment.yookassa_payment_id)
    except YooKassaError:
        return
    items = listed.get("items") if isinstance(listed, dict) else None
    if not isinstance(items, list):
        return
    prepaid = []
    for row in items:
        if not isinstance(row, dict) or str(row.get("type") or "") != "payment":
            continue
        goods = row.get("items")
        if isinstance(goods, list) and goods and all(
            isinstance(item, dict) and item.get("payment_mode") == "full_prepayment" for item in goods
        ):
            prepaid.append(row)
    if len(prepaid) != 1:
        return
    receipt_id = str(prepaid[0].get("id") or "").strip()
    if not receipt_id:
        return
    Payment.objects.filter(pk=payment.pk, yookassa_receipt_id="").update(yookassa_receipt_id=receipt_id[:64])
    payment.yookassa_receipt_id = receipt_id[:64]


def snapshot_fingerprint(receipt: SettlementReceipt) -> str:
    return receipt_fingerprint(receipt.receipt_snapshot if isinstance(receipt.receipt_snapshot, dict) else {})
