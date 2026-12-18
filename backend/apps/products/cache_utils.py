"""Кэш каталога и HTTP Cache-Control для публичных GET."""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.core.cache import DEFAULT_CACHE_ALIAS, cache, caches
from django.core.cache.backends.dummy import DummyCache
from django.db import transaction
from django.utils import timezone

from rest_framework.response import Response

logger = logging.getLogger(__name__)

# Области инвалидации каталога. Бренды, модели, автодополнение и карточка товара
# читаются под той же версией, что и список товаров, поэтому входят в SCOPE_PRODUCTS.
SCOPE_PRODUCTS = "products"
SCOPE_CATEGORIES = "categories"
SCOPE_HOME_COLLECTIONS = "home_collections"
CATALOG_SCOPES = frozenset({SCOPE_PRODUCTS, SCOPE_CATEGORIES, SCOPE_HOME_COLLECTIONS})

PRODUCTS_VERSION_KEY = "products_list_version"
CATEGORIES_VERSION_KEY = "category_list_version"
_VERSION_KEYS = {
    SCOPE_PRODUCTS: PRODUCTS_VERSION_KEY,
    SCOPE_CATEGORIES: CATEGORIES_VERSION_KEY,
}

INVALIDATION_ATTEMPTS = 3
INVALIDATION_RETRY_DELAY = 0.2

STATUS_PENDING = "pending"
STATUS_OK = "ok"
STATUS_FAILED = "failed"

_PENDING_ATTR = "_ringoo_catalog_invalidation"


