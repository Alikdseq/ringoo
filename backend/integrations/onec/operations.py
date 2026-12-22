"""
Журнал операций сайт → 1С (OneCOperation): отправка, повторы и восстановление
для регистрации покупателя, создания и отмены заказа.

На чём построено автоматическое восстановление (контракт 1С v2):
- registrate — «найти или создать» по ФИО и телефону одновременно: повтор того же
  запроса возвращает найденного контрагента (200, created=false);
- SiteOrders/orders: «при тайм-ауте повторите сохранённый JSON без изменений»;
  200 и created=false — 1С вернула уже созданный документ;
- cancel: alreadyCancelled=true при повторе — тоже успех;
- 409 — «прекратите автоматические повторы» (нужна сверка в 1С).
Метода чтения состояния в контракте нет, поэтому неоднозначный результат
(тайм-аут, обрыв, 5xx, испорченный ответ) проверяется только повтором
идентичного сохранённого запроса.

Состояние обмена хранится в БД; Celery/Redis — только транспорт.
HTTP выполняется вне транзакций, под арендой (lease) строки операции.
"""

from __future__ import annotations

import logging
import random
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from .client import OneCClient, OneCClientError

logger = logging.getLogger("integrations.onec.operations")

_SERVER_STATUS = frozenset({500, 502, 503, 504})
_CONFIG_STATUS = frozenset({401, 403, 405, 415})


def _int_setting(name: str, default: int) -> int:
    try:
        return int(getattr(settings, name, default) or default)
    except (TypeError, ValueError):
        return default


def lease_seconds() -> int:
    timeout = _int_setting("ONE_C_API_TIMEOUT", 60)
    return max(_int_setting("ONE_C_SYNC_CLAIM_STALE_SECONDS", 900), timeout * 3 + 60)


# --- Классификация ошибок -------------------------------------------------------------


@dataclass(frozen=True)
class Failure:
    code: str
    category: str
    http_status: int | None
    transient: bool
    ambiguous: bool
    retry_safe: bool
    recovery: str  # replay | backoff | config_wait | stop


def classify_failure(exc: OneCClientError) -> Failure:
    """
    Тип ошибки, временная/постоянная, неоднозначная, безопасен ли повтор
    и механизм восстановления (по таблице ошибок инструкции 1С).
    """
    status = exc.status_code
    if status is None:
        return Failure("timeout_or_network", "network", None, True, True, True, "replay")
    if 200 <= status < 300:
        # Ответ 2xx не прошёл проверку (не JSON, пусто, битый JSON, "error"):
        # 1С могла выполнить запрос — проверяем повтором идентичного JSON.
        return Failure("bad_response", "bad_response", status, True, True, True, "replay")
    if status in _SERVER_STATUS or status > 500:
        return Failure(f"http_{status}", "server", status, True, True, True, "replay")
    if status == 429:
        return Failure("http_429", "server", status, True, False, True, "backoff")
    if status == 409:
        return Failure("http_409", "conflict", status, False, False, False, "stop")
    if status in _CONFIG_STATUS:
        return Failure(f"http_{status}", "config", status, True, False, True, "config_wait")
    if status == 404:
        if getattr(exc, "onec_error", ""):
            # JSON-ответ 1С: объект не найден (для отмены — orderId/paid не совпали).
            return Failure("http_404", "not_found", status, False, False, False, "stop")
        # HTML/пустое тело — адрес публикации: ждём исправления конфигурации.
        return Failure("http_404", "config", status, True, False, True, "config_wait")
    return Failure(f"http_{status}", "rejected", status, False, False, False, "stop")


def _delay_seconds(attempt: int, failure: Failure | None) -> float:
    base = _int_setting("ONE_C_RETRY_BASE_SECONDS", 30)
    cap = _int_setting("ONE_C_RETRY_MAX_SECONDS", 1800)
    if failure is not None and failure.recovery == "config_wait":
        cap = _int_setting("ONE_C_RETRY_CONFIG_MAX_SECONDS", 3600)
        base = max(base, 300)
    raw = min(base * (2 ** max(0, attempt - 1)), cap)
    # «Equal jitter»: половина фиксирована, половина случайна — без синхронных волн.
    delay = raw / 2 + random.uniform(0, raw / 2)
    if failure is not None and failure.ambiguous:
        delay = max(delay, _int_setting("ONE_C_UNCERTAIN_RECHECK_SECONDS", 120))
    return delay


def _max_age() -> timedelta:
    return timedelta(hours=_int_setting("ONE_C_OPERATION_MAX_AGE_HOURS", 72))


# --- Модель и блокировки ---------------------------------------------------------------


def _op_model():
    from apps.orders.models import OneCOperation

    return OneCOperation


def _locked_ops(*, skip_locked: bool = False):
    Op = _op_model()
    if skip_locked and connection.features.has_select_for_update_skip_locked:
        return Op.objects.select_for_update(skip_locked=True)
    return Op.objects.select_for_update()


def _lock_order(order_id, *related: str):
    """
    Порядок блокировок во всём модуле: сначала Order, затем строки OneCOperation
    (иначе на PostgreSQL возможна взаимная блокировка с путями отмены/оформления).
    """
    from apps.orders.models import Order

    if not related:
        return Order.objects.select_for_update().get(pk=order_id)
    # FOR UPDATE OF self: nullable select_related (store, user) иначе запрещён в PostgreSQL.
    return Order.objects.select_for_update(of=("self",)).select_related(*related).get(pk=order_id)


def _log(op, stage: str, *, result: str = "", failure: Failure | None = None, **extra: Any) -> None:
    """Структурный лог без ПДн и секретов: только идентификаторы и коды."""
    level = logging.INFO
    if failure is not None and not failure.transient:
        level = logging.ERROR
    elif failure is not None or result in ("needs_attention", "rejected", "failed"):
        level = logging.WARNING
    if result == "needs_attention":
        level = logging.ERROR
    logger.log(
        level,
        "onec_op op=%s kind=%s order=%s user=%s stage=%s attempt=%s http=%s category=%s result=%s%s",
        op.pk,
        op.kind,
        op.order_id or "",
        op.user_id or "",
        stage,
        op.attempts,
        failure.http_status if failure else extra.pop("http", ""),
        failure.category if failure else "",
        result,
        "".join(f" {k}={v}" for k, v in extra.items()),
    )


def _finish(op, *, status: str, code: str = "", message: str = "", **fields: Any) -> None:
    """Сохраняет итог попытки и снимает аренду (вызывать внутри transaction.atomic)."""
    Op = _op_model()
    now = timezone.now()
    op.status = status
    op.lease_token = ""
    op.lease_until = None
    op.last_error_code = code[:64]
    op.last_error = message[:512]
    if status in (Op.STATUS_SUCCEEDED, Op.STATUS_REJECTED, Op.STATUS_FAILED, Op.STATUS_ATTENTION, Op.STATUS_SKIPPED):
        op.completed_at = now
        op.next_attempt_at = None
    for key, value in fields.items():
        setattr(op, key, value)
    op.save()


