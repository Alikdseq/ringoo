"""
Отправка заказов в 1С (POST SiteOrders/orders и /cancel) по инструкции
«Ringoo. Регистрация и передача заказов в 1С».

- Онлайн-оплата: один запрос с paid=true только после подтверждённой оплаты.
- Оплата в магазине: paid=false при оформлении; после оплаты на кассе не отправляем.
- Технический повтор — сохранённый JSON (onec_payload_snapshot) без изменений.
- Отмена — исходные orderId и paid из снимка.
- posted=false — нормальный успешный ответ (документ не проведён).
HTTP к 1С выполняется вне DB-транзакций.
Отправка, повторы и восстановление — через журнал операций (operations.py).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .client import OneCClient, OneCClientError, is_onec_uuid
from .url_utils import OneCBaseUrlError, normalize_onec_base_url

logger = logging.getLogger(__name__)

MOSCOW_TZ = ZoneInfo("Europe/Moscow")

# Таблица ошибок инструкции: 500, 502–504 — ограниченный повтор с задержкой.
_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})

DOCUMENT_TYPE_SALE = "РеализацияТоваровУслуг"
DOCUMENT_TYPE_CUSTOMER_ORDER = "ЗаказКлиента"

ORDER_KEYS = (
    "orderId",
    "orderNumber",
    "orderDate",
    "warehouseId",
    "ClientId",
    "paid",
    "items",
    "reserveAllocations",
)
ITEM_KEYS = (
    "orderItemId",
    "productCode",
    "quantity",
    "amount",
    "seriesId",
    "sourceWarehouseId",
)
ALLOCATION_KEYS = (
    "orderItemIds",
    "productCode",
    "reservedQuantity",
    "seriesId",
    "sourceWarehouseId",
)
MAX_ITEMS = 500
MAX_ID_LEN = 100
MAX_PRODUCT_CODE_LEN = 50
MAX_QUANTITY = Decimal("999999")
MAX_AMOUNT = Decimal("999999999")
_ORDER_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+03:00$")
_PHONE_IN_TEXT_RE = re.compile(r"(?<!\d)(?:\+?7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")


class OneCOrderSyncError(Exception):
    """Ошибка синхронизации заказа с 1С (для задач / логов)."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        code: str = "",
    ):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.code = code


