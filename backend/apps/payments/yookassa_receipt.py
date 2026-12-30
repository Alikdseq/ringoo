"""
Чек для «Чеки от ЮKassa» при создании платежа.

Схема: https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/payments
amount в позиции — цена за единицу; сумма чека = Σ(quantity × amount).
Налоговые коды берутся только из настроек. Пустые настройки — отказ, без подстановки.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings

from apps.orders.models import Order
from apps.payments.services import PaymentError

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Магазин передаёт товар после полной оплаты. Первый чек — только полная предоплата.
_FIRST_RECEIPT_MODE = "full_prepayment"
_SETTLEMENT_MODE = "full_payment"
_PAYMENT_SUBJECTS = frozenset(
    {
        "commodity",
        "excise",
        "job",
        "service",
        "payment",
        "casino",
        "gambling_bet",
        "gambling_prize",
        "lottery",
        "lottery_prize",
        "intellectual_activity",
        "agent_commission",
        "property_right",
        "non_operating_gain",
        "sales_tax",
        "resort_fee",
        "marked",
        "non_marked",
        "marked_excise",
        "non_marked_excise",
        "fine",
        "tax",
        "lien",
        "cost",
        "agent_withdrawals",
        "pension_insurance_without_payouts",
        "pension_insurance_with_payouts",
        "health_insurance_without_payouts",
        "health_insurance_with_payouts",
        "health_insurance",
        "another",
    }
)
_MEASURES = frozenset({"piece"})
_MAX_ITEMS = 80
_MAX_DESCRIPTION = 128


def receipts_enabled() -> bool:
    return bool(getattr(settings, "YOOKASSA_RECEIPTS_ENABLED", True))


def _money(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_invalid_amount",
        ) from exc


def _format_money(value: Decimal) -> str:
    return f"{value:.2f}"


def _parse_vat_code(raw: str) -> int:
    try:
        vat_code = int(raw)
    except ValueError as exc:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_invalid",
        ) from exc
    if vat_code < 1 or vat_code > 12:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_invalid",
        )
    return vat_code


def _require_subject_and_measure() -> tuple[str, str]:
    # Признак предмета расчёта задаёт только конфигурация.
    # Пустое значение не подменяется commodity: бухгалтер ещё не подтвердил код.
    subject = str(getattr(settings, "YOOKASSA_RECEIPT_PAYMENT_SUBJECT", "") or "").strip()
    measure = str(getattr(settings, "YOOKASSA_RECEIPT_MEASURE", "") or "").strip() or "piece"
    if not subject:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_missing",
        )
    if subject not in _PAYMENT_SUBJECTS or measure not in _MEASURES:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_invalid",
        )
    if subject in {"marked", "marked_excise", "non_marked", "non_marked_excise"}:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_mark_code_required",
        )
    return subject, measure


def _require_tax_settings() -> tuple[int, str, str, str]:
    raw_vat = str(getattr(settings, "YOOKASSA_RECEIPT_VAT_CODE", "") or "").strip()
    mode = str(getattr(settings, "YOOKASSA_RECEIPT_PAYMENT_MODE", "") or "").strip() or _FIRST_RECEIPT_MODE
    if not raw_vat:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_missing",
        )
    vat_code = _parse_vat_code(raw_vat)
    # Подтверждённый сценарий магазина: товар выдаётся после оплаты.
    if mode != _FIRST_RECEIPT_MODE:
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_tax_settings_invalid",
        )
    subject, measure = _require_subject_and_measure()
    return vat_code, mode, subject, measure


def settlement_vat_code() -> int:
    """Код НДС чека полного расчёта. Пустое значение не подменяется кодом предоплаты."""
    raw = str(getattr(settings, "YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE", "") or "").strip()
    if not raw:
        raise PaymentError(
            "Чек зачёта предоплаты временно недоступен.",
            code="receipt_tax_settings_missing",
        )
    return _parse_vat_code(raw)


def _customer(order: Order) -> dict[str, str]:
    email = (order.email or "").strip()
    if not email or not _EMAIL_RE.match(email):
        raise PaymentError(
            "Для оплаты укажите email: на него придёт чек.",
            code="receipt_email_required",
        )
    customer = {"email": email}
    phone_digits = re.sub(r"\D", "", order.phone or "")
    # Телефон необязателен: чек уходит только на email. Некорректный номер не отправляем.
    if 10 <= len(phone_digits) <= 15:
        customer["phone"] = phone_digits
    full_name = (order.full_name or "").strip()
    if full_name:
        customer["full_name"] = full_name[:256]
    return customer


def _item_description(title: str, color_label: str) -> str:
    base = (title or "").strip()
    color = (color_label or "").strip()
    text = f"{base} ({color})" if color else base
    if not text:
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_item_description_missing",
        )
    return text[:_MAX_DESCRIPTION]


def build_payment_receipt(order: Order, payment_amount: Decimal) -> dict[str, Any]:
    """Собрать receipt по снимку заказа. Сумма позиций должна совпасть с платежом."""
    if not receipts_enabled():
        raise PaymentError(
            "Онлайн-оплата временно недоступна.",
            code="receipt_disabled",
        )
    vat_code, mode, subject, measure = _require_tax_settings()
    items = list(order.items.all().order_by("created_at", "id"))
    if not items:
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_items_missing",
        )
    if len(items) > _MAX_ITEMS:
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_too_many_items",
        )
    if _money(order.bonus_used or 0) != Decimal("0.00"):
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_bonus_unsupported",
        )
    if _money(order.delivery_cost or 0) != Decimal("0.00"):
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_delivery_unsupported",
        )

    receipt_items: list[dict[str, Any]] = []
    total = Decimal("0.00")
    for item in items:
        quantity = int(item.quantity or 0)
        if quantity <= 0:
            raise PaymentError(
                "Не удалось подготовить чек для оплаты.",
                code="receipt_quantity_invalid",
            )
        unit = _money(item.price)
        line = _money(item.item_total)
        if unit <= 0 or line <= 0 or (unit * quantity).quantize(Decimal("0.01")) != line:
            raise PaymentError(
                "Не удалось подготовить чек для оплаты.",
                code="receipt_line_mismatch",
            )
        total += line
        receipt_items.append(
            {
                "description": _item_description(item.product_title, item.color_label),
                # Официальный пример API передаёт quantity числом, не строкой.
                "quantity": quantity,
                "amount": {"value": _format_money(unit), "currency": "RUB"},
                "vat_code": vat_code,
                "payment_mode": mode,
                "payment_subject": subject,
                "measure": measure,
            }
        )

    expected = _money(payment_amount)
    if total != expected or _money(order.total_amount) != expected:
        raise PaymentError(
            "Не удалось подготовить чек для оплаты.",
            code="receipt_total_mismatch",
        )

    receipt: dict[str, Any] = {
        "customer": _customer(order),
        "items": receipt_items,
        "internet": "true",
    }
    tax_system = str(getattr(settings, "YOOKASSA_RECEIPT_TAX_SYSTEM_CODE", "") or "").strip()
    if tax_system:
        try:
            code = int(tax_system)
        except ValueError as exc:
            raise PaymentError(
                "Онлайн-оплата временно недоступна.",
                code="receipt_tax_settings_invalid",
            ) from exc
        if code < 1 or code > 6:
            raise PaymentError(
                "Онлайн-оплата временно недоступна.",
                code="receipt_tax_settings_invalid",
            )
        receipt["tax_system_code"] = code
    return receipt


def build_settlement_receipt(
    *,
    first_receipt: dict[str, Any],
    payment_id: str,
    payment_amount: Decimal,
) -> dict[str, Any]:
    """
    Чек полного расчёта с зачётом предоплаты.
    Состав берётся из неизменяемого снимка первого чека, не из текущего заказа.
    """
    if not isinstance(first_receipt, dict) or not first_receipt:
        raise PaymentError(
            "Не удалось подготовить чек зачёта предоплаты.",
            code="receipt_snapshot_missing",
        )
    source_items = first_receipt.get("items")
    if not isinstance(source_items, list) or not source_items:
        raise PaymentError(
            "Не удалось подготовить чек зачёта предоплаты.",
            code="receipt_items_missing",
        )
    customer = first_receipt.get("customer")
    if not isinstance(customer, dict) or not str(customer.get("email") or "").strip():
        raise PaymentError(
            "Не удалось подготовить чек зачёта предоплаты.",
            code="receipt_email_required",
        )
    vat_code = settlement_vat_code()
    items: list[dict[str, Any]] = []
    total = Decimal("0.00")
    for raw in source_items:
        if not isinstance(raw, dict):
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_item_invalid",
            )
        if str(raw.get("payment_mode") or "") != _FIRST_RECEIPT_MODE:
            raise PaymentError(
                "Первый чек не является полной предоплатой.",
                code="receipt_prepayment_required",
            )
        subject = str(raw.get("payment_subject") or "").strip()
        if not subject:
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_snapshot_missing",
            )
        if subject in {"marked", "marked_excise", "non_marked", "non_marked_excise"}:
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_mark_code_required",
            )
        try:
            quantity = int(raw.get("quantity"))
        except (TypeError, ValueError) as exc:
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_quantity_invalid",
            ) from exc
        amount = raw.get("amount") if isinstance(raw.get("amount"), dict) else {}
        unit = _money(amount.get("value"))
        if quantity <= 0 or unit <= 0:
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_quantity_invalid",
            )
        total += (unit * quantity).quantize(Decimal("0.01"))
        item = {
            "description": str(raw.get("description") or "")[:_MAX_DESCRIPTION],
            "quantity": quantity,
            "amount": {"value": _format_money(unit), "currency": "RUB"},
            "vat_code": vat_code,
            "payment_mode": _SETTLEMENT_MODE,
            "payment_subject": subject,
            "measure": str(raw.get("measure") or "piece"),
        }
        if not item["description"]:
            raise PaymentError(
                "Не удалось подготовить чек зачёта предоплаты.",
                code="receipt_item_description_missing",
            )
        items.append(item)

    expected = _money(payment_amount)
    if total != expected:
        raise PaymentError(
            "Не удалось подготовить чек зачёта предоплаты.",
            code="receipt_total_mismatch",
        )
    yk_payment_id = str(payment_id or "").strip()
    if not yk_payment_id:
        raise PaymentError(
            "Не удалось подготовить чек зачёта предоплаты.",
            code="yookassa_bad_id",
        )
    payload: dict[str, Any] = {
        "customer": {
            key: customer[key]
            for key in ("email", "phone", "full_name")
            if str(customer.get(key) or "").strip()
        },
        "payment_id": yk_payment_id,
        "type": "payment",
        "send": True,
        "items": items,
        "internet": "true",
        "settlements": [
            {
                "type": "prepayment",
                "amount": {"value": _format_money(expected), "currency": "RUB"},
            }
        ],
    }
    if "tax_system_code" in first_receipt:
        payload["tax_system_code"] = first_receipt["tax_system_code"]
    return payload


def receipt_fingerprint(receipt: dict[str, Any]) -> str:
    """Стабильный отпечаток без отдельного хранения email в логах."""
    import hashlib
    import json

    payload = json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