def _failure_outcome(op, failure: Failure) -> tuple[str, Any, str]:
    """(статус, next_attempt_at, код) после неуспешной попытки."""
    Op = _op_model()
    if failure.recovery == "stop":
        status = Op.STATUS_REJECTED if failure.category == "rejected" else Op.STATUS_ATTENTION
        return status, None, failure.code
    now = timezone.now()
    if op.created_at and now - op.created_at > _max_age():
        return Op.STATUS_ATTENTION, None, f"{failure.code}_exhausted"
    if failure.category == "bad_response":
        limit = _int_setting("ONE_C_BAD_RESPONSE_LIMIT", 5)
        bad = int((op.params or {}).get("bad_responses", 0)) + 1
        op.params = {**(op.params or {}), "bad_responses": bad}
        if bad >= limit:
            return Op.STATUS_ATTENTION, None, "bad_response_repeated"
    status = Op.STATUS_UNCERTAIN if failure.ambiguous else Op.STATUS_RETRY
    return status, now + timedelta(seconds=_delay_seconds(op.attempts, failure)), failure.code


def _acquire(op_id, *, force: bool = False):
    """Аренда операции. Возвращает (op, token) или (None, причина)."""
    Op = _op_model()
    now = timezone.now()
    with transaction.atomic():
        op = _locked_ops(skip_locked=True).filter(pk=op_id).first()
        if op is None:
            exists = Op.objects.filter(pk=op_id).exists()
            return None, ("busy" if exists else "missing")
        recovering = False
        if op.status == Op.STATUS_IN_PROGRESS:
            if op.lease_until and op.lease_until > now:
                return None, "busy"
            recovering = True
        elif op.status in Op.ACTIVE_STATUSES:
            if not force and op.next_attempt_at and op.next_attempt_at > now:
                return None, "not_due"
        else:
            return None, "closed"
        token = secrets.token_hex(16)
        verifying = op.status == Op.STATUS_UNCERTAIN
        op.status = Op.STATUS_IN_PROGRESS
        op.lease_token = token
        op.lease_until = now + timedelta(seconds=lease_seconds())
        if recovering:
            # Воркер умер/завис под арендой: запрос мог уйти в 1С.
            op.recoveries += 1
            if op.attempts:
                op.ambiguous = True
        if verifying or recovering:
            op.last_checked_at = now
        op.save()
    _log(op, "recovering" if recovering else "acquired", result="in_progress")
    return op, token


def _lock_owned(op_id, token: str):
    """Внутри atomic: строка операции под блокировкой, если аренда ещё наша."""
    op = _locked_ops().filter(pk=op_id).first()
    if op is None or op.lease_token != token:
        return None
    return op


def _release_not_sent(op_id, token: str, *, status: str, next_at=None, code: str = "", message: str = "") -> None:
    """Попытка без HTTP (ждём зависимость/конфигурацию): вернуть в очередь."""
    with transaction.atomic():
        op = _lock_owned(op_id, token)
        if op is None:
            return
        op.status = status
        op.lease_token = ""
        op.lease_until = None
        op.next_attempt_at = next_at
        op.last_error_code = code[:64]
        op.last_error = message[:512]
        op.save()


def _begin_attempt(op_id, token: str, payload: dict[str, Any]):
    """Фиксирует снимок запроса и номер попытки ДО HTTP (внутри atomic вызывающего)."""
    op = _lock_owned(op_id, token)
    if op is None:
        return None
    if not op.request_payload:
        op.request_payload = payload
    op.attempts += 1
    op.last_attempt_at = timezone.now()
    op.save(update_fields=["request_payload", "attempts", "last_attempt_at", "updated_at"])
    return op


# --- Регистрация покупателя -------------------------------------------------------------


def _registration_payload_for_user(user) -> tuple[dict[str, Any] | None, str]:
    from .registration import _split_name, normalize_phone_for_onec

    last_name, first_name, middle_name = _split_name(user)
    phone = normalize_phone_for_onec(user.phone)
    if not phone:
        return None, "Телефон не соответствует формату 1С"
    if not last_name or not first_name:
        return None, "Нет фамилии или имени для 1С"
    payload: dict[str, Any] = {"lastName": last_name, "firstName": first_name}
    if middle_name:
        payload["middleName"] = middle_name
    payload["phone"] = phone
    return payload, ""


def _registration_payload_for_guest(order) -> tuple[dict[str, Any] | None, str]:
    from .registration import normalize_phone_for_onec, split_full_name_strict

    last_name, first_name, middle_name = split_full_name_strict(order.full_name)
    phone = normalize_phone_for_onec(order.phone)
    if not last_name or not first_name:
        return None, "Для регистрации гостя в 1С нужны фамилия и имя (ФИО из одного слова не отправляется)"
    if not phone:
        return None, "Телефон гостя не соответствует формату 1С"
    payload: dict[str, Any] = {"lastName": last_name, "firstName": first_name}
    if middle_name:
        payload["middleName"] = middle_name
    payload["phone"] = phone
    return payload, ""


def registration_key_for_user(user_pk) -> str:
    return f"register_partner:user:{user_pk}"


def registration_key_for_guest(order_pk) -> str:
    return f"register_partner:order:{order_pk}"


def _get_or_create_op(*, kind: str, business_key: str, **fields: Any):
    Op = _op_model()
    existing = Op.objects.filter(business_key=business_key).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            return Op.objects.create(
                kind=kind, business_key=business_key, next_attempt_at=timezone.now(), **fields
            ), True
    except IntegrityError:
        return Op.objects.get(business_key=business_key), False


def ensure_user_registration_operation(user):
    Op = _op_model()
    op, created = _get_or_create_op(
        kind=Op.KIND_REGISTER_PARTNER,
        business_key=registration_key_for_user(user.pk),
        user=user,
        params={"subject": "user"},
    )
    if not created:
        _reopen_if_safe(op)
    return op


def ensure_guest_registration_operation(order):
    Op = _op_model()
    op, created = _get_or_create_op(
        kind=Op.KIND_REGISTER_PARTNER,
        business_key=registration_key_for_guest(order.pk),
        order=order,
        params={"subject": "guest"},
    )
    if not created:
        _reopen_if_safe(op)
    return op


def _reopen_if_safe(op) -> None:
    """
    Регистрация, отклонённая без неоднозначных попыток (в 1С точно ничего не создано),
    повторяется по новому бизнес-событию с актуальными данными профиля.
    """
    Op = _op_model()
    if op.status not in (Op.STATUS_REJECTED, Op.STATUS_FAILED) or op.ambiguous:
        return
    with transaction.atomic():
        locked = _locked_ops().get(pk=op.pk)
        if locked.status not in (Op.STATUS_REJECTED, Op.STATUS_FAILED) or locked.ambiguous:
            return
        locked.status = Op.STATUS_PENDING
        locked.request_payload = {}
        locked.next_attempt_at = timezone.now()
        locked.completed_at = None
        locked.save()
        op.refresh_from_db()


def _project_user(user_pk, *, status: str, error: str = "") -> None:
    """Статус партнёра в профиле (сохранённый partnerId не трогаем)."""
    from apps.users.models import CustomUser

    CustomUser.objects.filter(pk=user_pk).filter(Q(onec_partner_id__isnull=True) | Q(onec_partner_id="")).update(
        onec_partner_status=status, onec_partner_last_error=error[:500], updated_at=timezone.now()
    )


def _user_status_for(op_status: str) -> str:
    from apps.users.models import CustomUser

    Op = _op_model()
    return {
        Op.STATUS_ATTENTION: CustomUser.ONEC_PARTNER_PENDING_REVIEW,
        Op.STATUS_REJECTED: CustomUser.ONEC_PARTNER_ERROR,
        Op.STATUS_FAILED: CustomUser.ONEC_PARTNER_ERROR,
    }.get(op_status, CustomUser.ONEC_PARTNER_NONE)


