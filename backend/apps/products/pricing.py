"""
Двухценовая схема витрины / checkout (блок «Цены и скидки»).

base (из 1С / Product.price / ProductColor.effective_price):
  серийный:
    cash_price     = base
    non_cash_price = base * 1.20
  несерийный:
    cash_price = non_cash_price = base  (без наценки 20%)

Способы оплаты (значения Order.payment_type):
  cash              → cash_price
  card_on_delivery  → non_cash_price  (карта = безнал)
  online            → non_cash_price
  bank_transfer     → non_cash_price (исторический; новые заказы блокируются отдельно)

Наценка идемпотентна: всегда от базовой цены каталога, не от уже увеличенной.
Исходный Product.price в БД не меняется.
Серийность берётся из Product.is_serial (подтверждение seriesID из 1С).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

MONEY_QUANT = Decimal("0.01")
NON_CASH_MARKUP = Decimal("1.20")

# Совпадает с Order.PAYMENT_*; строки, чтобы не тянуть orders.models в products.
PAYMENT_CASH = "cash"
PAYMENT_CARD_ON_DELIVERY = "card_on_delivery"
PAYMENT_BANK_TRANSFER = "bank_transfer"
PAYMENT_ONLINE = "online"

CASH_PAYMENT_TYPES = frozenset({PAYMENT_CASH})
NON_CASH_PAYMENT_TYPES = frozenset(
    {
        PAYMENT_CARD_ON_DELIVERY,
        PAYMENT_BANK_TRANSFER,
        PAYMENT_ONLINE,
    }
)


def quantize_money(value: Decimal | int | str) -> Decimal:
    return Decimal(value).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def cash_price(base: Decimal | int | str, *, is_serial: bool = False) -> Decimal:
    """Цена при оплате наличными = базовая из каталога/1С (для любого типа)."""
    return quantize_money(base)


def non_cash_price(base: Decimal | int | str, *, is_serial: bool = False) -> Decimal:
    """
    Безнал: серийный → base × 1.20; несерийный → base без наценки.
    """
    if not is_serial:
        return quantize_money(base)
    return quantize_money(Decimal(base) * NON_CASH_MARKUP)


def is_cash_payment(payment_type: str | None) -> bool:
    return (payment_type or "") in CASH_PAYMENT_TYPES


def is_non_cash_payment(payment_type: str | None) -> bool:
    return (payment_type or "") in NON_CASH_PAYMENT_TYPES


def unit_price_for_payment(
    base: Decimal | int | str,
    payment_type: str | None,
    *,
    is_serial: bool = False,
) -> Decimal:
    """
    Применённая цена единицы для выбранного способа оплаты.

    Всегда считается от base (каталог), без повторного наложения наценки.
    Несерийный товар: цена одинакова для любого payment_type.
    Неизвестный payment_type у серийного трактуем как безналичный (безопаснее).
    """
    if not is_serial:
        return cash_price(base, is_serial=False)
    if is_cash_payment(payment_type):
        return cash_price(base, is_serial=True)
    return non_cash_price(base, is_serial=True)