@dataclass
class CatalogInvalidation:
    """Группа инвалидаций: одна на транзакцию (или одна немедленная вне её)."""

    scopes: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    run_ids: list[str] = field(default_factory=list)
    status: str = STATUS_PENDING
    versions: dict[str, int | None] = field(default_factory=dict)
    failed_scopes: list[str] = field(default_factory=list)
    error: str = ""
    committed_at: datetime | None = None
    invalidated_at: datetime | None = None
    callback: Any = field(default=None, repr=False, compare=False)
    registered_in: Any = field(default=None, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    def merge(self, scopes: set[str], reason: str, run_id: str | None) -> None:
        self.scopes |= scopes
        if reason and reason not in self.reasons:
            self.reasons.append(reason)
        if run_id and run_id not in self.run_ids:
            self.run_ids.append(run_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "scopes": sorted(self.scopes),
            "reasons": list(self.reasons),
            "run_ids": list(self.run_ids),
            "versions": dict(self.versions),
            "failed_scopes": list(self.failed_scopes),
            "error": self.error,
            "committed_at": self.committed_at.isoformat() if self.committed_at else None,
            "invalidated_at": self.invalidated_at.isoformat() if self.invalidated_at else None,
        }


def _normalize_scopes(scopes: Iterable[str] | str) -> set[str]:
    normalized = {scopes} if isinstance(scopes, str) else set(scopes)
    unknown = normalized - CATALOG_SCOPES
    if unknown:
        raise ValueError(f"Unknown catalog cache scopes: {sorted(unknown)}")
    if not normalized:
        raise ValueError("invalidate_catalog requires at least one scope")
    return normalized


def _incr_version(key: str) -> int | None:
    """Атомарный +1 версии. Отсутствующий ключ считается 0 (как у читателей `or 0`)."""
    backend = caches[DEFAULT_CACHE_ALIAS]
    if isinstance(backend, DummyCache):
        return None
    redis_client = getattr(backend, "client", None)
    if redis_client is not None and hasattr(redis_client, "get_client"):
        # django-redis: нативный INCR (без Lua и без get+set), ключ — в формате cache.set.
        return int(redis_client.get_client(write=True).incr(redis_client.make_key(key)))
    try:
        return int(backend.incr(key))
    except ValueError:
        backend.add(key, 0, timeout=None)
        return int(backend.incr(key))


def _invalidate_scope(scope: str) -> int | None:
    if scope == SCOPE_HOME_COLLECTIONS:
        from apps.products import catalog_analytics

        catalog_analytics.invalidate_home_collection_cache()
        return None
    return _incr_version(_VERSION_KEYS[scope])


def _execute(group: CatalogInvalidation) -> CatalogInvalidation:
    """Выполнить инвалидацию. Не бросает: данные уже закоммичены, сбой фиксируется в group."""
    group.committed_at = group.committed_at or timezone.now()
    errors: list[str] = []
    for scope in sorted(group.scopes):
        last_exc: Exception | None = None
        for attempt in range(1, INVALIDATION_ATTEMPTS + 1):
            try:
                group.versions[scope] = _invalidate_scope(scope)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001 — фиксируем и логируем ниже
                last_exc = exc
                if attempt < INVALIDATION_ATTEMPTS:
                    time.sleep(INVALIDATION_RETRY_DELAY * attempt)
        if last_exc is not None:
            group.failed_scopes.append(scope)
            errors.append(f"{scope}: {type(last_exc).__name__}: {last_exc}"[:300])
            logger.error(
                "catalog cache invalidation failed scope=%s reasons=%s run_ids=%s attempts=%s",
                scope,
                group.reasons,
                group.run_ids,
                INVALIDATION_ATTEMPTS,
                exc_info=last_exc,
            )
    if group.failed_scopes:
        group.status = STATUS_FAILED
        group.error = "; ".join(errors)
        logger.error(
            "catalog cache invalidation incomplete failed_scopes=%s ok_scopes=%s reasons=%s run_ids=%s",
            group.failed_scopes,
            sorted(group.scopes - set(group.failed_scopes)),
            group.reasons,
            group.run_ids,
        )
    else:
        group.status = STATUS_OK
        group.invalidated_at = timezone.now()
        logger.info(
            "catalog cache invalidated scopes=%s versions=%s reasons=%s run_ids=%s",
            sorted(group.scopes),
            group.versions,
            group.reasons,
            group.run_ids,
        )
    return group


def _is_registered(connection, group: CatalogInvalidation) -> bool:
    if group.status != STATUS_PENDING:
        return False
    # Django заменяет список run_on_commit новым при любом rollback (в т.ч. savepoint);
    # пока это тот же объект, ранее добавленные callback группы в нём остались.
    if connection.run_on_commit is group.registered_in:
        return True
    return any(entry[1] is group.callback for entry in connection.run_on_commit)


def invalidate_catalog(
    scopes: Iterable[str] | str,
    reason: str,
    run_id: str | None = None,
    *,
    using: str | None = None,
) -> CatalogInvalidation:
    """
    Единая инвалидация кэша каталога.

    Внутри transaction.atomic: ничего не меняет до commit; все вызовы транзакции
    объединяются в одну группу и выполняются один раз в on_commit; при rollback
    (в т.ч. savepoint, к которому привязан callback) — не выполняется.
    Вне транзакции — выполняется сразу. Возвращает группу; её status/versions
    заполняются после выполнения.
    """
    normalized = _normalize_scopes(scopes)
    connection = transaction.get_connection(using)
    if not connection.in_atomic_block:
        group = CatalogInvalidation()
        group.merge(normalized, reason, run_id)
        return _execute(group)

    group = getattr(connection, _PENDING_ATTR, None)
    if group is None or not _is_registered(connection, group):
        group = CatalogInvalidation()

        def _on_commit(group: CatalogInvalidation = group) -> None:
            if group.status != STATUS_PENDING:
                return
            if getattr(connection, _PENDING_ATTR, None) is group:
                setattr(connection, _PENDING_ATTR, None)
            _execute(group)

        group.callback = _on_commit
        setattr(connection, _PENDING_ATTR, group)
    group.merge(normalized, reason, run_id)
    # Один и тот же callback на каждый вызов: выполнится первый уцелевший после commit,
    # остальные — no-op. Так группа переживает откат savepoint, где была создана.
    transaction.on_commit(group.callback, using=using)
    group.registered_in = connection.run_on_commit
    return group


def product_detail_cache_key(slug: str) -> str:
    version = cache.get("products_list_version") or 0
    return f"product_detail:v{version}:{slug}"


def product_list_cache_key(request) -> str:
    version = cache.get("products_list_version") or 0
    params = [
        ("category", request.query_params.get("category") or ""),
        ("brand", request.query_params.get("brand") or ""),
        ("min_price", request.query_params.get("min_price") or ""),
        ("max_price", request.query_params.get("max_price") or ""),
        ("search", request.query_params.get("search") or ""),
        ("ordering", request.query_params.get("ordering") or "created_at"),
        ("page", request.query_params.get("page") or "1"),
        ("page_size", request.query_params.get("page_size") or ""),
        ("in_stock", request.query_params.get("in_stock") or ""),
        ("rating_min", request.query_params.get("rating_min") or ""),
        ("store", request.query_params.get("store") or ""),
        ("model", request.query_params.get("model") or ""),
    ]
    raw = "&".join(f"{k}={v}" for k, v in params)
    h = hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"products_list:v{version}:{h}"


def brands_cache_key() -> str:
    version = cache.get("products_list_version") or 0
    return f"products_brands:v{version}"


def product_models_cache_key(request) -> str:
    version = cache.get("products_list_version") or 0
    params = [
        ("category", request.query_params.get("category") or ""),
        ("brand", request.query_params.get("brand") or ""),
        ("min_price", request.query_params.get("min_price") or ""),
        ("max_price", request.query_params.get("max_price") or ""),
        ("search", request.query_params.get("search") or ""),
        ("in_stock", request.query_params.get("in_stock") or ""),
        ("rating_min", request.query_params.get("rating_min") or ""),
        ("store", request.query_params.get("store") or ""),
    ]
    raw = "&".join(f"{k}={v}" for k, v in params)
    h = hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"products_models:v{version}:{h}"


def autocomplete_cache_key(q: str) -> str:
    version = cache.get("products_list_version") or 0
    h = hashlib.md5(q.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"products_autocomplete:v{version}:{h}"


def apply_public_cache_headers(
    response: Response,
    *,
    max_age: int = 60,
    swr: int = 300,
    no_store: bool = False,
) -> Response:
    if no_store:
        response["Cache-Control"] = "no-store"
    else:
        response["Cache-Control"] = f"public, max-age={max_age}, stale-while-revalidate={swr}"
    return response