def _process_register(op, token: str, client: OneCClient | None) -> dict[str, Any]:
    from apps.orders.models import Order
    from apps.users.models import CustomUser

    Op = _op_model()
    subject = (op.params or {}).get("subject", "user")
    with transaction.atomic():
        order = _lock_order(op.order_id) if subject != "user" and op.order_id else None
        locked = _lock_owned(op.pk, token)
        if locked is None:
            return {"ok": False, "reason": "lease_lost"}
        user = None
        if subject == "user" and locked.user_id:
            user = CustomUser.objects.select_related("profile").filter(pk=locked.user_id).first()
        if (subject == "user" and user is None) or (subject != "user" and order is None):
            # Пользователь удалён (SET_NULL): история операции сохраняется, регистрировать некого.
            _finish(locked, status=Op.STATUS_SKIPPED, code="subject_deleted")
            _log(locked, "prepare", result="skipped", code="subject_deleted")
            return {"ok": False, "status": Op.STATUS_SKIPPED, "code": "subject_deleted"}
        if subject == "user":
            saved = (user.onec_partner_id or "").strip()
            if saved:
                _finish(locked, status=Op.STATUS_SUCCEEDED, result={"partnerId": saved, "source": "saved"})
                return {"ok": True, "partnerId": saved, "skipped": True}
        else:
            saved = (order.onec_client_id or "").strip()
            if saved:
                _finish(locked, status=Op.STATUS_SUCCEEDED, result={"partnerId": saved, "source": "saved"})
                return {"ok": True, "partnerId": saved, "skipped": True}
        payload = dict(locked.request_payload or {})
        if not payload:
            payload, problem = (
                _registration_payload_for_user(user) if subject == "user" else _registration_payload_for_guest(order)
            )
            if payload is None:
                _finish(locked, status=Op.STATUS_FAILED, code="registration_data_invalid", message=problem)
                if subject == "user":
                    _project_user(locked.user_id, status=CustomUser.ONEC_PARTNER_ERROR, error=problem)
                _log(locked, "prepare", result="failed", code="registration_data_invalid")
                return {"ok": False, "status": Op.STATUS_FAILED, "code": "registration_data_invalid", "error": problem}
        locked = _begin_attempt(op.pk, token, payload)
        if locked is None:
            return {"ok": False, "reason": "lease_lost"}

    api = client or OneCClient()
    result = None
    failure: Failure | None = None
    error_text = ""
    try:
        result = api.register_partner(
            last_name=payload["lastName"],
            first_name=payload["firstName"],
            middle_name=payload.get("middleName", ""),
            phone=payload["phone"],
        )
    except OneCClientError as exc:
        failure = classify_failure(exc)
        error_text = f"{failure.code}: {exc}"

    with transaction.atomic():
        if subject != "user" and op.order_id:
            _lock_order(op.order_id)
        locked = _lock_owned(op.pk, token)
        if locked is None:
            return {"ok": False, "reason": "lease_lost"}
        if failure is not None:
            status, next_at, code = _failure_outcome(locked, failure)
            _finish(
                locked,
                status=status,
                code=code,
                message=error_text,
                next_attempt_at=next_at,
                last_http_status=failure.http_status,
                ambiguous=locked.ambiguous or failure.ambiguous,
            )
            if subject == "user":
                _project_user(locked.user_id, status=_user_status_for(status), error=error_text)
            _log(locked, "registrate", result=status, failure=failure)
            return {
                "ok": False,
                "status": status,
                "code": code,
                "transient": failure.transient,
                "http_status": failure.http_status,
                "error": error_text,
            }

        partner_id = result["partnerId"]
        if subject == "user":
            now = timezone.now()
            try:
                with transaction.atomic():
                    updated = (
                        CustomUser.objects.filter(pk=locked.user_id)
                        .filter(Q(onec_partner_id__isnull=True) | Q(onec_partner_id=""))
                        .update(
                            onec_partner_id=partner_id,
                            onec_partner_status=CustomUser.ONEC_PARTNER_SYNCED,
                            onec_partner_synced_at=now,
                            onec_partner_last_error="",
                            updated_at=now,
                        )
                    )
            except IntegrityError:
                message = "partnerId из 1С уже привязан к другому пользователю сайта"
                _finish(
                    locked,
                    status=Op.STATUS_ATTENTION,
                    code="partner_id_conflict",
                    message=message,
                    last_http_status=result.get("http_status"),
                )
                _project_user(locked.user_id, status=CustomUser.ONEC_PARTNER_PENDING_REVIEW, error=message)
                _log(locked, "registrate", result="needs_attention", code="partner_id_conflict")
                return {"ok": False, "status": Op.STATUS_ATTENTION, "code": "partner_id_conflict", "error": message}
            if not updated:
                saved = (
                    CustomUser.objects.filter(pk=locked.user_id).values_list("onec_partner_id", flat=True).first() or ""
                ).strip()
                if saved and saved != partner_id:
                    logger.warning("onec_op op=%s stage=registrate result=partner_already_saved", locked.pk)
                partner_id = saved or partner_id
        else:
            Order.objects.filter(pk=locked.order_id, onec_client_id="").update(
                onec_client_id=partner_id, updated_at=timezone.now()
            )
        _finish(
            locked,
            status=Op.STATUS_SUCCEEDED,
            result={"partnerId": partner_id, "created": bool(result.get("created"))},
            last_http_status=result.get("http_status"),
        )
        _log(locked, "registrate", result="succeeded", http=result.get("http_status"))
        return {"ok": True, "partnerId": partner_id, "created": bool(result.get("created"))}


# --- Создание заказа -------------------------------------------------------------------


def create_key(order_pk) -> str:
    return f"create_order:{order_pk}"


def cancel_key(order_pk) -> str:
    return f"cancel_order:{order_pk}"


def _project_order_status(op_status: str) -> str:
    from apps.orders.models import Order

    Op = _op_model()
    return {
        Op.STATUS_PENDING: Order.ONEC_SYNC_PENDING,
        Op.STATUS_IN_PROGRESS: Order.ONEC_SYNC_PENDING,
        Op.STATUS_RETRY: Order.ONEC_SYNC_PENDING,
        Op.STATUS_UNCERTAIN: Order.ONEC_SYNC_PENDING,
        Op.STATUS_ATTENTION: Order.ONEC_SYNC_PENDING_REVIEW,
        Op.STATUS_REJECTED: Order.ONEC_SYNC_ERROR,
        Op.STATUS_FAILED: Order.ONEC_SYNC_BLOCKED,
    }.get(op_status, "")


def ensure_create_operation(order, *, paid: bool):
    """
    Создаёт (или возвращает) операцию создания заказа. Вызывать в транзакции бизнес-
    изменения: строка фиксируется атомарно с оплатой/оформлением (outbox).
    """
    Op = _op_model()
    paid = bool(paid)
    with transaction.atomic():
        _lock_order(order.pk)
        op, created = _get_or_create_op(
            kind=Op.KIND_CREATE_ORDER,
            business_key=create_key(order.pk),
            order=order,
            params={"paid": paid},
        )
        if created:
            return op
        locked = _locked_ops().get(pk=op.pk)
        sent = bool(locked.attempts or locked.request_payload)
        if locked.status == Op.STATUS_SKIPPED and not sent:
            locked.status = Op.STATUS_PENDING
            locked.params = {**(locked.params or {}), "paid": paid}
            locked.next_attempt_at = timezone.now()
            locked.completed_at = None
            locked.save()
        elif not sent and locked.is_open and bool((locked.params or {}).get("paid")) != paid:
            locked.params = {**(locked.params or {}), "paid": paid}
            locked.save(update_fields=["params", "updated_at"])
        return locked


