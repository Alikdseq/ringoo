"""
Регистрация покупателя в 1С (POST SiteRegistration/registrate).

Только серверный слой. Не вызывается из браузера.
1С ищет контрагента по полному имени и телефону одновременно («найти или создать»):
повтор того же запроса возвращает найденного контрагента. Поэтому:
- при сохранённом partnerId повторная регистрация не выполняется;
- снимок запроса фиксируется в журнале операций до HTTP; повторы и проверка
  неоднозначного результата (тайм-аут) — тем же запросом, без изменений ФИО/телефона;
- HTTP выполняется вне транзакции; параллельные попытки отсекает аренда операции в БД;
- partnerId сохраняется условным UPDATE (ранее сохранённый не перезаписывается).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from django.db.models import Q
from django.utils import timezone

from .client import OneCClient

logger = logging.getLogger(__name__)


class OneCRegistrationError(Exception):
    """Ошибка регистрации партнёра (без утечки секретов пользователю)."""

    def __init__(self, public_message: str, *, technical: str = "", retryable: bool = False):
        super().__init__(public_message)
        self.public_message = public_message
        self.technical = technical or public_message
        self.retryable = retryable


@dataclass(frozen=True)
class RegistrationResult:
    partner_id: str | None
    status: str
    created: bool
    skipped: bool
    message: str


def normalize_phone_for_onec(raw: str | None) -> str | None:
    """
    Правило инструкции 1С: убрать разделители; 10 цифр → «7» + цифры;
    11 цифр с ведущей 8 → 7. Итог — «7» и десять цифр, иначе None.
    """
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10:
        return "7" + digits
    if len(digits) == 11 and digits[0] == "8":
        return "7" + digits[1:]
    if len(digits) == 11 and digits[0] == "7":
        return digits
    return None


def _clean_name_part(value: Any) -> str:
    return " ".join(str(value or "").split())


def split_full_name_strict(full_name: str) -> tuple[str, str, str]:
    """
    «Фамилия Имя [Отчество…]» → (lastName, firstName, middleName).
    Одно слово → ("", "", ""): фамилию и имя не выдумываем.
    """
    parts = _clean_name_part(full_name).split(" ") if _clean_name_part(full_name) else []
    if len(parts) < 2:
        return "", "", ""
    return parts[0], parts[1], " ".join(parts[2:])


def _split_name(user) -> tuple[str, str, str]:
    profile = getattr(user, "profile", None)
    last_name = _clean_name_part(getattr(profile, "last_name", None) or user.last_name)
    first_name = _clean_name_part(getattr(profile, "first_name", None) or user.first_name)
    middle_name = _clean_name_part(getattr(profile, "middle_name", None))
    return last_name, first_name, middle_name


def _mark_user(user_pk, *, status: str, error: str) -> None:
    """Статус без partnerId; уже сохранённый partnerId не трогаем."""
    from apps.users.models import CustomUser

    CustomUser.objects.filter(pk=user_pk).filter(Q(onec_partner_id__isnull=True) | Q(onec_partner_id="")).update(
        onec_partner_status=status,
        onec_partner_last_error=error[:500],
        updated_at=timezone.now(),
    )


def register_user_in_onec(
    user,
    *,
    client: OneCClient | None = None,
    force: bool = False,
) -> RegistrationResult:
    """
    Регистрирует пользователя в 1С через журнал операций и сохраняет partnerId.

    - Уже есть onec_partner_id → skip (повторный POST не выполняется, даже с force).
    - Параллельная регистрация этого же пользователя → skip (аренда операции в БД).
    - Тайм-аут/сеть → результат проверяется автоматически повтором того же запроса
      (registrate — «найти или создать» по ФИО и телефону); 5xx → повтор по расписанию.
    - 409/конфликт partnerId → требуется сверка (pending_review); force — ручное решение.
    """
    from apps.orders.models import OneCOperation
    from apps.users.models import CustomUser

    from . import operations

    fresh = CustomUser.objects.select_related("profile").get(pk=user.pk)
    existing = (fresh.onec_partner_id or "").strip()
    if existing:
        return RegistrationResult(
            partner_id=existing,
            status=fresh.onec_partner_status or CustomUser.ONEC_PARTNER_SYNCED,
            created=False,
            skipped=True,
            message="partnerId уже сохранён",
        )

    last_name, first_name, _ = _split_name(fresh)
    phone = normalize_phone_for_onec(fresh.phone)
    if not last_name or not first_name or not phone:
        reason = "Нет фамилии или имени для 1С" if phone else "Телефон не соответствует формату 1С"
        _mark_user(fresh.pk, status=CustomUser.ONEC_PARTNER_ERROR, error=reason)
        raise OneCRegistrationError(
            "Недостаточно данных для регистрации в 1С",
            technical=reason,
        )

    op = operations.ensure_user_registration_operation(fresh)
    if force and op.status == OneCOperation.STATUS_ATTENTION:
        operations.reopen_operation(op, note="force: повтор регистрации после сверки")
    outcome = operations.process_operation(op.pk, client=client, force=force)

    if outcome.get("ok"):
        return RegistrationResult(
            partner_id=outcome.get("partnerId"),
            status=CustomUser.ONEC_PARTNER_SYNCED,
            created=bool(outcome.get("created")),
            skipped=bool(outcome.get("skipped")),
            message="partnerId сохранён",
        )
    status = outcome.get("status") or op.status
    if outcome.get("skipped"):
        reason = outcome.get("reason")
        if reason == "busy":
            message = "Регистрация в 1С уже выполняется"
        elif status == OneCOperation.STATUS_ATTENTION:
            message = "Требуется сверка с 1С перед повторной отправкой"
        else:
            message = f"Регистрация отложена: {reason}"
        user_status = (
            CustomUser.ONEC_PARTNER_PENDING_REVIEW
            if status == OneCOperation.STATUS_ATTENTION
            else fresh.onec_partner_status or CustomUser.ONEC_PARTNER_NONE
        )
        return RegistrationResult(partner_id=None, status=user_status, created=False, skipped=True, message=message)
    if status == OneCOperation.STATUS_UNCERTAIN:
        logger.warning("1C registration indeterminate for user=%s — auto recheck scheduled", fresh.pk)
        return RegistrationResult(
            partner_id=None,
            status=CustomUser.ONEC_PARTNER_NONE,
            created=False,
            skipped=False,
            message="Результат неизвестен — будет проверен повтором того же запроса",
        )
    technical = outcome.get("code") or "registration_failed"
    raise OneCRegistrationError(
        "Не удалось сохранить партнёра 1С"
        if technical == "partner_id_conflict"
        else "Не удалось зарегистрировать покупателя в 1С",
        technical=technical,
        retryable=bool(outcome.get("transient")),
    )


def public_registration_payload(
    last_name: str,
    first_name: str,
    phone: str,
    middle_name: str = "",
) -> dict[str, Any]:
    """Валидация полей до отправки (без HTTP)."""
    last_name = _clean_name_part(last_name)
    first_name = _clean_name_part(first_name)
    middle_name = _clean_name_part(middle_name)
    normalized = normalize_phone_for_onec(phone)
    if not last_name or not first_name:
        raise OneCRegistrationError("Укажите фамилию и имя")
    if not normalized:
        raise OneCRegistrationError("Укажите корректный телефон")
    payload: dict[str, Any] = {"lastName": last_name, "firstName": first_name}
    if middle_name:
        payload["middleName"] = middle_name
    payload["phone"] = normalized
    return payload
