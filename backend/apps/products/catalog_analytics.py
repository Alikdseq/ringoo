"""
Аналитика каталога и автоподборки «Популярное сейчас» / «Товары дня» (блок 11).

События: view, click, card, cart_add, order, purchase.
Дубли защищены dedupe_key (сессия + тип + товар + временной бакет / order id).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Iterable
from uuid import UUID

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

logger = logging.getLogger(__name__)

EVENT_VIEW = "view"
EVENT_CLICK = "click"
EVENT_CARD = "card"
EVENT_CART = "cart_add"
EVENT_ORDER = "order"
EVENT_PURCHASE = "purchase"

EVENT_CHOICES = (
    (EVENT_VIEW, "Просмотр"),
    (EVENT_CLICK, "Клик"),
    (EVENT_CARD, "Переход в карточку"),
    (EVENT_CART, "В корзину"),
    (EVENT_ORDER, "Заказ"),
    (EVENT_PURCHASE, "Покупка"),
)

# Веса для «Популярное сейчас» (окно ~7 дней).
POPULAR_WEIGHTS = {
    EVENT_VIEW: 1,
    EVENT_CLICK: 2,
    EVENT_CARD: 3,
    EVENT_CART: 8,
    EVENT_ORDER: 15,
    EVENT_PURCHASE: 40,
}

# Веса для «Товары дня» (короткое окно, сильнее conversion).
TODAYS_WEIGHTS = {
    EVENT_VIEW: 1,
    EVENT_CLICK: 3,
    EVENT_CARD: 4,
    EVENT_CART: 12,
    EVENT_ORDER: 22,
    EVENT_PURCHASE: 55,
}

POPULAR_WINDOW = timedelta(days=7)
TODAYS_WINDOW = timedelta(hours=36)

# Пороги «достоверной» аналитики.
POPULAR_MIN_EVENTS = 25
POPULAR_MIN_PRODUCTS = 3
TODAYS_MIN_EVENTS = 15
TODAYS_MIN_PRODUCTS = 3

POPULAR_LIMIT = 3
TODAYS_LIMIT = 4
MIN_COLLECTION = 3
MAX_COLLECTION = 12

CACHE_KEY_POPULAR = "catalog:home:popular_now:v2"
CACHE_KEY_TODAYS = "catalog:home:todays:v2"
CACHE_TTL = 60 * 10

# Бакеты дедупа (секунды).
DEDUP_SECONDS = {
    EVENT_VIEW: 30 * 60,
    EVENT_CLICK: 5 * 60,
    EVENT_CARD: 30 * 60,
    EVENT_CART: 60,
}

SESSION_RATE_LIMIT = 80  # событий / 10 мин на сессию
SESSION_RATE_WINDOW = 600

IPHONE_GEN_RE = re.compile(
    r"\biphone\s*(?:se\s*)?(\d{1,2})\b|\bайфон\s*(?:se\s*)?(\d{1,2})\b",
    re.IGNORECASE,
)
SAMSUNG_GEN_RE = re.compile(
    r"\bgalaxy\s*s\s*(\d{1,2})\b|\bgalaxy\s*z\s*(?:fold|flip)?\s*(\d{1,2})?\b|\bgalaxy\s*a\s*(\d{2,3})\b",
    re.IGNORECASE,
)

APPLIANCE_TITLE_MARKERS = (
    "бытовая техника",
    "6.бытовая техника",
    "техника для дома",
)
IPHONE_SLUGS = ("iphone", "apple", "айфон")
SAMSUNG_SLUGS = ("samsung", "samsung-2")


def _visible_products_qs():
    from apps.products.category_tree import visible_products_q
    from apps.products.models import Product

    return Product.objects.filter(visible_products_q()).select_related("category")


def _category_matches(category, *, title_markers: tuple[str, ...] = (), slug_hints: tuple[str, ...] = ()) -> bool:
    if category is None:
        return False
    title = (category.title or "").strip().lower()
    slug = (category.slug or "").strip().lower()
    for marker in title_markers:
        if marker in title:
            return True
    for hint in slug_hints:
        if slug == hint or slug.startswith(f"{hint}-") or f"-{hint}" in slug:
            return True
    return False


def _walk_ancestors(category, limit: int = 8):
    current = category
    guard = 0
    while current is not None and guard < limit:
        yield current
        current = getattr(current, "parent", None)
        guard += 1


def _product_in_branch(product, *, title_markers: tuple[str, ...] = (), slug_hints: tuple[str, ...] = ()) -> bool:
    for cat in _walk_ancestors(product.category):
        if _category_matches(cat, title_markers=title_markers, slug_hints=slug_hints):
            return True
    return False


def _iphone_generation(title: str) -> int:
    m = IPHONE_GEN_RE.search(title or "")
    if not m:
        return 0
    for g in m.groups():
        if g:
            try:
                return int(g)
            except ValueError:
                return 0
    return 0


def _samsung_generation(title: str) -> int:
    m = SAMSUNG_GEN_RE.search(title or "")
    if not m:
        # Без явной модели — слабый сигнал, но не 0 если это Samsung.
        return 1 if re.search(r"samsung|galaxy", title or "", re.I) else 0
    nums = [int(g) for g in m.groups() if g and str(g).isdigit()]
    return max(nums) if nums else 1


def pick_newest_iphone(exclude_ids: set | None = None):
    exclude_ids = exclude_ids or set()
    candidates = [
        p
        for p in _visible_products_qs().filter(
            Q(title__icontains="iphone") | Q(title__icontains="айфон") | Q(brand__iexact="Apple")
        )[:400]
        if str(p.id) not in exclude_ids
        and (
            _product_in_branch(p, slug_hints=IPHONE_SLUGS, title_markers=("iphone", "apple", "айфон"))
            or _iphone_generation(p.title) > 0
        )
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda p: (_iphone_generation(p.title), p.created_at or timezone.now()),
        reverse=True,
    )
    return candidates[0]


def pick_newest_samsung(exclude_ids: set | None = None):
    exclude_ids = exclude_ids or set()
    candidates = [
        p
        for p in _visible_products_qs().filter(
            Q(title__icontains="samsung") | Q(title__icontains="galaxy") | Q(brand__iexact="Samsung")
        )[:400]
        if str(p.id) not in exclude_ids
        and (
            _product_in_branch(p, slug_hints=SAMSUNG_SLUGS, title_markers=("samsung",))
            or _samsung_generation(p.title) > 0
        )
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda p: (_samsung_generation(p.title), p.created_at or timezone.now()),
        reverse=True,
    )
    return candidates[0]


def pick_appliance(exclude_ids: set | None = None):
    exclude_ids = exclude_ids or set()
    qs = _visible_products_qs().order_by("-created_at", "id")[:800]
    for p in qs:
        if str(p.id) in exclude_ids:
            continue
        if _product_in_branch(
            p,
            title_markers=APPLIANCE_TITLE_MARKERS,
            slug_hints=("6", "bytovaya", "appliances"),
        ):
            return p
    return None


def fallback_reserve_trio(*, exclude_ids: Iterable[str] | None = None, limit: int = MIN_COLLECTION) -> list:
    """
    Резерв: iPhone → Samsung → бытовая техника, затем любые витринные товары.
    Стабилен в пределах сортировки каталога (не рандом на каждый запрос).
    """
    exclude: set[str] = set(exclude_ids or [])
    picked: list = []
    for picker in (pick_newest_iphone, pick_newest_samsung, pick_appliance):
        product = picker(exclude)
        if product is None:
            continue
        picked.append(product)
        exclude.add(str(product.id))
        if len(picked) >= limit:
            return picked[:limit]
    if len(picked) < limit:
        for p in _visible_products_qs().order_by("-is_featured", "-created_at", "id")[:100]:
            if str(p.id) in exclude:
                continue
            picked.append(p)
            exclude.add(str(p.id))
            if len(picked) >= limit:
                break
    return picked[:limit]


def fallback_popular_now() -> list:
    return fallback_reserve_trio(limit=POPULAR_LIMIT)


def fallback_todays(*, exclude_ids: Iterable[str] | None = None) -> list:
    """
    Независимый резерв «Товары дня» (тот же trio: iPhone / Samsung / техника).
    Пересечение с «Популярное сейчас» допускается — блоки независимы.
    """
    return fallback_reserve_trio(exclude_ids=exclude_ids, limit=TODAYS_LIMIT)


def _scoring_events_qs(*, since):
    """
    События для скоринга/порогов. Purchase по возвращённым заказам исключаем:
    иначе старое событие продолжает крутить Popular/Todays после refund.
    """
    from apps.orders.models import Order
    from apps.products.models import CatalogEvent

    return (
        CatalogEvent.objects.filter(created_at__gte=since)
        .exclude(
            event_type=EVENT_PURCHASE,
            order__payment_status=Order.PAYMENT_STATUS_REFUNDED,
        )
    )


def analytics_sufficient(*, window: timedelta, min_events: int, min_products: int) -> bool:
    since = timezone.now() - window
    qs = _scoring_events_qs(since=since)
    total = qs.count()
    if total < min_events:
        return False
    distinct = qs.values("product_id").distinct().count()
    return distinct >= min_products


def _score_products(*, window: timedelta, weights: dict[str, int], limit: int) -> list[UUID]:
    from apps.products.category_tree import visible_products_q

    since = timezone.now() - window
    rows = (
        _scoring_events_qs(since=since)
        .filter(visible_products_q(prefix="product__"))
        .values("product_id", "event_type")
        .annotate(c=Count("id"))
    )
    scores: dict[UUID, float] = {}
    for row in rows:
        w = weights.get(row["event_type"], 0)
        if not w:
            continue
        pid = row["product_id"]
        scores[pid] = scores.get(pid, 0.0) + w * row["c"]
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], str(kv[0])))
    return [pid for pid, _ in ranked[:limit]]


def _products_by_ids(ids: list[UUID]) -> list:
    if not ids:
        return []
    by_id = {p.id: p for p in _visible_products_qs().filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def _manual_products(flag_field: str) -> list:
    return list(
        _visible_products_qs()
        .filter(**{flag_field: True})
        .order_by("-updated_at", "id")[:MAX_COLLECTION]
    )


def _append_unique(out: list, seen: set[str], products: Iterable) -> int:
    added = 0
    for product in products:
        sid = str(product.id)
        if sid in seen:
            continue
        seen.add(sid)
        out.append(product)
        added += 1
    return added


def _build_home_collection(
    *,
    flag_field: str,
    window: timedelta,
    weights: dict[str, int],
    min_events: int,
    min_products: int,
    soft_limit: int,
) -> tuple[list, str]:
    """
    Три уровня: ручной выбор → аналитика → резерв (iPhone/Samsung/техника).
    Ручные товары всегда первые и не вытесняются аналитикой.
    """
    seen: set[str] = set()
    out: list = []
    parts: list[str] = []

    manual = _manual_products(flag_field)
    if _append_unique(out, seen, manual):
        parts.append("manual")

    # Пустой блок → soft_limit; иначе минимум MIN_COLLECTION, ручной выбор не обрезаем.
    fill_to = max(len(out), MIN_COLLECTION)
    if not manual:
        fill_to = max(fill_to, soft_limit)

    if len(out) < fill_to and analytics_sufficient(
        window=window, min_events=min_events, min_products=min_products
    ):
        score_limit = max(fill_to * 4, soft_limit * 4, 20)
        scored_products = _products_by_ids(
            _score_products(window=window, weights=weights, limit=score_limit)
        )
        before = len(out)
        for product in scored_products:
            if len(out) >= fill_to:
                break
            _append_unique(out, seen, [product])
        if len(out) > before:
            parts.append("analytics")

    if len(out) < fill_to:
        reserve = fallback_reserve_trio(exclude_ids=seen, limit=fill_to)
        before = len(out)
        for product in reserve:
            if len(out) >= fill_to:
                break
            _append_unique(out, seen, [product])
        if len(out) > before:
            parts.append("fallback")

    if not parts:
        parts.append("fallback")

    if len(out) > MAX_COLLECTION:
        out = out[:MAX_COLLECTION]
    return out, "+".join(parts)


def _cached_collection(cache_key: str, builder) -> tuple[list, str]:
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and "ids" in cached and "mode" in cached:
        try:
            ids = [UUID(str(x)) for x in cached["ids"]]
        except (TypeError, ValueError):
            ids = []
        products = _products_by_ids(ids)
        if products or not cached["ids"]:
            return products, str(cached["mode"])
    products, mode = builder()
    cache.set(
        cache_key,
        {"ids": [str(p.id) for p in products], "mode": mode},
        CACHE_TTL,
    )
    return products, mode


def get_popular_now_products(*, use_cache: bool = True) -> tuple[list, str]:
    """
    Returns (products, mode).
    mode: 'manual' | 'analytics' | 'fallback' | комбинации через '+'.
    """

    def builder():
        return _build_home_collection(
            flag_field="show_in_popular_now",
            window=POPULAR_WINDOW,
            weights=POPULAR_WEIGHTS,
            min_events=POPULAR_MIN_EVENTS,
            min_products=POPULAR_MIN_PRODUCTS,
            soft_limit=POPULAR_LIMIT,
        )

    if use_cache:
        return _cached_collection(CACHE_KEY_POPULAR, builder)
    return builder()


def get_todays_products(*, use_cache: bool = True) -> tuple[list, str]:
    def builder():
        return _build_home_collection(
            flag_field="show_in_todays_products",
            window=TODAYS_WINDOW,
            weights=TODAYS_WEIGHTS,
            min_events=TODAYS_MIN_EVENTS,
            min_products=TODAYS_MIN_PRODUCTS,
            soft_limit=TODAYS_LIMIT,
        )

    if use_cache:
        return _cached_collection(CACHE_KEY_TODAYS, builder)
    return builder()


def invalidate_home_collection_cache() -> None:
    cache.delete(CACHE_KEY_POPULAR)
    cache.delete(CACHE_KEY_TODAYS)
    # Старые ключи v1 — на случай смешанного кэша после деплоя.
    cache.delete("catalog:home:popular_now:v1")
    cache.delete("catalog:home:todays:v1")


def _session_rate_ok(session_key: str) -> bool:
    if not session_key:
        return True
    key = f"catalog:evt:rate:{session_key}"
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, SESSION_RATE_WINDOW)
        return True
    return count <= SESSION_RATE_LIMIT


def build_dedupe_key(
    *,
    event_type: str,
    product_id: str,
    session_key: str = "",
    user_id: str = "",
    order_id: str = "",
) -> str:
    if event_type in (EVENT_ORDER, EVENT_PURCHASE) and order_id:
        return f"{event_type}:{order_id}:{product_id}"
    bucket_sec = DEDUP_SECONDS.get(event_type)
    if bucket_sec:
        bucket = int(time.time() // bucket_sec)
        actor = session_key or (f"u:{user_id}" if user_id else "anon")
        return f"{event_type}:{actor}:{product_id}:{bucket}"
    return ""


def record_event(
    *,
    product_id,
    event_type: str,
    session_key: str = "",
    user=None,
    order_id=None,
    metadata: dict | None = None,
) -> bool:
    """
    Записывает событие. Возвращает True если создано, False если дедуп/отклонено.
    """
    from apps.products.models import CatalogEvent, Product

    if event_type not in dict(EVENT_CHOICES):
        return False
    try:
        product = Product.objects.only("id", "is_active").get(pk=product_id)
    except Product.DoesNotExist:
        return False
    if not product.is_active:
        return False

    session_key = (session_key or "")[:64]
    if session_key and not _session_rate_ok(session_key):
        logger.info("catalog_event_rate_limited session=%s type=%s", session_key, event_type)
        return False

    dedupe = build_dedupe_key(
        event_type=event_type,
        product_id=str(product_id),
        session_key=session_key,
        user_id=str(getattr(user, "pk", "") or ""),
        order_id=str(order_id or ""),
    )

    try:
        with transaction.atomic():
            CatalogEvent.objects.create(
                product_id=product.pk,
                event_type=event_type,
                session_key=session_key,
                user=user if getattr(user, "is_authenticated", False) else None,
                order_id=order_id,
                dedupe_key=dedupe,
                metadata=metadata or {},
            )
    except IntegrityError:
        return False
    return True


def record_order_events(order) -> int:
    created = 0
    for item in order.items.select_related("product").all():
        if not item.product_id:
            continue
        if record_event(
            product_id=item.product_id,
            event_type=EVENT_ORDER,
            order_id=order.pk,
            user=getattr(order, "user", None),
            metadata={"qty": item.quantity, "order_number": order.order_number},
        ):
            created += 1
    return created


def revoke_purchase_events_for_order(order) -> int:
    """
    Убрать purchase-события заказа из аналитики (возврат / недействительная покупка).
    Не меняет Order/Payment/Returns — только CatalogEvent + кэш подборок.
    """
    from apps.products.models import CatalogEvent

    deleted, _ = CatalogEvent.objects.filter(
        order_id=getattr(order, "pk", None),
        event_type=EVENT_PURCHASE,
    ).delete()
    if deleted:
        invalidate_home_collection_cache()
    return int(deleted or 0)


def record_purchase_events(order) -> int:
    """
    Только фактические покупки: заказ is_fulfilled (closed + completed).
    Неоплаченный online и refunded не учитываются.
    Повторный вызов безопасен: dedupe_key purchase:{order_id}:{product_id}.
    """
    payment_status = getattr(order, "payment_status", "")
    if payment_status == getattr(order, "PAYMENT_STATUS_REFUNDED", "refunded"):
        revoke_purchase_events_for_order(order)
        return 0

    is_fulfilled = getattr(order, "is_fulfilled", None)
    if not callable(is_fulfilled) or not is_fulfilled():
        return 0
    payment_type = getattr(order, "payment_type", "")
    unpaid = payment_status == getattr(order, "PAYMENT_STATUS_UNPAID", "unpaid")
    online = payment_type == getattr(order, "PAYMENT_ONLINE", "online")
    if unpaid and online:
        return 0
    if online and payment_status != getattr(order, "PAYMENT_STATUS_PAID", "paid"):
        return 0
    created = 0
    for item in order.items.select_related("product").all():
        if not item.product_id:
            continue
        if record_event(
            product_id=item.product_id,
            event_type=EVENT_PURCHASE,
            order_id=order.pk,
            user=getattr(order, "user", None),
            metadata={"qty": item.quantity, "order_number": order.order_number},
        ):
            created += 1
    if created:
        invalidate_home_collection_cache()
    return created