def _create_prepare(op, token: str):
    """
    Транзакция подготовки. Возвращает ("send", payload) | ("done", result) |
    ("need_registration", None).
    """
    from apps.orders.models import Order

    from .orders import (
        OneCOrderSyncBlocked,
        _send_moment_problem,
        build_order_payload,
        is_onec_uuid,
        resolve_warehouse_id,
    )

    Op = _op_model()
    with transaction.atomic():
        order = _lock_order(op.order_id, "store", "user")
        locked = _lock_owned(op.pk, token)
        if locked is None:
            return "done", {"ok": False, "reason": "lease_lost"}
        paid = bool((locked.params or {}).get("paid"))
        sent = bool(locked.attempts or locked.request_payload)

        def _close(status: str, code: str, message: str = "", **result: Any):
            _finish(locked, status=status, code=code, message=message)
            projected = _project_order_status(status)
            fields: dict[str, Any] = {"onec_last_error": f"{code}: {message}"[:512] if message else ""}
            if projected:
                fields["onec_sync_status"] = projected
            _save_order(order, **fields)
            _log(locked, "prepare", result=status, code=code)
            return "done", {"ok": status == Op.STATUS_SUCCEEDED, "status": status, "code": code, **result}

        if order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
            return _close(Op.STATUS_SKIPPED, "cancelled_in_onec", "Документ в 1С отменён; повторное создание запрещено")
        if (order.is_cancelled() or order.cancel_request_status == Order.CANCEL_REQUEST_PENDING) and not sent:
            return _close(Op.STATUS_SKIPPED, "order_cancelled")
        # Отмена после уже ушедшего запроса: сначала выясняем судьбу документа повтором
        # того же JSON (иначе запоздавший запрос «оживит» заказ после отмены), затем
        # операция отмены отменяет найденный документ.

        payload = dict(locked.request_payload or {})
        if not payload:
            snapshot = order.onec_payload_snapshot or {}
            if snapshot:
                snap_paid = snapshot.get("paid")
                if not isinstance(snap_paid, bool):
                    return _close(
                        Op.STATUS_ATTENTION,
                        "legacy_snapshot",
                        "Снимок создан до контракта v2 (без paid) — нужна сверка с 1С",
                    )
                if snap_paid != paid:
                    return _close(
                        Op.STATUS_ATTENTION,
                        "paid_mismatch",
                        f"Исходный JSON отправлен с paid={str(snap_paid).lower()}; повтор с другим paid запрещён",
                    )
                if order.onec_document_id and order.onec_sync_status in (Order.ONEC_SYNC_SYNCED, Order.ONEC_SYNC_PAID):
                    locked.request_payload = snapshot
                    return _close(Op.STATUS_SUCCEEDED, "", documentId=order.onec_document_id, skipped=True)
                payload = dict(snapshot)
            else:
                moment = _send_moment_problem(order, paid)
                if moment:
                    return _close(Op.STATUS_FAILED, moment, "Недопустимый момент первой отправки")
                client_id = (order.onec_client_id or "").strip()
                if not client_id and order.user_id:
                    client_id = (getattr(order.user, "onec_partner_id", None) or "").strip()
                if not client_id:
                    return "need_registration", None
                try:
                    if not is_onec_uuid(client_id):
                        raise OneCOrderSyncBlocked("ClientId (partnerId) не является UUID")
                    payload = build_order_payload(
                        order, paid=paid, client_id=client_id, warehouse_id=resolve_warehouse_id(order)
                    )
                except OneCOrderSyncBlocked as exc:
                    return _close(Op.STATUS_FAILED, "blocked", f"blocked: {exc}")
        elif bool(payload.get("paid")) != paid:
            return _close(Op.STATUS_ATTENTION, "paid_mismatch", "Параметр paid операции не совпадает со снимком")

        locked = _begin_attempt(op.pk, token, payload)
        if locked is None:
            return "done", {"ok": False, "reason": "lease_lost"}
        _save_order(
            order,
            onec_payload_snapshot=locked.request_payload,
            onec_client_id=locked.request_payload.get("ClientId", order.onec_client_id),
            onec_warehouse_id=locked.request_payload.get("warehouseId", order.onec_warehouse_id),
            onec_sync_status=Order.ONEC_SYNC_PENDING,
            onec_sync_attempts=locked.attempts,
            onec_sync_claim="",
        )
        return "send", dict(locked.request_payload)


def _save_order(order, **fields) -> None:
    from .orders import _save_order_fields

    _save_order_fields(order, **fields)


def _resolve_client_for_create(op, token: str, client: OneCClient | None) -> dict[str, Any] | None:
    """
    ClientId для первой отправки через операцию регистрации.
    None — ClientId сохранён; dict — итог (ожидание/ошибка) для операции создания.
    """
    from apps.orders.models import Order

    Op = _op_model()
    order = Order.objects.select_related("user").get(pk=op.order_id)
    reg = (
        ensure_user_registration_operation(order.user) if order.user_id else ensure_guest_registration_operation(order)
    )
    reg_outcome: dict[str, Any] = {}
    if reg.is_open:
        reg_outcome = process_operation(reg.pk, client=client)
        reg.refresh_from_db()
    if reg.status == Op.STATUS_SUCCEEDED:
        partner_id = (reg.result or {}).get("partnerId", "")
        if partner_id:
            Order.objects.filter(pk=order.pk, onec_client_id="").update(
                onec_client_id=partner_id, updated_at=timezone.now()
            )
        return None
    if reg.is_open:
        wait_until = max(reg.next_attempt_at or timezone.now(), timezone.now()) + timedelta(seconds=5)
        _release_not_sent(
            op.pk,
            token,
            status=Op.STATUS_RETRY,
            next_at=wait_until,
            code="waiting_registration",
            message=f"Ожидает регистрации покупателя ({reg.status}: {reg.last_error_code})",
        )
        Order.objects.filter(pk=order.pk).exclude(onec_sync_status=Order.ONEC_SYNC_CANCELLED).update(
            onec_sync_status=Order.ONEC_SYNC_PENDING,
            onec_last_error=f"waiting_registration: {reg.last_error_code}"[:512],
            updated_at=timezone.now(),
        )
        return {
            "ok": False,
            "status": Op.STATUS_RETRY,
            "code": "waiting_registration",
            "registration": reg.status,
            "transient": True,
            # Для предохранителя: ожидание — не сбой, если только сама регистрация
            # в этом проходе не получила временную ошибку 1С.
            "dependency_failed": bool(reg_outcome.get("transient")) and not reg_outcome.get("ok"),
            "http_status": reg.last_http_status,
            "error": f"waiting_registration: {reg.last_error_code}",
        }
    status = Op.STATUS_ATTENTION if reg.status == Op.STATUS_ATTENTION else Op.STATUS_FAILED
    code = f"client_registration_{reg.status}"
    message = f"Регистрация покупателя: {reg.last_error_code} {reg.last_error}".strip()
    with transaction.atomic():
        _lock_order(order.pk)
        locked = _lock_owned(op.pk, token)
        if locked is None:
            return {"ok": False, "reason": "lease_lost"}
        _finish(locked, status=status, code=code, message=message)
        _log(locked, "registration", result=status, code=code)
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=_project_order_status(status),
            onec_last_error=f"{code}: {message}"[:512],
            updated_at=timezone.now(),
        )
    return {"ok": False, "status": status, "code": code, "error": message}