class OneCOrderSyncBlocked(OneCOrderSyncError):
    """Блокер конфигурации или данных (склад, ClientId, коды товаров, распределение)."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False, code="blocked")


def order_sync_enabled() -> bool:
    return bool(getattr(settings, "ONE_C_ORDER_SYNC_ENABLED", False) and getattr(settings, "ONE_C_API_ENABLED", False))


def assert_onec_base_url_configured() -> str:
    """
    Проверка URL без сети: публикация /razrab/hs и транспорт OneCClient._require_https()
    (https:// или доверенный http-origin внутри VPN).
    """
    try:
        url = normalize_onec_base_url(getattr(settings, "ONE_C_API_BASE_URL", None) or "")
    except OneCBaseUrlError as exc:
        raise OneCOrderSyncBlocked(str(exc)) from exc
    try:
        OneCClient(base_url=url, enabled=False, username="", password="")._require_https()
    except OneCClientError as exc:
        raise OneCOrderSyncBlocked(str(exc)) from exc
    return url


def classify_onec_error(exc: OneCClientError) -> tuple[str, bool]:
    """(код, допустим ли автоповтор) по таблице ошибок инструкции 1С."""
    status = exc.status_code
    if status is None:
        return "timeout_or_network", True
    if status in _TRANSIENT_STATUS:
        return f"http_{status}", True
    if 200 <= status < 300:
        return "bad_response", False
    return f"http_{status}", False


def _contains_pii(text: str, *, names: tuple[str, ...] = (), phone: str = "") -> bool:
    if _PHONE_IN_TEXT_RE.search(text):
        return True
    low = text.lower()
    for name in names:
        for part in str(name or "").lower().split():
            if len(part) >= 3 and part.isalpha() and part in low:
                return True
    phone_digits = re.sub(r"\D", "", phone or "")
    if len(phone_digits) >= 10 and phone_digits[-10:] in re.sub(r"\D", "", text):
        return True
    return False


def safe_onec_error_text(exc: OneCClientError, *, names: tuple[str, ...] = (), phone: str = "") -> str:
    """Код + публичное сообщение + текст "error" 1С без персональных данных."""
    code, _ = classify_onec_error(exc)
    detail = " ".join(str(getattr(exc, "onec_error", "") or "").split())[:300]
    if detail and _contains_pii(detail, names=names, phone=phone):
        detail = "[текст ошибки 1С скрыт: содержит персональные данные]"
    base = f"{code}: {exc}"
    return (f"{base} — {detail}" if detail else base)[:512]


def resolve_warehouse_id(order) -> str:
    """warehouseId = UUID магазина выдачи (Store.onec_warehouse_id), один на документ."""
    store = order.store
    if store is None:
        raise OneCOrderSyncBlocked("Для синхронизации с 1С нужен выбранный магазин заказа")
    wid = (store.onec_warehouse_id or "").strip()
    if not wid:
        raise OneCOrderSyncBlocked(f"У магазина {store.slug!r} не задан onec_warehouse_id")
    if not is_onec_uuid(wid):
        raise OneCOrderSyncBlocked(f"onec_warehouse_id магазина {store.slug!r} не является UUID")
    return wid


def format_onec_order_date(value) -> str:
    """YYYY-MM-DDTHH:mm:ss+03:00 по Москве, без миллисекунд."""
    if timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    result = value.astimezone(MOSCOW_TZ).replace(microsecond=0).isoformat(timespec="seconds")
    if not _ORDER_DATE_RE.match(result):
        raise OneCOrderSyncBlocked(f"orderDate не в формате 1С: {result}")
    return result


def _to_decimal(value: Any, what: str) -> Decimal:
    if isinstance(value, bool):
        raise OneCOrderSyncBlocked(f"{what}: ожидалось число")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise OneCOrderSyncBlocked(f"{what}: ожидалось число") from exc
    if not number.is_finite():
        raise OneCOrderSyncBlocked(f"{what}: ожидалось конечное число")
    return number


def _decimal_places(number: Decimal) -> int:
    exponent = number.normalize().as_tuple().exponent
    return max(0, -int(exponent))


def _json_number(number: Decimal) -> int | float:
    """
    Число JSON без кавычек. Значения ограничены контрактом (≤ 999999999.99),
    поэтому float сериализуется кратчайшим точным представлением без потерь.
    """
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def _order_items_queryset(order):
    return order.items.select_related("color", "product", "source_store").order_by("created_at", "pk")


def _resolve_item_product_code(item) -> str:
    """
    productCode — атрибут code выгрузки 1С, снимок строки на момент заказа
    (код, по которому зарезервированы остаток и серия). Код цвета не подставляется.
    """
    code = (item.onec_product_code or "").strip()
    if not code and item.product_id:
        code = (getattr(item.product, "onec_code", None) or "").strip()
    if not code:
        raise OneCOrderSyncBlocked(f"У позиции «{item.product_title}» нет кода номенклатуры 1С")
    color = getattr(item, "color", None)
    if color is not None and (getattr(color, "mapping_status", "") or "") == "matched":
        color_code = (getattr(color, "onec_code", None) or "").strip()
        if color_code and color_code != code:
            raise OneCOrderSyncBlocked(
                f"Позиция «{item.product_title}»: код 1С цвета ({color_code}) не совпадает с кодом "
                f"номенклатуры строки ({code}); остаток и серия зарезервированы по коду строки — "
                "нужна сверка сопоставления цвета"
            )
    return code


def _source_warehouse_for_item(item) -> str:
    """sourceWarehouseId — фактический склад резерва строки; без догадок и подстановок."""
    source = getattr(item, "source_store", None)
    if source is None:
        raise OneCOrderSyncBlocked(f"У позиции «{item.product_title}» не указан склад-источник резерва")
    wid = (source.onec_warehouse_id or "").strip()
    if not is_onec_uuid(wid):
        raise OneCOrderSyncBlocked(f"У склада-источника {source.slug!r} нет корректного onec_warehouse_id (UUID)")
    return wid


def build_order_items_payload(order) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in _order_items_queryset(order):
        series = (item.onec_series_id or "").strip()
        items.append(
            {
                "orderItemId": str(item.pk),
                "productCode": _resolve_item_product_code(item),
                "quantity": _json_number(_to_decimal(item.quantity, f"quantity «{item.product_title}»")),
                "amount": _json_number(_to_decimal(item.item_total, f"amount «{item.product_title}»")),
                "seriesId": series or None,
                "sourceWarehouseId": _source_warehouse_for_item(item),
            }
        )
    if not items:
        raise OneCOrderSyncBlocked("В заказе нет позиций для 1С")
    return items


def build_reserve_allocations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    План сборки: группы строк с одинаковыми productCode, seriesId и sourceWarehouseId.
    Каждая строка items входит ровно в одну группу; reservedQuantity — сумма quantity.
    """
    groups: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    totals: dict[tuple[Any, Any, Any], Decimal] = {}
    for row in items:
        key = (row["productCode"], row["seriesId"], row["sourceWarehouseId"])
        if key not in groups:
            groups[key] = {
                "orderItemIds": [],
                "productCode": row["productCode"],
                "reservedQuantity": 0,
                "seriesId": row["seriesId"],
                "sourceWarehouseId": row["sourceWarehouseId"],
            }
            totals[key] = Decimal("0")
        groups[key]["orderItemIds"].append(row["orderItemId"])
        totals[key] += _to_decimal(row["quantity"], "quantity")
    for key, group in groups.items():
        group["reservedQuantity"] = _json_number(totals[key])
    return list(groups.values())


def _check_str(value: Any, what: str, *, max_len: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OneCOrderSyncBlocked(f"{what}: нужна непустая строка")
    if len(value) > max_len:
        raise OneCOrderSyncBlocked(f"{what}: длиннее {max_len} символов")
    return value


def _check_uuid(value: Any, what: str) -> None:
    if not is_onec_uuid(value):
        raise OneCOrderSyncBlocked(f"{what}: нужен UUID")


def _check_series(value: Any, what: str) -> None:
    if value is not None:
        _check_uuid(value, what)


def _check_quantity(value: Any, what: str) -> Decimal:
    number = _to_decimal(value, what)
    if number <= 0 or number > MAX_QUANTITY or _decimal_places(number) > 3:
        raise OneCOrderSyncBlocked(f"{what}: допустимо больше 0, не больше 999999, до 3 знаков после точки")
    return number


def validate_reserve_allocations_payload(payload: dict[str, Any]) -> None:
    """Строки items и группы reserveAllocations — до HTTP-запроса; нарушение блокирует отправку."""
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise OneCOrderSyncBlocked("items: нужен непустой массив")
    if len(items) > MAX_ITEMS:
        raise OneCOrderSyncBlocked(f"items: не больше {MAX_ITEMS} строк")

    rows: dict[str, dict[str, Any]] = {}
    for row in items:
        if not isinstance(row, dict) or set(row.keys()) != set(ITEM_KEYS):
            raise OneCOrderSyncBlocked(f"items: строка должна содержать ровно поля {', '.join(ITEM_KEYS)}")
        item_id = _check_str(row["orderItemId"], "orderItemId", max_len=MAX_ID_LEN)
        if item_id in rows:
            raise OneCOrderSyncBlocked(f"orderItemId {item_id} повторяется в items")
        _check_str(
            row["productCode"],
            f"productCode строки {item_id}",
            max_len=MAX_PRODUCT_CODE_LEN,
        )
        quantity = _check_quantity(row["quantity"], f"quantity строки {item_id}")
        amount = _to_decimal(row["amount"], f"amount строки {item_id}")
        if amount < 0 or amount > MAX_AMOUNT or _decimal_places(amount) > 2:
            raise OneCOrderSyncBlocked(f"amount строки {item_id}: от 0 до 999999999, до 2 знаков после точки")
        _check_series(row["seriesId"], f"seriesId строки {item_id}")
        if row["seriesId"] is not None and quantity != 1:
            raise OneCOrderSyncBlocked(f"Строка {item_id} с серией (IMEI) должна иметь quantity=1")
        _check_uuid(row["sourceWarehouseId"], f"sourceWarehouseId строки {item_id}")
        rows[item_id] = row

    allocations = payload.get("reserveAllocations")
    if not isinstance(allocations, list) or not allocations:
        raise OneCOrderSyncBlocked("reserveAllocations: нужен непустой массив")
    covered: set[str] = set()
    for group in allocations:
        if not isinstance(group, dict) or set(group.keys()) != set(ALLOCATION_KEYS):
            raise OneCOrderSyncBlocked(
                f"reserveAllocations: группа должна содержать ровно поля {', '.join(ALLOCATION_KEYS)}"
            )
        ids = group["orderItemIds"]
        if not isinstance(ids, list) or not ids:
            raise OneCOrderSyncBlocked("reserveAllocations: orderItemIds должен быть непустым массивом")
        reserved = _check_quantity(group["reservedQuantity"], "reservedQuantity")
        total = Decimal("0")
        for item_id in ids:
            if item_id not in rows:
                raise OneCOrderSyncBlocked(f"reserveAllocations: строки {item_id!r} нет в items")
            if item_id in covered:
                raise OneCOrderSyncBlocked(f"reserveAllocations: строка {item_id} включена больше одного раза")
            covered.add(item_id)
            row = rows[item_id]
            for key in ("productCode", "seriesId", "sourceWarehouseId"):
                if group[key] != row[key]:
                    raise OneCOrderSyncBlocked(f"reserveAllocations: {key} группы не совпадает со строкой {item_id}")
            total += _to_decimal(row["quantity"], "quantity")
        if reserved != total:
            raise OneCOrderSyncBlocked(
                f"reserveAllocations: reservedQuantity ({reserved}) ≠ сумме quantity строк ({total})"
            )
    missing = [item_id for item_id in rows if item_id not in covered]
    if missing:
        raise OneCOrderSyncBlocked(f"Не все строки items включены в reserveAllocations: {', '.join(missing)}")


def validate_order_payload(payload: dict[str, Any]) -> None:
    """Полный состав и типы JSON SiteOrders/orders по инструкции 1С."""
    if not isinstance(payload, dict) or set(payload.keys()) != set(ORDER_KEYS):
        raise OneCOrderSyncBlocked(f"Заказ должен содержать ровно поля {', '.join(ORDER_KEYS)}")
    _check_str(payload["orderId"], "orderId", max_len=MAX_ID_LEN)
    _check_str(payload["orderNumber"], "orderNumber", max_len=MAX_ID_LEN)
    if not isinstance(payload["orderDate"], str) or not _ORDER_DATE_RE.match(payload["orderDate"]):
        raise OneCOrderSyncBlocked("orderDate: строго YYYY-MM-DDTHH:mm:ss+03:00")
    _check_uuid(payload["warehouseId"], "warehouseId")
    _check_uuid(payload["ClientId"], "ClientId")
    if not isinstance(payload["paid"], bool):
        raise OneCOrderSyncBlocked("paid: нужен boolean")
    validate_reserve_allocations_payload(payload)


def build_order_payload(order, *, paid: bool, client_id: str, warehouse_id: str) -> dict[str, Any]:
    items = build_order_items_payload(order)
    payload: dict[str, Any] = {
        "orderId": str(order.pk),
        "orderNumber": str(order.order_number),
        "orderDate": format_onec_order_date(order.created_at),
        "warehouseId": warehouse_id,
        "ClientId": client_id,
        "paid": bool(paid),
        "items": items,
        "reserveAllocations": build_reserve_allocations(items),
    }
    validate_order_payload(payload)
    return payload


def original_paid_for_order(order) -> bool | None:
    """
    Значение paid, с которым документ создан в 1С (для отмены и повторов).
    Снимок v2 хранит paid. Снимок до v2 (без paid): известен только случай,
    когда в 1С принят лишь paid=false (ЗаказКлиента); иначе — None (ручная сверка).
    """
    snap = order.onec_payload_snapshot or {}
    paid = snap.get("paid")
    if isinstance(paid, bool):
        return paid
    if snap and order.onec_order_document_id and order.onec_document_id == order.onec_order_document_id:
        return False
    return None


def _save_order_fields(order, **fields) -> None:
    fields["updated_at"] = timezone.now()
    for key, value in fields.items():
        setattr(order, key, value)
    order.save(update_fields=[*fields.keys()])


INTERNAL_WAREHOUSE_SLUG = "tech-sklad"


class InsufficientStockAtStore(Exception):
    """Недостаточно остатка в выбранном магазине."""


def _available_row(row) -> int:
    return max(0, int(row.quantity) - int(row.reserved_quantity))


def _plan_take_at_store(*, product_id, store_id, quantity: int) -> tuple[list[str], int]:
    """
    Планирует снятие quantity со склада (без резерва).
    Возвращает (series_ids_qty1, blank_qty). Недостающее не добивает — caller решает.
    """
    from apps.stores.models import Stock

    if quantity <= 0:
        return [], 0
    rows = list(
        Stock.objects.select_for_update()
        .filter(product_id=product_id, store_id=store_id)
        .order_by("onec_series_id", "pk")
    )
    serial_with_stock = [r for r in rows if (r.onec_series_id or "").strip() and _available_row(r) > 0]
    blank_available = sum(_available_row(r) for r in rows if not (r.onec_series_id or "").strip())

    remaining = int(quantity)
    picked_serials: list[str] = []
    for row in serial_with_stock:
        if remaining <= 0:
            break
        take = min(_available_row(row), remaining)
        for _ in range(take):
            picked_serials.append(row.onec_series_id)
        remaining -= take

    blank_need = min(remaining, blank_available)
    return picked_serials, blank_need


def _reserve_planned(
    *,
    product,
    price: Decimal,
    store_id,
    serials: list[str],
    blank_qty: int,
    source: str,
) -> list[dict[str, Any]]:
    from apps.stores import stock_ops

    code = (getattr(product, "onec_code", None) or "").strip()
    lines: list[dict[str, Any]] = []
    for sid in serials:
        key = _checkout_reserve_key()
        if not stock_ops.reserve_at_store(
            product.pk,
            store_id,
            1,
            series_id=sid,
            idempotency_key=key,
            reason=CHECKOUT_RESERVE_REASON,
            source=source,
        ):
            raise InsufficientStockAtStore()
        lines.append(
            {
                "quantity": 1,
                "price": price,
                "item_total": price,
                "onec_product_code": code,
                "onec_series_id": sid,
                "source_store_id": store_id,
                "reserve_key": key,
            }
        )
    if blank_qty > 0:
        key = _checkout_reserve_key()
        if not stock_ops.reserve_at_store(
            product.pk,
            store_id,
            blank_qty,
            idempotency_key=key,
            reason=CHECKOUT_RESERVE_REASON,
            source=source,
        ):
            raise InsufficientStockAtStore()
        lines.append(
            {
                "quantity": blank_qty,
                "price": price,
                "item_total": price * blank_qty,
                "onec_product_code": code,
                "onec_series_id": "",
                "source_store_id": store_id,
                "reserve_key": key,
            }
        )
    return lines


CHECKOUT_RESERVE_REASON = "checkout_reserve"


def _checkout_reserve_key() -> str:
    return f"reserve:checkout:{uuid.uuid4().hex}"


def link_checkout_reservation(order, item, reserve_key: str) -> None:
    """Привязать резерв оформления (StockMovement) к заказу и позиции, для которой он сделан."""
    from apps.stores.models import StockMovement

    if not reserve_key:
        return
    StockMovement.objects.filter(
        idempotency_key=reserve_key,
        operation=StockMovement.OP_RESERVE,
        order_item__isnull=True,
    ).update(order=order, order_item=item)


def plan_and_reserve_at_store(
    *,
    product,
    quantity: int,
    price: Decimal,
    store_id,
) -> list[dict[str, Any]]:
    """
    Планирует строки заказа и атомарно резервирует остаток ТОЛЬКО в store_id.
    Серийные единицы с available>0 — отдельные строки quantity=1 с seriesId.
    Нулевые серийные строки не блокируют безсерийный остаток (ONEC-009).
    Недостающее после серий берётся из blank-series.
    Не ищет товар в других магазинах.
    """
    if quantity <= 0:
        return []

    serials, blank_need = _plan_take_at_store(
        product_id=product.pk, store_id=store_id, quantity=int(quantity)
    )
    taken = len(serials) + blank_need
    if taken < int(quantity):
        raise InsufficientStockAtStore()

    lines = _reserve_planned(
        product=product,
        price=price,
        store_id=store_id,
        serials=serials,
        blank_qty=blank_need,
        source="plan_and_reserve_at_store",
    )
    if not lines:
        raise InsufficientStockAtStore()
    return lines


def _pickup_source_stores(pickup_store, *, lock: bool) -> list:
    """
    Активные источники резерва для точки выдачи в порядке pickup_source_priority.json
    (сама точка выдачи не входит). Неизвестные и неактивные slug пропускаются.

    lock=True блокирует строки Store точки выдачи и всех источников одним запросом
    в порядке pk до работы со Stock: очереди разных точек обходят магазины в разном
    порядке, и поштучная блокировка по очереди давала бы взаимные дедлоки.
    """
    from apps.stores.models import Store
    from apps.stores.pickup_priority import pickup_source_slugs

    pickup_id = pickup_store.pk if hasattr(pickup_store, "pk") else pickup_store
    pickup_slug = getattr(pickup_store, "slug", "") or ""
    slugs = [s for s in pickup_source_slugs(pickup_slug) if s != pickup_slug]

    qs = Store.objects.filter(Q(pk=pickup_id) | Q(slug__in=slugs, is_active=True))
    if lock:
        # FOR NO KEY UPDATE: сериализует покупателей, но не блокирует отложенные проверки FK
        # (INSERT StockMovement → store) у параллельной отмены — иначе дедлок на COMMIT в PostgreSQL.
        qs = qs.select_for_update(no_key=True)
    by_slug = {store.slug: store for store in qs.order_by("pk")}

    sources = []
    skipped = []
    for slug in slugs:
        store = by_slug.get(slug)
        if store is None or store.pk == pickup_id:
            skipped.append(slug)
            continue
        sources.append(store)
    if skipped:
        logger.warning(
            "pickup_priority result=sources_skipped pickup=%s skipped=%s reason=missing_or_inactive",
            pickup_slug,
            ",".join(skipped),
        )
    return sources


def plan_and_reserve_for_pickup(
    *,
    product,
    quantity: int,
    price: Decimal,
    pickup_store,
) -> tuple[list[dict[str, Any]], bool]:
    """
    Самовывоз: точка выдачи = pickup_store, источники резерва могут отличаться.

    Порядок источников: локальный остаток pickup_store, затем точки строго в порядке
    pickup_source_priority.json (tech-sklad — на своей позиции в общей очереди).
    С каждого источника берётся min(доступно, осталось); один товар может собираться
    из нескольких источников. Нехватка → InsufficientStockAtStore, откат — транзакцией caller.

    Возвращает (lines, needs_transfer); lines содержат source_store_id.
    """
    if quantity <= 0:
        return [], False

    pickup_id = pickup_store.pk if hasattr(pickup_store, "pk") else pickup_store
    sources = _pickup_source_stores(pickup_store, lock=True)

    remaining = int(quantity)
    needs_transfer = False
    lines: list[dict[str, Any]] = []
    for store_id in [pickup_id, *(s.pk for s in sources)]:
        if remaining <= 0:
            break
        serials, blank = _plan_take_at_store(
            product_id=product.pk, store_id=store_id, quantity=remaining
        )
        taken = len(serials) + blank
        if taken <= 0:
            continue
        lines.extend(
            _reserve_planned(
                product=product,
                price=price,
                store_id=store_id,
                serials=serials,
                blank_qty=blank,
                source="plan_and_reserve_for_pickup",
            )
        )
        remaining -= taken
        if store_id != pickup_id:
            needs_transfer = True

    if remaining > 0 or not lines:
        raise InsufficientStockAtStore()
    return lines, needs_transfer


def can_fulfill_pickup_quantity(
    *,
    product_id,
    quantity: int,
    pickup_store,
) -> bool:
    """
    Проверка без резерва: можно ли обеспечить quantity для точки выдачи
    по тем же правилам, что plan_and_reserve_for_pickup.
    """
    from apps.stores.models import Stock

    need = int(quantity)
    if need <= 0:
        return True

    pickup_id = pickup_store.pk if hasattr(pickup_store, "pk") else pickup_store
    available = Stock.available_quantity_at_store(product_id, pickup_id)
    for source in _pickup_source_stores(pickup_store, lock=False):
        if available >= need:
            return True
        available += Stock.available_quantity_at_store(product_id, source.pk)
    return available >= need


def _item_source_store_id(order, item):
    return getattr(item, "source_store_id", None) or order.store_id


def _items_in_lock_order(order) -> list:
    """Позиции в едином порядке блокировки строк Stock — без взаимных дедлоков заказов."""
    return sorted(
        (item for item in order.items.all() if item.product_id),
        key=lambda it: (
            str(it.product_id),
            str(_item_source_store_id(order, it) or ""),
            (it.onec_series_id or "").strip(),
            str(it.pk),
        ),
    )


def _revive_attempts(order, item) -> list:
    """Попытки повторного резерва позиции (поздняя оплата), по порядку."""
    from apps.stores.models import StockMovement

    return list(
        StockMovement.objects.filter(
            operation=StockMovement.OP_RESERVE,
            idempotency_key__startswith=f"reserve:order:{order.pk}:item:{item.pk}:revive",
        ).order_by("created_at", "pk")
    )


def _revive_suffix(cycle: int) -> str:
    return ":revive" if cycle == 1 else f":revive{cycle}"


def release_order_item_reservations(order, *, reason: str = "order_release") -> None:
    """
    Снимает резерв позиций на складе-источнике (source_store, fallback: магазин заказа).

    Ключ снятия привязан к циклу резерва: резерв оформления снимается по
    release:order:{order}:item:{item}, повторный резерв поздней оплаты N — по тому же
    ключу с суффиксом :revive / :reviveN. Любая запись с ключом (даже неуспешная)
    делает повтор no-op: повторное снятие забрало бы резерв другого заказа.
    Не списывает quantity — это делает deduct_order_items_at_source при выдаче.
    """
    from apps.stores import stock_ops
    from apps.stores.models import StockMovement

    for item in _items_in_lock_order(order):
        store_id = _item_source_store_id(order, item)
        if not store_id:
            continue
        key = f"release:order:{order.pk}:item:{item.pk}"
        attempts = _revive_attempts(order, item)
        if attempts:
            if not attempts[-1].success:
                continue
            key += _revive_suffix(len(attempts))
        if StockMovement.objects.filter(idempotency_key=key).exists():
            continue
        stock_ops.release_at_store(
            item.product_id,
            store_id,
            int(item.quantity),
            series_id=(item.onec_series_id or "").strip(),
            idempotency_key=key,
            order_id=order.pk,
            order_item_id=item.pk,
            reason=(reason or "order_release")[:255],
            source="release_order_item_reservations",
        )


def reserve_order_item_reservations(order) -> bool:
    """
    Повторный резерв по уже сохранённым позициям (late payment revive). INT-009.
    Каждый цикл — свой ключ, чтобы следующее снятие нашло именно этот резерв.
    """
    from apps.stores import stock_ops

    for item in _items_in_lock_order(order):
        store_id = _item_source_store_id(order, item)
        if not store_id:
            return False
        cycle = len(_revive_attempts(order, item)) + 1
        ok = stock_ops.reserve_at_store(
            item.product_id,
            store_id,
            int(item.quantity),
            series_id=(item.onec_series_id or "").strip(),
            idempotency_key=f"reserve:order:{order.pk}:item:{item.pk}{_revive_suffix(cycle)}",
            order_id=order.pk,
            order_item_id=item.pk,
            reason="late_payment_revive",
            source="reserve_order_item_reservations",
        )
        if not ok:
            return False
    return True


def deduct_order_items_at_source(order, *, reason: str = "order_completed_deduction") -> None:
    """
    Выдача заказа: списать quantity каждой позиции на её складе-источнике.

    Склад выдачи не подставляется: 1С списывает товар там, где он был зарезервирован,
    перемещений в учёте нет. Ключ deduct:order:{order}:item:{item} — одно списание
    за жизнь позиции при любом числе повторов события.
    """
    from apps.stores import stock_ops

    for item in _items_in_lock_order(order):
        store_id = _item_source_store_id(order, item)
        if not store_id:
            logger.error("deduct result=no_source_store order=%s item=%s", order.pk, item.pk)
            continue
        ok = stock_ops.deduct_at_store(
            item.product_id,
            store_id,
            int(item.quantity),
            series_id=(item.onec_series_id or "").strip(),
            idempotency_key=f"deduct:order:{order.pk}:item:{item.pk}",
            order_id=order.pk,
            order_item_id=item.pk,
            reason=(reason or "order_completed_deduction")[:255],
            source="deduct_order_items_at_source",
        )
        if not ok:
            logger.warning(
                "deduct result=short order=%s item=%s store=%s qty=%s",
                order.order_number,
                item.pk,
                store_id,
                item.quantity,
            )


def restock_order_items_at_source(order, *, reason: str = "completed_order_cancel_restock") -> None:
    """
    Отмена выданного заказа: вернуть на склад то, что фактически списала выдача.

    Склад, серия и количество берутся из успешного списания позиции
    (deduct:order:{order}:item:{item}), а не из заказа: без списания возвращать нечего,
    при нехватке на выдаче возвращается только реально снятое. Резерв не создаётся.
    Ключ restock:order:{order}:item:{item} — один возврат за жизнь позиции.
    """
    from apps.stores import stock_ops
    from apps.stores.models import StockMovement

    for item in _items_in_lock_order(order):
        deduction = StockMovement.objects.filter(
            idempotency_key=f"deduct:order:{order.pk}:item:{item.pk}",
            operation=StockMovement.OP_DEDUCTION,
            success=True,
        ).first()
        if deduction is None:
            logger.warning("restock result=no_deduction order=%s item=%s", order.order_number, item.pk)
            continue
        taken = int(deduction.stock_quantity_before or 0) - int(deduction.stock_quantity_after or 0)
        if taken < 1:
            continue
        stock_ops.restock_at_store(
            deduction.product_id,
            deduction.store_id,
            taken,
            series_id=deduction.onec_series_id or "",
            idempotency_key=f"{stock_ops.ORDER_RESTOCK_KEY_PREFIX}{order.pk}:item:{item.pk}",
            order_id=order.pk,
            order_item_id=item.pk,
            reason=(reason or "completed_order_cancel_restock")[:255],
            source="restock_order_items_at_source",
        )


def _link_legacy_checkout_reserve(order, item, store_id) -> None:
    """
    Заказы до привязки резервов: найти резерв оформления этой позиции по точному
    совпадению (товар, склад, серия, количество, время оформления) и закрепить за ней.
    Резерв, уже закреплённый за другой позицией, не берётся.
    """
    from apps.stores.models import StockMovement

    created = order.created_at
    if created is None:
        return
    candidates = (
        StockMovement.objects.filter(
            operation=StockMovement.OP_RESERVE,
            success=True,
            reason=CHECKOUT_RESERVE_REASON,
            order_item__isnull=True,
            product_id=item.product_id,
            store_id=store_id,
            onec_series_id=(item.onec_series_id or "").strip(),
            quantity=int(item.quantity),
            created_at__gte=created - timedelta(seconds=1),
            created_at__lte=created + timedelta(minutes=5),
        )
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)
    )
    for pk in candidates[:5]:
        if StockMovement.objects.filter(pk=pk, order_item__isnull=True).update(order=order, order_item=item):
            logger.info("reserve_link result=legacy_linked order=%s item=%s movement=%s", order.pk, item.pk, pk)
            return


def order_reserve_problems(order) -> list[str]:
    """
    Проверка, что резерв держит именно этот заказ: по каждой позиции на её складе-источнике
    сумма резервов позиции минус снятия по журналу StockMovement покрывает количество,
    и строка Stock удерживает не меньше, чем нужно заказу. Резервы других заказов не учитываются.
    Пустой список — всё сходится.
    """
    from apps.stores.models import Stock, StockMovement

    problems: list[str] = []
    need_by_row: dict[tuple, int] = {}
    for item in _items_in_lock_order(order):
        store_id = _item_source_store_id(order, item)
        series = (item.onec_series_id or "").strip()
        label = f"{item.product_title or item.product_id} (позиция {item.pk})"
        if not store_id:
            problems.append(f"{label}: не указан склад-источник")
            continue
        own = StockMovement.objects.filter(
            order_item=item,
            success=True,
            product_id=item.product_id,
            store_id=store_id,
            onec_series_id=series,
        )
        if not own.filter(operation=StockMovement.OP_RESERVE, reason=CHECKOUT_RESERVE_REASON).exists():
            _link_legacy_checkout_reserve(order, item, store_id)
        reserved = sum(own.filter(operation=StockMovement.OP_RESERVE).values_list("quantity", flat=True))
        released = sum(own.filter(operation=StockMovement.OP_RELEASE).values_list("quantity", flat=True))
        net = int(reserved) - int(released)
        if net < int(item.quantity):
            problems.append(f"{label}: резерв заказа {max(net, 0)} из {item.quantity} на складе-источнике")
            continue
        row_key = (item.product_id, store_id, series)
        need_by_row[row_key] = need_by_row.get(row_key, 0) + int(item.quantity)

    for (product_id, store_id, series), need in need_by_row.items():
        row = Stock.objects.filter(product_id=product_id, store_id=store_id, onec_series_id=series).first()
        held = int(row.reserved_quantity) if row else 0
        if held < need:
            problems.append(f"товар {product_id} на складе {store_id}: в резерве {held}, заказу нужно {need}")
    return problems


def allocate_series_for_quantity(
    product_id,
    quantity: int,
    *,
    preferred_store_id=None,
) -> list[str]:
    """
    Подбор seriesId только в указанном магазине (без других точек).
    preferred_store_id обязателен для серийной логики заказа.
    """
    from apps.stores.models import Stock

    if quantity <= 0 or not preferred_store_id:
        return []
    rows = list(
        Stock.objects.filter(
            product_id=product_id,
            store_id=preferred_store_id,
        )
        .exclude(onec_series_id="")
        .order_by("pk")
    )
    picked: list[str] = []
    for row in rows:
        if len(picked) >= quantity:
            break
        available = int(row.quantity) - int(row.reserved_quantity)
        take = min(max(0, available), quantity - len(picked))
        for _ in range(take):
            picked.append(row.onec_series_id)
    return picked


def plan_order_item_lines(
    *,
    product,
    quantity: int,
    price: Decimal,
    preferred_store_id=None,
) -> list[dict[str, Any]]:
    """
    Планирование строк без резерва (для тестов/превью).
    Резерв при оформлении — через plan_and_reserve_at_store.
    """
    code = (getattr(product, "onec_code", None) or "").strip()
    series_ids = allocate_series_for_quantity(product.pk, quantity, preferred_store_id=preferred_store_id)
    if series_ids and len(series_ids) == quantity:
        return [
            {
                "quantity": 1,
                "price": price,
                "item_total": price,
                "onec_product_code": code,
                "onec_series_id": sid,
            }
            for sid in series_ids
        ]
    return [
        {
            "quantity": quantity,
            "price": price,
            "item_total": price * quantity,
            "onec_product_code": code,
            "onec_series_id": "",
        }
    ]


def _skip(order, reason: str, *, ok: bool = False, **extra: Any) -> dict[str, Any]:
    return {
        "skip": True,
        "result": {"ok": ok, "skipped": True, "reason": reason, "order_id": str(order.pk), **extra},
    }


def _mark_review(order, code: str, message: str) -> None:
    from apps.orders.models import Order

    _save_order_fields(
        order,
        onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW,
        onec_last_error=f"{code}: {message}"[:512],
        onec_sync_claim="",
    )


def _send_moment_problem(order, paid: bool) -> str:
    """
    Первая отправка: online — только paid=true после подтверждённой оплаты;
    оплата в магазине — только paid=false (после кассы повторно не отправляем).
    """
    from apps.orders.models import Order

    if order.payment_type == Order.PAYMENT_ONLINE:
        if not paid:
            return "online_awaiting_payment"
        if order.payment_status != Order.PAYMENT_STATUS_PAID:
            return "online_payment_not_confirmed"
        return ""
    if paid:
        return "in_store_paid_not_sent"
    return ""


def _create_response_problem(order, payload: dict[str, Any], result: dict[str, Any]) -> str:
    """Пусто — ответ создания подтверждён; иначе код и причина для ручной сверки."""
    if result.get("orderId") != payload["orderId"]:
        return "order_id_mismatch: orderId в ответе 1С не совпадает с отправленным"
    doc_id = result.get("documentId")
    if not is_onec_uuid(doc_id):
        return "bad_document_id: в ответе 1С нет корректного documentId — требуется сверка"
    expected = DOCUMENT_TYPE_SALE if payload["paid"] else DOCUMENT_TYPE_CUSTOMER_ORDER
    if result.get("documentType") != expected:
        got = str(result.get("documentType") or "")[:64]
        return f"document_type_mismatch: ожидался «{expected}», получен «{got}»"
    number = result.get("documentNumber")
    if not isinstance(number, str) or not number.strip():
        return "bad_response: в ответе 1С нет documentNumber"
    for key in ("created", "posted"):
        if not isinstance(result.get(key), bool):
            return f"bad_response: поле {key} в ответе 1С не boolean"
    if order.onec_document_id and order.onec_document_id != doc_id:
        return "document_id_mismatch: 1С вернула другой documentId для того же orderId"
    return ""


def _cancel_response_problem(result: dict[str, Any], *, order_id_1c: str, expected_document_id: str) -> str:
    if result.get("orderId") != order_id_1c:
        return "cancel_order_id_mismatch: orderId в ответе отмены не совпадает с исходным"
    if result.get("cancelled") is not True and result.get("alreadyCancelled") is not True:
        return "cancel_not_confirmed: 1С не подтвердила отмену (cancelled/alreadyCancelled ≠ true)"
    doc_id = result.get("documentId")
    if expected_document_id and doc_id is not None and doc_id != expected_document_id:
        return "cancel_document_id_mismatch: documentId в ответе отмены не совпадает с сохранённым"
    return ""


def _create_request_problem(order, paid: bool) -> dict[str, Any] | None:
    """Проверки бизнес-события до постановки операции создания (под блокировкой заказа)."""
    from apps.orders.models import OneCOperation, Order

    from .operations import create_key

    if order.is_cancelled():
        return _skip(order, "order_cancelled")["result"]
    if order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
        _mark_review(order, "cancelled_in_onec", "Документ в 1С отменён; повторное создание запрещено")
        return _skip(order, "cancelled_in_onec")["result"]
    if paid and order.payment_type == Order.PAYMENT_ONLINE and order.onec_sync_status == Order.ONEC_SYNC_SYNCED:
        _mark_review(
            order,
            "online_paid_after_unpaid_document",
            "В 1С уже принят документ с paid=false; повторная отправка с paid=true запрещена",
        )
        return _skip(order, "online_paid_after_unpaid_document")["result"]
    if order.onec_sync_status in (Order.ONEC_SYNC_SYNCED, Order.ONEC_SYNC_PAID) and order.onec_document_id:
        return _skip(order, "already_synced", ok=True, documentId=order.onec_document_id)["result"]
    has_op = OneCOperation.objects.filter(business_key=create_key(order.pk)).exists()
    if not has_op and not order.onec_payload_snapshot:
        moment = _send_moment_problem(order, paid)
        if moment:
            return _skip(order, moment)["result"]
    return None


def _outcome_or_raise(outcome: dict[str, Any]) -> dict[str, Any]:
    """Сбой HTTP → OneCOrderSyncError (как до журнала операций); повтор уже запланирован в журнале."""
    if not outcome.get("ok") and "transient" in outcome:
        raise OneCOrderSyncError(
            outcome.get("error") or outcome.get("code") or "1C error",
            retryable=bool(outcome["transient"]),
            status_code=outcome.get("http_status"),
            code=outcome.get("code", ""),
        )
    return outcome


def _with_reason(outcome: dict[str, Any], order_id) -> dict[str, Any]:
    from apps.orders.models import OneCOperation

    outcome.setdefault("order_id", str(order_id))
    if "reason" not in outcome:
        reason = outcome.get("code") or ""
        if reason == "waiting_create":
            reason = "sync_in_flight"
        outcome["reason"] = reason
    status = outcome.get("status")
    if status == OneCOperation.STATUS_SKIPPED:
        outcome["skipped"] = True
    elif status == OneCOperation.STATUS_ATTENTION:
        outcome["pending_review"] = True
        if outcome["reason"] == "closed":
            outcome["reason"] = "pending_review"
    elif status == OneCOperation.STATUS_FAILED:
        outcome["blocked"] = True
        outcome["skipped"] = True
    if outcome.get("reason") == "busy":
        outcome["reason"] = "sync_in_flight"
    return outcome


def sync_order_to_onec(
    order_id,
    *,
    paid: bool = False,
    client: OneCClient | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """
    Ставит (или находит) операцию создания заказа в журнале и выполняет одну попытку.
    Повторы и проверка неоднозначного результата — повтором сохранённого JSON
    по расписанию журнала (диспетчер Celery Beat). force — ручное решение после сверки.
    """
    from apps.orders.models import OneCOperation, Order

    from . import operations

    paid = bool(paid)
    if not order_sync_enabled() and client is None:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order_id)
            if not order.onec_payload_snapshot:
                _save_order_fields(
                    order,
                    onec_sync_status=Order.ONEC_SYNC_DISABLED,
                    onec_last_error="ONE_C_ORDER_SYNC_ENABLED/ONE_C_API_ENABLED выключены",
                )
        return {"ok": False, "skipped": True, "reason": "sync_disabled", "order_id": str(order_id)}

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        problem = _create_request_problem(order, paid)
        if problem is not None:
            return problem
        op = operations.ensure_create_operation(order, paid=paid)
    if force and op.status in (
        OneCOperation.STATUS_ATTENTION,
        OneCOperation.STATUS_REJECTED,
        OneCOperation.STATUS_FAILED,
    ):
        operations.reopen_operation(op, note="force: повтор сохранённого JSON после сверки")
    outcome = operations.process_operation(op.pk, client=client, force=force)
    return _outcome_or_raise(_with_reason(outcome, order_id))


def schedule_order_sync(order, *, paid: bool):
    """
    Outbox: операция создания фиксируется в транзакции бизнес-события (оформление,
    подтверждение оплаты); отправка — после commit, при сбое брокера — диспетчером.
    """
    from apps.orders.models import Order

    from . import operations

    if not order_sync_enabled():
        Order.objects.filter(pk=order.pk, onec_sync_status="").update(
            onec_sync_status=Order.ONEC_SYNC_DISABLED,
            onec_last_error="ONE_C_ORDER_SYNC_ENABLED/ONE_C_API_ENABLED выключены",
        )
        return None
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if _create_request_problem(locked, bool(paid)) is not None:
            return None
        op = operations.ensure_create_operation(locked, paid=bool(paid))
        if locked.onec_sync_status in ("", Order.ONEC_SYNC_DISABLED):
            _save_order_fields(locked, onec_sync_status=Order.ONEC_SYNC_PENDING, onec_last_error="")
    op_pk = op.pk
    transaction.on_commit(lambda: operations.dispatch_operation_async(op_pk))
    return op


def cancel_order_in_onec(
    order_id,
    *,
    client: OneCClient | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """
    Отмена в 1С с исходными orderId и paid. Успех — только cancelled=true или
    alreadyCancelled=true с тем же orderId; после этого заказ закрывается локально
    и снимается резерв. 409 → без автоповторов, покупателю отмена не подтверждается.
    """
    from apps.orders.models import OneCOperation, Order

    from . import operations

    order = Order.objects.get(pk=order_id)
    op = OneCOperation.objects.filter(business_key=operations.cancel_key(order.pk)).first()
    if op is None:
        if order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
            return _skip(order, "already_cancelled_in_onec", ok=True)["result"]
        if not order.is_cancelled():
            return _skip(order, "order_not_cancelled")["result"]
        if not order.onec_payload_snapshot and not OneCOperation.objects.filter(
            business_key=operations.create_key(order.pk)
        ).exists():
            return _skip(order, "never_synced", ok=True)["result"]
        if not order_sync_enabled() and client is None:
            return _skip(order, "sync_disabled")["result"]
        op = operations.ensure_cancel_operation_for_cancelled_order(order.pk)
        if op is None:
            return _skip(order, "no_document_created", ok=True)["result"]
    if force and op.status in (
        OneCOperation.STATUS_ATTENTION,
        OneCOperation.STATUS_REJECTED,
        OneCOperation.STATUS_FAILED,
    ):
        operations.reopen_operation(op, note="force: повтор отмены после сверки")
    outcome = operations.process_operation(op.pk, client=client, force=force)
    return _outcome_or_raise(_with_reason(outcome, order_id))


def _reconcile_since():
    raw = str(getattr(settings, "ONE_C_RECONCILE_SINCE", "") or "").strip()
    if not raw:
        return None
    value = parse_datetime(raw)
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, MOSCOW_TZ)
    return value


def _reconcile_paid(order) -> bool:
    from apps.orders.models import Order

    snap_paid = (order.onec_payload_snapshot or {}).get("paid")
    if isinstance(snap_paid, bool):
        return snap_paid
    return order.payment_type == Order.PAYMENT_ONLINE


def reconcile_onec_orders(*, limit: int | None = None) -> dict[str, Any]:
    """
    Сверка (Celery Beat) для заказов с created_at >= ONE_C_RECONCILE_SINCE:
    ставит в журнал операции, которые должны были появиться, но не появились
    (событие до журнала операций, потеря задачи), и локально отменённые заказы,
    документ которых мог остаться в 1С. Сама в 1С не ходит — отправляет диспетчер.
    Заказы со статусом disabled/blocked/pending_review/error не трогает.
    """
    from apps.orders.models import OneCOperation, Order

    from . import operations

    if not getattr(settings, "ONE_C_RECONCILE_ENABLED", False):
        return {"skipped": True, "reason": "reconcile_disabled"}
    if not order_sync_enabled():
        return {"skipped": True, "reason": "sync_disabled"}
    since = _reconcile_since()
    if since is None:
        return {"skipped": True, "reason": "since_not_configured"}

    batch = max(1, int(limit or getattr(settings, "ONE_C_RECONCILE_BATCH", 50) or 50))
    quiet = timezone.now() - timedelta(seconds=int(getattr(settings, "ONE_C_RECONCILE_QUIET_SECONDS", 900) or 900))
    cancelled_q = Q(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED) | Q(
        status=Order.STATUS_CANCELLED
    )
    stats = {"create_ops_created": 0, "cancel_ops_created": 0}
    with_create_op = OneCOperation.objects.filter(kind=OneCOperation.KIND_CREATE_ORDER).values("order_id")
    with_cancel_op = OneCOperation.objects.filter(kind=OneCOperation.KIND_CANCEL_ORDER).values("order_id")
    base = Order.objects.filter(created_at__gte=since)

    active = base.exclude(cancelled_q).exclude(status=Order.STATUS_CLOSED).exclude(pk__in=with_create_op)
    create_qs = active.filter(
        Q(onec_sync_status="", created_at__lte=quiet) & ~Q(payment_type=Order.PAYMENT_ONLINE)
        | Q(
            onec_sync_status="",
            payment_type=Order.PAYMENT_ONLINE,
            payment_status=Order.PAYMENT_STATUS_PAID,
            updated_at__lte=quiet,
        )
        | Q(onec_sync_status=Order.ONEC_SYNC_PENDING, updated_at__lte=quiet)
    ).order_by("created_at")[:batch]
    for order in create_qs:
        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            paid = _reconcile_paid(locked)
            if _create_request_problem(locked, paid) is not None:
                continue
            operations.ensure_create_operation(locked, paid=paid)
        stats["create_ops_created"] += 1

    cancel_ids = (
        base.filter(cancelled_q)
        .exclude(onec_payload_snapshot={})
        .exclude(pk__in=with_cancel_op)
        .filter(onec_sync_status__in=(Order.ONEC_SYNC_SYNCED, Order.ONEC_SYNC_PAID, Order.ONEC_SYNC_PENDING))
        .filter(updated_at__lte=quiet)
        .order_by("created_at")
        .values_list("pk", flat=True)[:batch]
    )
    for pk in cancel_ids:
        if operations.ensure_cancel_operation_for_cancelled_order(pk) is not None:
            stats["cancel_ops_created"] += 1
    return stats


def push_order_to_onec(order: Any, *, client: Any = None) -> dict[str, Any]:
    return sync_order_to_onec(order.pk if hasattr(order, "pk") else order, client=client)
