"""
Сигналы приложения products: инвалидация кэша каталога (через invalidate_catalog, после commit).
"""

from django.db.models.signals import post_delete, post_save

from .cache_utils import SCOPE_CATEGORIES, SCOPE_HOME_COLLECTIONS, SCOPE_PRODUCTS, invalidate_catalog

# sender label -> области кэша, которые зависят от модели
_CACHE_SCOPES_BY_MODEL = {
    "stock": {SCOPE_PRODUCTS},
    # Store.is_active и состав точек входят в stock / available_quantity_total товара.
    "store": {SCOPE_PRODUCTS},
    "product": {SCOPE_PRODUCTS, SCOPE_HOME_COLLECTIONS},
    "category": {SCOPE_PRODUCTS, SCOPE_CATEGORIES},
    "productcolor": {SCOPE_PRODUCTS},
    "productimage": {SCOPE_PRODUCTS},
    "productspec": {SCOPE_PRODUCTS},
}


def _invalidate_catalog_cache(sender, **kwargs):
    label = sender._meta.model_name
    invalidate_catalog(_CACHE_SCOPES_BY_MODEL[label], reason=f"signal:{label}")


def _on_order_saved_revoke_refunded_purchases(sender, instance, **kwargs):
    """
    Аналитика каталога: при payment_status=refunded убираем purchase-события.
    Не вмешивается в платежи/возвраты — только CatalogEvent.
    """
    from apps.orders.models import Order

    if getattr(instance, "payment_status", None) != Order.PAYMENT_STATUS_REFUNDED:
        return
    try:
        from apps.products.catalog_analytics import revoke_purchase_events_for_order

        revoke_purchase_events_for_order(instance)
    except Exception:
        # аналитика не должна ломать сохранение заказа
        pass


def _connect_cache_invalidation():
    from apps.orders.models import Order
    from apps.stores.models import Stock, Store

    from .models import Category, Product, ProductColor, ProductImage, ProductSpec  # noqa: I001

    post_save.connect(
        _on_order_saved_revoke_refunded_purchases,
        sender=Order,
        dispatch_uid="products.analytics.revoke_purchase_on_refund",
    )

    for signal in (post_save, post_delete):
        for model in (Stock, Store, Product, Category, ProductColor, ProductImage, ProductSpec):
            signal.connect(
                _invalidate_catalog_cache,
                sender=model,
                dispatch_uid=f"products.cache_invalidate.{model._meta.model_name}",
            )