def _process_create(op, token: str, client: OneCClient | None) -> dict[str, Any]:
    from apps.orders.models import Order

    from .orders import _create_response_problem

    Op = _op_model()
    action, data = _create_prepare(op, token)
    if action == "need_registration":
        outcome = _resolve_client_for_create(op, token, client)
        if outcome is not None:
            return outcome
        action, data = _create_prepare(op, token)
        if action == "need_registration":
            _release_not_sent(op.pk, token, status=Op.STATUS_RETRY, next_at=timezone.now() + timedelta(seconds=60))
            return {"ok": False, "status": Op.STATUS_RETRY, "code": "registration_incomplete"}
    if action == "done":
        return data

    payload = data
    api = client or OneCClient()
    result = None
    failure: Failure | None = None
    error_text = ""
    try:
        result = api.create_or_update_order(payload)
    except OneCClientError as exc:
        failure = classify_failure(exc)
        from .orders import safe_onec_error_text

        error_text = safe_onec_error_text(exc)

    with transaction.atomic():
        order = _lock_order(op.order_id)
        locked = _lock_owned(op.pk, token)
        if locked is None:
            # Аренду сняли (внешняя отмена/выдача в 1С): запоздавший ответ заказ не меняет.
            _log(op, "create", result="lease_lost", http=(result or {}).get("http_status", ""))
            return {"ok": False, "reason": "lease_lost"}
        if failure is not None:
            status, next_at, code = _failure_outcome(locked, failure)
            _finish(
                locked,
                status=status,
                code=code,
                message=error_text,
                next_attempt_at=next_at,
                last_http_status=failure.http_status,
                ambiguous=locked.ambiguous or failure.ambiguous,
            )
            _save_order(order, onec_sync_status=_project_order_status(status), onec_last_error=error_text)
            _log(locked, "create", result=status, failure=failure)
            return {
                "ok": False,
                "status": status,
                "code": code,
                "transient": failure.transient,
                "http_status": failure.http_status,
                "error": error_text,
            }

        problem = _create_response_problem(order, payload, result)
        if problem:
            code = problem.split(":", 1)[0]
            _finish(
                locked,
                status=Op.STATUS_ATTENTION,
                code=code,
                message=problem,
                last_http_status=result.get("http_status"),
            )
            _save_order(order, onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW, onec_last_error=problem[:512])
            _log(locked, "create", result="needs_attention", code=code)
            return {"ok": False, "status": Op.STATUS_ATTENTION, "code": code, "pending_review": True, "reason": code}

        paid = bool(payload["paid"])
        doc_id = result["documentId"]
        fields: dict[str, Any] = {
            "onec_document_id": doc_id,
            "onec_document_number": result["documentNumber"],
            "onec_document_type": result["documentType"],
            "onec_paid": paid,
            "onec_posted": result["posted"],
            "onec_sync_status": Order.ONEC_SYNC_PAID if paid else Order.ONEC_SYNC_SYNCED,
            "onec_last_error": "",
            "onec_synced_at": timezone.now(),
            "onec_sync_claim": "",
        }
        if not paid and not order.onec_order_document_id:
            fields["onec_order_document_id"] = doc_id
        _save_order(order, **fields)
        confirmed = {
            "documentId": doc_id,
            "documentNumber": result["documentNumber"],
            "documentType": result["documentType"],
            "posted": result["posted"],
            "created": result["created"],
        }
        _finish(locked, status=Op.STATUS_SUCCEEDED, result=confirmed, last_http_status=result.get("http_status"))
        _log(
            locked,
            "create",
            result="succeeded",
            http=result.get("http_status"),
            created=result["created"],
            recovered=locked.ambiguous,
        )
        return {
            "ok": True,
            "order_id": str(order.pk),
            "paid": paid,
            **confirmed,
            "http_status": result.get("http_status"),
        }


# --- Отмена заказа --------------------------------------------------------------------


def _create_may_exist_in_onec(order, create_op) -> bool:
    """
    Может ли в 1С существовать документ заказа. False — только когда это доказано:
    запрос создания не отправлялся или 1С его однозначно отклонила.
    """
    Op = _op_model()
    if order.onec_payload_snapshot or order.onec_document_id:
        # Снимок/документ мог появиться и до журнала операций (отправка прежним кодом).
        if create_op is None or not (create_op.attempts or create_op.request_payload):
            return True
    if create_op is None:
        return False
    if not (create_op.attempts or create_op.request_payload):
        return False
    if create_op.status in (Op.STATUS_REJECTED, Op.STATUS_FAILED) and not create_op.ambiguous:
        return False
    return True


CANCEL_LOCAL = "local"
CANCEL_PENDING = "pending"
CANCEL_BLOCKED = "blocked"


def request_onec_cancel(order, *, reason: str, allow_paid: bool) -> str:
    """
    Вызывается из cancel_order_and_release_stock под блокировкой заказа.

    pending — документ мог попасть в 1С: операция отмены в журнале, заказ остаётся
      активным (резерв не снят) до подтверждения 1С;
    local — в 1С документа нет (или отмена уже подтверждена/закрыта после сверки):
      отменять локально, неотправленная операция создания закрывается;
    blocked — 1С отклонила отмену (409) или отмена ждёт сверки: не подтверждать.
    """
    from apps.orders.models import Order

    Op = _op_model()
    if order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
        return CANCEL_LOCAL
    existing = _locked_ops().filter(business_key=cancel_key(order.pk)).first()
    if existing is not None:
        if existing.status in (Op.STATUS_SUCCEEDED, Op.STATUS_SKIPPED):
            return CANCEL_LOCAL
        if not existing.is_open:
            return CANCEL_BLOCKED
        if order.cancel_request_status != Order.CANCEL_REQUEST_PENDING:
            order.cancel_request_status = Order.CANCEL_REQUEST_PENDING
            order.save(update_fields=["cancel_request_status", "updated_at"])
        return CANCEL_PENDING

    create_op = _locked_ops().filter(business_key=create_key(order.pk)).first()
    if not _create_may_exist_in_onec(order, create_op):
        if create_op is not None and create_op.is_open:
            _finish(create_op, status=Op.STATUS_SKIPPED, code="order_cancelled")
            _log(create_op, "cancel_request", result="skipped")
        return CANCEL_LOCAL

    op, _ = _get_or_create_op(
        kind=Op.KIND_CANCEL_ORDER,
        business_key=cancel_key(order.pk),
        order=order,
        params={"reason": reason[:120], "allow_paid": bool(allow_paid)},
    )
    order.cancel_request_status = Order.CANCEL_REQUEST_PENDING
    order.save(update_fields=["cancel_request_status", "updated_at"])
    _log(op, "cancel_request", result="pending")
    op_pk = op.pk
    transaction.on_commit(lambda: dispatch_operation_async(op_pk))
    return CANCEL_PENDING


def ensure_cancel_operation_for_cancelled_order(order_id):
    """
    Заказ уже закрыт локально (вход 1С, устаревший путь, гонка с отправкой):
    если документ мог попасть в 1С — нужна операция отмены.
    """
    from apps.orders.models import Order

    Op = _op_model()
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None or not order.is_cancelled() or order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
            return None
        create_op = Op.objects.filter(business_key=create_key(order.pk)).first()
        if not _create_may_exist_in_onec(order, create_op):
            return None
        op, _ = _get_or_create_op(
            kind=Op.KIND_CANCEL_ORDER,
            business_key=cancel_key(order.pk),
            order=order,
            params={"reason": "after_local_cancel", "allow_paid": True},
        )
        return op


def _close_open_ops(order, *, code: str, kinds: tuple[str, ...] = ()) -> int:
    """
    Закрывает открытые операции заказа (вызывающий держит блокировку заказа).
    in_progress тоже: аренда снимается, запоздавший ответ воркера отбрасывается
    проверкой владельца аренды (_lock_owned).
    """
    Op = _op_model()
    qs = _locked_ops().filter(order=order, status__in=Op.OPEN_STATUSES)
    if kinds:
        qs = qs.filter(kind__in=kinds)
    closed = 0
    for op in qs.order_by("created_at"):
        in_flight = op.status == Op.STATUS_IN_PROGRESS
        _finish(
            op,
            status=Op.STATUS_SKIPPED,
            code=code,
            message="Запрос мог уйти в 1С; ответ будет проигнорирован" if in_flight else "",
        )
        _log(op, "external", result="skipped", code=code, in_flight=in_flight)
        closed += 1
    return closed


def on_order_cancelled_externally(order) -> None:
    """Отмена пришла из 1С: открытые операции заказа больше не нужны."""
    from apps.orders.models import Order

    _close_open_ops(order, code="cancelled_by_onec")
    if order.cancel_request_status:
        order.cancel_request_status = Order.CANCEL_REQUEST_NONE


def on_onec_reported_cancelled(order) -> None:
    """
    Входящее событие 1С «заказ отменён» (в т.ч. повтор для уже отменённого заказа):
    документ в 1С отменён — сверка не должна ставить отмену повторно.
    Вызывать под блокировкой заказа.
    """
    from apps.orders.models import Order

    _close_open_ops(order, code="cancelled_by_onec")
    fields: dict[str, Any] = {}
    if order.onec_sync_status != Order.ONEC_SYNC_CANCELLED:
        fields["onec_sync_status"] = Order.ONEC_SYNC_CANCELLED
    if order.cancel_request_status:
        fields["cancel_request_status"] = Order.CANCEL_REQUEST_NONE
    if fields:
        _save_order(order, **fields)


def on_order_fulfilled(order) -> None:
    """
    Заказ выдан (closed + completed): ожидающая отмена невозможна — операция отмены
    закрывается без отправки, запрос отмены у покупателя снимается.
    Вызывать под блокировкой заказа.
    """
    from apps.orders.models import Order

    Op = _op_model()
    _close_open_ops(order, code="order_fulfilled", kinds=(Op.KIND_CANCEL_ORDER,))
    if order.cancel_request_status:
        order.cancel_request_status = Order.CANCEL_REQUEST_NONE
        order.save(update_fields=["cancel_request_status", "updated_at"])


def _finalize_local_cancel(order, op) -> None:
    from apps.orders.models import Order
    from apps.orders.services import cancel_order_and_release_stock

    if order.cancel_request_status:
        order.cancel_request_status = Order.CANCEL_REQUEST_NONE
        order.save(update_fields=["cancel_request_status", "updated_at"])
    if order.is_fulfilled():
        logger.error("onec_op op=%s order=%s stage=finalize result=order_fulfilled", op.pk, order.pk)
        return
    if not order.is_cancelled():
        cancel_order_and_release_stock(
            order,
            reason=(op.params or {}).get("reason") or "onec_cancel_confirmed",
            allow_paid=True,
            skip_onec_cancel=True,
        )


def _cancel_prepare(op, token: str):
    from apps.orders.models import Order

    from .orders import original_paid_for_order

    Op = _op_model()
    with transaction.atomic():
        order = _lock_order(op.order_id)
        locked = _lock_owned(op.pk, token)
        if locked is None:
            return "done", {"ok": False, "reason": "lease_lost"}
        create_op = _locked_ops().filter(business_key=create_key(order.pk)).first()

        def _confirm_without_http(code: str):
            _finish(locked, status=Op.STATUS_SUCCEEDED, code="", result={"onec": code})
            _finalize_local_cancel(order, locked)
            _log(locked, "prepare", result="succeeded", code=code)
            return "done", {"ok": True, "status": Op.STATUS_SUCCEEDED, "reason": code}

        if order.is_fulfilled():
            _finish(locked, status=Op.STATUS_SKIPPED, code="order_fulfilled")
            if order.cancel_request_status:
                _save_order(order, cancel_request_status=Order.CANCEL_REQUEST_NONE)
            _log(locked, "prepare", result="skipped", code="order_fulfilled")
            return "done", {"ok": False, "status": Op.STATUS_SKIPPED, "code": "order_fulfilled"}
        if order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
            return _confirm_without_http("already_cancelled_in_onec")
        if (
            create_op is not None
            and create_op.status in Op.ACTIVE_STATUSES
            and not (create_op.attempts or create_op.request_payload)
            and not _create_may_exist_in_onec(order, create_op)
        ):
            _finish(create_op, status=Op.STATUS_SKIPPED, code="order_cancelled")
            return _confirm_without_http("never_sent")
        if create_op is not None and create_op.is_open:
            # Сначала выясняем судьбу создания (повтор идентичного JSON), затем отменяем.
            wait_until = max(create_op.next_attempt_at or timezone.now(), timezone.now()) + timedelta(seconds=5)
            locked.status = Op.STATUS_RETRY
            locked.lease_token = ""
            locked.lease_until = None
            locked.next_attempt_at = wait_until
            locked.last_error_code = "waiting_create"
            locked.last_error = f"Ожидает результата создания ({create_op.status})"
            locked.save()
            _log(locked, "prepare", result="retry_wait", code="waiting_create")
            return "done", {
                "ok": False,
                "status": Op.STATUS_RETRY,
                "code": "waiting_create",
                "reason": "sync_in_flight",
                "transient": True,
                "http_status": None,
                "error": "Создание заказа в 1С ещё не завершено — отмена будет выполнена после него",
            }
        if not _create_may_exist_in_onec(order, create_op):
            return _confirm_without_http("not_in_onec")

        payload = dict(locked.request_payload or {})
        if not payload:
            source = (create_op.request_payload if create_op is not None else None) or order.onec_payload_snapshot or {}
            paid = source.get("paid") if create_op is not None else original_paid_for_order(order)
            if not isinstance(paid, bool):
                _finish(
                    locked,
                    status=Op.STATUS_ATTENTION,
                    code="cancel_paid_unknown",
                    message="Исходное значение paid не сохранено (заказ до контракта v2) — отмена только после сверки",
                )
                _save_order(
                    order,
                    onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW,
                    onec_last_error="cancel_paid_unknown: исходное paid неизвестно",
                )
                _log(locked, "prepare", result="needs_attention", code="cancel_paid_unknown")
                return "done", {"ok": False, "status": Op.STATUS_ATTENTION, "code": "cancel_paid_unknown"}
            payload = {"orderId": str(source.get("orderId") or order.pk), "paid": paid}
        locked = _begin_attempt(op.pk, token, payload)
        if locked is None:
            return "done", {"ok": False, "reason": "lease_lost"}
        return "send", {"payload": dict(locked.request_payload), "document_id": order.onec_document_id or ""}


def _process_cancel(op, token: str, client: OneCClient | None) -> dict[str, Any]:
    from apps.orders.models import Order

    from .orders import _cancel_response_problem, safe_onec_error_text

    Op = _op_model()
    action, data = _cancel_prepare(op, token)
    if action == "done":
        return data
    payload = data["payload"]
    api = client or OneCClient()
    result = None
    failure: Failure | None = None
    error_text = ""
    try:
        result = api.cancel_order(order_id=payload["orderId"], paid=payload["paid"])
    except OneCClientError as exc:
        failure = classify_failure(exc)
        error_text = f"cancel {safe_onec_error_text(exc)}"[:512]

    with transaction.atomic():
        order = _lock_order(op.order_id)
        locked = _lock_owned(op.pk, token)
        if locked is None:
            # Операцию закрыли, пока шёл запрос (выдача/отмена в 1С): ответ не применяем.
            _log(op, "cancel", result="lease_lost", http=(result or {}).get("http_status", ""))
            return {"ok": False, "reason": "lease_lost"}
        if failure is not None:
            status, next_at, code = _failure_outcome(locked, failure)
            _finish(
                locked,
                status=status,
                code=code,
                message=error_text,
                next_attempt_at=next_at,
                last_http_status=failure.http_status,
                ambiguous=locked.ambiguous or failure.ambiguous,
            )
            fields: dict[str, Any] = {"onec_last_error": error_text}
            if status in (Op.STATUS_ATTENTION, Op.STATUS_REJECTED):
                fields["onec_sync_status"] = Order.ONEC_SYNC_PENDING_REVIEW
            else:
                fields["onec_sync_status"] = Order.ONEC_SYNC_PENDING
            if failure.code == "http_409" and order.cancel_request_status == Order.CANCEL_REQUEST_PENDING:
                # «При 409 не подтверждайте отмену покупателю».
                fields["cancel_request_status"] = Order.CANCEL_REQUEST_REJECTED
            _save_order(order, **fields)
            _log(locked, "cancel", result=status, failure=failure)
            return {
                "ok": False,
                "status": status,
                "code": code,
                "transient": failure.transient,
                "http_status": failure.http_status,
                "error": error_text,
            }

        problem = _cancel_response_problem(
            result, order_id_1c=payload["orderId"], expected_document_id=data["document_id"]
        )
        if problem:
            code = problem.split(":", 1)[0]
            _finish(
                locked,
                status=Op.STATUS_ATTENTION,
                code=code,
                message=problem,
                last_http_status=result.get("http_status"),
            )
            _save_order(order, onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW, onec_last_error=problem[:512])
            _log(locked, "cancel", result="needs_attention", code=code)
            return {"ok": False, "status": Op.STATUS_ATTENTION, "code": code, "pending_review": True, "reason": code}

        confirmed = {
            "cancelled": result.get("cancelled") is True,
            "alreadyCancelled": result.get("alreadyCancelled") is True,
            "paid": payload["paid"],
        }
        if order.is_fulfilled():
            # Сайт считает заказ выданным, 1С подтвердила отмену — противоречие: только сверка.
            _finish(
                locked,
                status=Op.STATUS_ATTENTION,
                code="cancel_after_fulfillment",
                message="1С подтвердила отмену выданного заказа",
                result=confirmed,
                last_http_status=result.get("http_status"),
            )
            _save_order(
                order,
                onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW,
                onec_last_error="cancel_after_fulfillment: 1С подтвердила отмену выданного заказа",
                cancel_request_status=Order.CANCEL_REQUEST_NONE,
            )
            _log(locked, "cancel", result="needs_attention", code="cancel_after_fulfillment")
            return {"ok": False, "status": Op.STATUS_ATTENTION, "code": "cancel_after_fulfillment", "pending_review": True}
        _finish(locked, status=Op.STATUS_SUCCEEDED, result=confirmed, last_http_status=result.get("http_status"))
        _save_order(
            order, onec_sync_status=Order.ONEC_SYNC_CANCELLED, onec_last_error="", onec_synced_at=timezone.now()
        )
        _finalize_local_cancel(order, locked)
        _log(locked, "cancel", result="succeeded", http=result.get("http_status"))
        return {"ok": True, "order_id": str(order.pk), **confirmed}


# --- Обработка и диспетчер ------------------------------------------------------------


def _gate(op, client: OneCClient | None) -> str:
    """Пусто — можно отправлять; иначе причина отложить (операция не трогается)."""
    from .orders import OneCOrderSyncBlocked, assert_onec_base_url_configured, order_sync_enabled

    Op = _op_model()
    if op.kind == Op.KIND_REGISTER_PARTNER:
        if client is not None:
            return ""
        if not getattr(settings, "ONE_C_API_ENABLED", False):
            return "sync_disabled"
    elif client is None and not order_sync_enabled():
        return "sync_disabled"
    try:
        assert_onec_base_url_configured()
    except OneCOrderSyncBlocked:
        return "config_blocked"
    return ""


_HANDLERS = {
    "register_partner": _process_register,
    "create_order": _process_create,
    "cancel_order": _process_cancel,
}


def process_operation(op_id, *, client: OneCClient | None = None, force: bool = False) -> dict[str, Any]:
    """Одна попытка операции под арендой. Безопасна при параллельных/повторных вызовах."""
    Op = _op_model()
    op = Op.objects.filter(pk=op_id).first()
    if op is None:
        return {"ok": False, "skipped": True, "reason": "missing"}
    if op.status == Op.STATUS_SUCCEEDED:
        return {"ok": True, "skipped": True, "reason": "already_succeeded", "status": op.status, **(op.result or {})}
    if not op.is_open:
        return {"ok": False, "skipped": True, "reason": "closed", "status": op.status, "code": op.last_error_code}
    blocked = _gate(op, client)
    if blocked:
        if blocked == "config_blocked":
            logger.error("onec_op op=%s kind=%s stage=gate result=config_blocked", op.pk, op.kind)
        return {"ok": False, "skipped": True, "reason": blocked, "status": op.status}
    op, token = _acquire(op_id, force=force)
    if op is None:
        return {"ok": False, "skipped": True, "reason": token}
    try:
        outcome = _HANDLERS[op.kind](op, token, client)
    except Exception:
        # Неожиданная ошибка: аренда истечёт, восстановление пометит результат неоднозначным.
        logger.exception("onec_op op=%s kind=%s stage=handler result=crash", op.pk, op.kind)
        raise
    outcome.setdefault("operation_id", str(op.pk))
    return outcome


def recover_expired_leases(*, limit: int = 100) -> int:
    """Операции, чей воркер умер под арендой, возвращаются в очередь как неоднозначные."""
    Op = _op_model()
    now = timezone.now()
    count = 0
    ids = list(
        Op.objects.filter(status=Op.STATUS_IN_PROGRESS, lease_until__lt=now).values_list("pk", flat=True)[:limit]
    )
    for pk in ids:
        with transaction.atomic():
            op = _locked_ops(skip_locked=True).filter(pk=pk, status=Op.STATUS_IN_PROGRESS, lease_until__lt=now).first()
            if op is None:
                continue
            op.status = Op.STATUS_UNCERTAIN if op.attempts else Op.STATUS_PENDING
            op.ambiguous = op.ambiguous or bool(op.attempts)
            op.recoveries += 1
            op.lease_token = ""
            op.lease_until = None
            op.next_attempt_at = now
            op.last_error_code = "lease_expired"
            op.last_error = "Обработчик прервался под арендой; результат проверяется повтором"
            op.save()
        _log(op, "recover", result=op.status, code="lease_expired")
        count += 1
    return count


DEPENDENCY_WAIT_CODES = frozenset({"waiting_create", "waiting_registration", "registration_incomplete"})


def dispatch_due_operations(*, limit: int | None = None, client: OneCClient | None = None) -> dict[str, Any]:
    """
    Celery Beat: восстановление аренд и обработка созревших операций по одной
    (ограничение нагрузки на 1С). Серия временных отказов прерывает проход.
    """
    Op = _op_model()
    batch = max(1, int(limit or _int_setting("ONE_C_DISPATCH_BATCH", 20)))
    breaker = max(1, _int_setting("ONE_C_DISPATCH_FAILURE_BREAKER", 3))
    stats: dict[str, Any] = {"recovered": recover_expired_leases(), "processed": 0, "succeeded": 0, "failed": 0}
    now = timezone.now()
    due = list(
        Op.objects.filter(status__in=Op.ACTIVE_STATUSES)
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .order_by("next_attempt_at", "created_at")
        .values_list("pk", flat=True)[:batch]
    )
    consecutive = 0
    for pk in due:
        try:
            outcome = process_operation(pk, client=client)
        except Exception:
            stats["failed"] += 1
            consecutive += 1
        else:
            if outcome.get("skipped"):
                continue
            stats["processed"] += 1
            if outcome.get("ok"):
                stats["succeeded"] += 1
                consecutive = 0
            elif outcome.get("code") in DEPENDENCY_WAIT_CODES and not outcome.get("dependency_failed"):
                # Ожидание зависимой операции — не ошибка обмена с 1С: счётчик не меняется.
                stats["waiting"] = stats.get("waiting", 0) + 1
            elif outcome.get("transient"):
                stats["failed"] += 1
                consecutive += 1
            else:
                consecutive = 0
        if consecutive >= breaker:
            stats["breaker_open"] = True
            logger.warning("onec_dispatch stage=breaker result=paused consecutive_failures=%s", consecutive)
            break
    return stats


def dispatch_operation_async(op_id) -> None:
    """Быстрый путь после commit; при недоступном брокере операцию подберёт диспетчер."""
    try:
        from apps.orders.tasks import process_onec_operation_task

        process_onec_operation_task.delay(str(op_id))
    except Exception:
        logger.exception("onec_op op=%s stage=enqueue result=deferred_to_dispatcher", op_id)


def reopen_operation(op, *, note: str = "") -> None:
    """Ручное решение после сверки в 1С: повторить сохранённый запрос без изменений."""
    Op = _op_model()
    with transaction.atomic():
        if op.order_id:
            _lock_order(op.order_id)
        locked = _locked_ops().get(pk=op.pk)
        if locked.status == Op.STATUS_IN_PROGRESS:
            return
        locked.status = Op.STATUS_PENDING
        locked.next_attempt_at = timezone.now()
        locked.completed_at = None
        locked.last_error_code = "reopened"
        locked.last_error = note[:512]
        locked.params = {**(locked.params or {}), "bad_responses": 0}
        locked.save()
        if locked.kind == Op.KIND_CANCEL_ORDER and locked.order_id:
            from apps.orders.models import Order

            Order.objects.filter(pk=locked.order_id, cancel_request_status=Order.CANCEL_REQUEST_REJECTED).update(
                cancel_request_status=Order.CANCEL_REQUEST_PENDING, updated_at=timezone.now()
            )
    op.refresh_from_db()


def resolve_operation_manually(op_id) -> bool:
    """
    Ручное решение после сверки в 1С: операция закрывается без отправки (skipped).
    Для отмены снимается запрос у покупателя (pending/rejected): автоматическая
    отмена больше не выполняется; если заказ отменён в 1С вручную, менеджер отменяет
    его на сайте — отмена пройдёт локально (операция уже закрыта).
    """
    from apps.orders.models import Order

    Op = _op_model()
    op = Op.objects.filter(pk=op_id).first()
    if op is None:
        return False
    with transaction.atomic():
        order = _lock_order(op.order_id) if op.order_id else None
        locked = _locked_ops().filter(
            pk=op_id, status__in=(Op.STATUS_ATTENTION, Op.STATUS_REJECTED, Op.STATUS_FAILED)
        ).first()
        if locked is None:
            return False
        _finish(locked, status=Op.STATUS_SKIPPED, code="manual_resolved", message=locked.last_error)
        if locked.kind == Op.KIND_CANCEL_ORDER and order is not None and order.cancel_request_status:
            _save_order(order, cancel_request_status=Order.CANCEL_REQUEST_NONE)
        _log(locked, "manual", result="skipped", code="manual_resolved")
    return True


def operations_health() -> dict[str, Any]:
    """Метрики обмена для мониторинга (без ПДн)."""
    from django.db.models import Count, Min, Sum

    Op = _op_model()
    now = timezone.now()
    by_status = {
        f"{row['kind']}:{row['status']}": row["n"]
        for row in Op.objects.values("kind", "status").annotate(n=Count("pk")).order_by()
    }
    open_qs = Op.objects.filter(status__in=Op.OPEN_STATUSES)
    oldest = open_qs.aggregate(m=Min("created_at"))["m"]
    day = now - timedelta(hours=24)
    last_success = (
        Op.objects.filter(status=Op.STATUS_SUCCEEDED)
        .order_by("-completed_at")
        .values_list("completed_at", flat=True)
        .first()
    )
    return {
        "by_status": by_status,
        "open": open_qs.count(),
        "uncertain": Op.objects.filter(status=Op.STATUS_UNCERTAIN).count(),
        "needs_attention": Op.objects.filter(status=Op.STATUS_ATTENTION).count(),
        "rejected_or_failed": Op.objects.filter(
            status__in=(Op.STATUS_REJECTED, Op.STATUS_FAILED), completed_at__gte=now - timedelta(days=7)
        ).count(),
        "conflicts_409": Op.objects.filter(last_error_code="http_409").count(),
        "expired_leases": Op.objects.filter(status=Op.STATUS_IN_PROGRESS, lease_until__lt=now).count(),
        "oldest_open_age_seconds": int((now - oldest).total_seconds()) if oldest else 0,
        "succeeded_24h": Op.objects.filter(status=Op.STATUS_SUCCEEDED, completed_at__gte=day).count(),
        "retries_24h": Op.objects.filter(last_attempt_at__gte=day, attempts__gt=1).aggregate(s=Sum("attempts"))["s"]
        or 0,
        "recoveries_total": Op.objects.aggregate(s=Sum("recoveries"))["s"] or 0,
        "cancel_pending": Op.objects.filter(kind=Op.KIND_CANCEL_ORDER, status__in=Op.OPEN_STATUSES).count(),
        "last_success_at": last_success.isoformat() if last_success else None,
    }
