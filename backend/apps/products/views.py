"""
ViewSet для Category и View для Product (задачи 1.2.6, 1.2.7, 2.5.2, 2.5.3).
"""

import hashlib
import uuid
from typing import ClassVar

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from django.shortcuts import get_object_or_404

from rest_framework import viewsets
from rest_framework.generics import ListAPIView, RetrieveAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.stores.models import Stock
from config.throttling import AnonReadRateThrottle, UserReadRateThrottle

from .cache_utils import (
    apply_public_cache_headers,
    autocomplete_cache_key,
    brands_cache_key,
    product_detail_cache_key,
    product_list_cache_key,
    product_models_cache_key,
)
from .catalog_filters import aggregate_product_models, apply_catalog_filters
from .models import Category, Product, ProductColor, ProductImage
from .search_relevance import EXPLICIT_CATALOG_ORDERINGS, order_by_search_relevance
from .search_synonyms import get_search_terms
from .serializers import (
    CategorySerializer,
    ProductAutocompleteSerializer,
    ProductDetailSerializer,
    ProductListSerializer,
)


def _category_list_cache_key(request):
    """Ключ кэша списка категорий с учётом фильтров дерева/главных разделов."""
    version = cache.get("category_list_version") or 0
    params = request.query_params
    raw = (
        f"is_active={params.get('is_active') or ''}"
        f"|main={params.get('main') or ''}"
        f"|parent={params.get('parent') or ''}"
        f"|roots={params.get('roots') or ''}"
    )
    h = hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"category_list:v{version}:{h}"


class CategoryViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Категории 1С (adjacency list через parent).

    Список без пагинации (полное дерево нужно для крошек/детей).
    Query:
      - is_active=true|false (по умолчанию только активные)
      - main=1 — только is_catalog_main (главные разделы витрины)
      - parent=<uuid|slug> — прямые дочерние узлы
      - roots=1 — только parent IS NULL
    Retrieve: UUID или slug.
    """

    permission_classes = [AllowAny]
    serializer_class = CategorySerializer
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]
    pagination_class = None
    lookup_value_regex = r"[^/]+"

    def list(self, request, *args, **kwargs):
        cache_key = _category_list_cache_key(request)
        timeout = getattr(settings, "CACHE_TIMEOUT_CATEGORIES", 600)
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)
        response = super().list(request, *args, **kwargs)
        cache.set(cache_key, response.data, timeout=timeout)
        return response

    def get_object(self):
        lookup = self.kwargs.get(self.lookup_field)
        qs = self.filter_queryset(self.get_queryset())
        try:
            uuid.UUID(str(lookup))
        except (ValueError, TypeError, AttributeError):
            return get_object_or_404(qs, slug=lookup)
        return get_object_or_404(qs, pk=lookup)

    def get_queryset(self):
        qs = Category.objects.all().annotate(
            children_count=Count("children", distinct=True),
            products_count=Count("products", distinct=True),
        )
        params = self.request.query_params
        main = (params.get("main") or "").strip().lower()
        if main in ("1", "true", "yes"):
            qs = qs.filter(is_catalog_main=True).order_by(
                "catalog_main_sort", "sort_order", "title"
            )
        else:
            qs = qs.order_by("sort_order", "title")

        roots = (params.get("roots") or "").strip().lower()
        if roots in ("1", "true", "yes"):
            qs = qs.filter(parent__isnull=True)

        parent_raw = (params.get("parent") or "").strip()
        if parent_raw:
            try:
                uuid.UUID(parent_raw)
                qs = qs.filter(parent_id=parent_raw)
            except ValueError:
                parent = Category.objects.filter(slug=parent_raw).only("id").first()
                qs = qs.filter(parent_id=parent.id) if parent else qs.none()

        is_active = params.get("is_active")
        if is_active is not None:
            if is_active.lower() in ("true", "1", "yes"):
                qs = qs.filter(is_active=True)
            elif is_active.lower() in ("false", "0", "no"):
                qs = qs.filter(is_active=False)
        else:
            qs = qs.filter(is_active=True)
        return qs


class ProductListPagination(PageNumberPagination):
    """Пагинация списка товаров (page_size для бесконечного скролла на клиенте)."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class ProductListView(ListAPIView):
    """
    Список товаров.
    Фильтры: category (slug), brand, min_price, max_price, search (по названию).
    Сортировка: ordering=popular|price_asc|price_desc|rating_desc|created_at.
    Фильтр rating_min — минимальный рейтинг (число, например 4).
    Пагинация (page + page_size; клиент может реализовать бесконечный скролл).
    Кэш на 5 минут (задача 2.5.2), инвалидация при изменении Product/Category.
    Throttle (2.6.2): повышенный лимит для read-only.
    """

    permission_classes = [AllowAny]
    serializer_class = ProductListSerializer
    pagination_class = ProductListPagination
    filter_backends: ClassVar[list] = []
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def list(self, request, *args, **kwargs):
        cache_key = product_list_cache_key(request)
        timeout = getattr(
            settings,
            "CACHE_TIMEOUT_PRODUCTS_LIST",
            300,
        )
        cached = cache.get(cache_key)
        if cached is not None:
            return apply_public_cache_headers(Response(cached), no_store=True)
        response = super().list(request, *args, **kwargs)
        cache.set(cache_key, response.data, timeout=timeout)
        return apply_public_cache_headers(response, no_store=True)

    def get_queryset(self):
        # Сортировка; для совместимости с cursor пагинацией основной порядок -created_at, id
        order = self.request.query_params.get("ordering", "created_at")
        base_order: tuple[str, ...]
        if order == "price_asc":
            base_order = ("price", "id")
        elif order == "price_desc":
            base_order = ("-price", "id")
        elif order == "rating_desc":
            base_order = ("-rating", "-created_at", "id")
        elif order == "popular":
            base_order = ("-reviews_count", "-rating", "-created_at", "id")
        else:
            base_order = ("-created_at", "id")

        qs = (
            Product.objects.filter(is_active=True, category__is_active=True)
            .select_related("category")
            .prefetch_related(
                Prefetch(
                    "colors",
                    queryset=ProductColor.objects.filter(is_active=True).order_by("sort_order", "label"),
                ),
                Prefetch(
                    "images",
                    queryset=ProductImage.objects.select_related("color").order_by(
                        "sort_order", "created_at"
                    ),
                ),
                Prefetch(
                    "stock_items",
                    queryset=Stock.objects.filter(store__is_active=True).select_related(
                        "store"
                    ),
                ),
            )
        )

        qs = apply_catalog_filters(qs, self.request.query_params)
        search = (self.request.query_params.get("search") or "").strip()
        if search and order not in EXPLICIT_CATALOG_ORDERINGS:
            return order_by_search_relevance(qs, search, base_order)
        return qs.order_by(*base_order)


class ProductModelsListView(APIView):
    """
    GET /api/v1/products/products/product-models/
    Линейки моделей в текущей выборке (те же фильтры, что у списка, без model).
    """

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get(self, request):
        cache_key = product_models_cache_key(request)
        timeout = getattr(settings, "CACHE_TIMEOUT_PRODUCTS_LIST", 300)
        cached = cache.get(cache_key)
        if cached is not None:
            return apply_public_cache_headers(Response({"results": cached}))

        qs = Product.objects.filter(is_active=True, category__is_active=True)
        qs = apply_catalog_filters(qs, request.query_params, exclude_model=True)
        results = aggregate_product_models(qs)
        cache.set(cache_key, results, timeout=timeout)
        return apply_public_cache_headers(Response({"results": results}))


class ProductBrandsListView(APIView):
    """
    GET /api/v1/products/brands/ — список брендов (уникальные, непустые) для фильтра каталога.
    """

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get(self, request):
        cache_key = brands_cache_key()
        timeout = getattr(settings, "CACHE_TIMEOUT_CATEGORIES", 600)
        cached = cache.get(cache_key)
        if cached is not None:
            return apply_public_cache_headers(Response(cached))
        brands = list(
            Product.objects.filter(is_active=True, category__is_active=True)
            .exclude(brand__isnull=True)
            .exclude(brand="")
            .values_list("brand", flat=True)
            .distinct()
            .order_by("brand")
        )
        cache.set(cache_key, brands, timeout=timeout)
        return apply_public_cache_headers(Response(brands))


class ProductAutocompleteView(APIView):
    """
    GET /api/v1/products/autocomplete/?q=... — автодополнение по названию и артикулу (ТЗ).
    Возвращает до 10 товаров. Без пагинации, read-only throttle.
    """

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get(self, request):
        q = (request.query_params.get("q") or "").strip()[:100]
        if not q:
            return Response([])

        terms = get_search_terms(q)
        if not terms:
            return apply_public_cache_headers(Response([]))

        cache_key = autocomplete_cache_key(q)
        cached = cache.get(cache_key)
        if cached is not None:
            return apply_public_cache_headers(Response(cached))

        qs = (
            Product.objects.filter(is_active=True, category__is_active=True)
            .filter(
                Q(
                    *(
                        Q(title__icontains=term)
                        | Q(sku__icontains=term)
                        | Q(description__icontains=term)
                        for term in terms
                    ),
                    _connector=Q.OR,
                )
            )
            .select_related("category")
            .prefetch_related(
                Prefetch(
                    "colors",
                    queryset=ProductColor.objects.filter(is_active=True).order_by("sort_order", "label"),
                ),
                Prefetch(
                    "images",
                    queryset=ProductImage.objects.select_related("color").order_by(
                        "sort_order", "created_at"
                    ),
                ),
            )
        )
        qs = order_by_search_relevance(qs, q, ("title", "id"))[:10]
        serializer = ProductAutocompleteSerializer(qs, many=True)
        data = serializer.data
        cache.set(cache_key, data, timeout=60)
        return apply_public_cache_headers(Response(data))


class ProductDetailView(RetrieveAPIView):
    """
    Детальная карточка товара.
    Все изображения, характеристики, наличие в магазинах (Stock), is_in_user_cart.
    Оптимизация запросов (2.5.4): select_related(category), prefetch_related(images, specs, stock_items).
    Throttle (2.6.2): повышенный лимит для read-only.
    """

    permission_classes = [AllowAny]
    serializer_class = ProductDetailSerializer
    queryset = Product.objects.filter(is_active=True, category__is_active=True)
    lookup_url_kwarg = "slug"
    lookup_field = "slug"
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get_queryset(self):
        return (
            Product.objects.filter(is_active=True, category__is_active=True)
            .select_related("category")
            .prefetch_related(
                Prefetch(
                    "colors",
                    queryset=ProductColor.objects.filter(is_active=True).order_by("sort_order", "label"),
                ),
                Prefetch(
                    "images",
                    queryset=ProductImage.objects.select_related("color").order_by(
                        "sort_order", "created_at"
                    ),
                ),
                "specs",
                Prefetch(
                    "stock_items",
                    queryset=Stock.objects.filter(store__is_active=True).select_related(
                        "store"
                    ),
                ),
            )
        )

    def retrieve(self, request, *args, **kwargs):
        slug = kwargs.get(self.lookup_field) or kwargs.get("slug")
        cache_key = product_detail_cache_key(slug)
        timeout = getattr(settings, "CACHE_TIMEOUT_PRODUCTS_LIST", 300)
        cached = cache.get(cache_key)
        if cached is not None:
            return apply_public_cache_headers(Response(cached), no_store=True)
        response = super().retrieve(request, *args, **kwargs)
        cache.set(cache_key, response.data, timeout=timeout)
        return apply_public_cache_headers(response, no_store=True)


class CatalogEventTrackView(APIView):
    """POST /api/v1/products/analytics/events/ — регистрация события каталога."""

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def post(self, request, *args, **kwargs):
        from apps.products.catalog_analytics import (
            EVENT_CARD,
            EVENT_CART,
            EVENT_CLICK,
            EVENT_VIEW,
            record_event,
        )

        allowed = {EVENT_VIEW, EVENT_CLICK, EVENT_CARD, EVENT_CART}
        event_type = str(request.data.get("event_type") or "").strip()
        product_id = request.data.get("product_id")
        session_key = str(request.data.get("session_key") or "")[:64]
        if event_type not in allowed or not product_id:
            return Response(
                {"detail": "event_type и product_id обязательны."},
                status=400,
            )
        # order/purchase только с бэкенда.
        created = record_event(
            product_id=product_id,
            event_type=event_type,
            session_key=session_key,
            user=request.user if getattr(request.user, "is_authenticated", False) else None,
        )
        return Response({"recorded": created}, status=201 if created else 200)


class HomePopularNowView(APIView):
    """GET /api/v1/products/home/popular-now/ — ровно до 3 карточек."""

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get(self, request, *args, **kwargs):
        from apps.products.catalog_analytics import get_popular_now_products

        products, mode = get_popular_now_products()
        data = ProductListSerializer(products, many=True, context={"request": request}).data
        return apply_public_cache_headers(
            Response({"results": data, "mode": mode, "count": len(data)})
        )


class HomeTodaysProductsView(APIView):
    """GET /api/v1/products/home/todays/ — подборка «Товары дня»."""

    permission_classes = [AllowAny]
    throttle_classes = [AnonReadRateThrottle, UserReadRateThrottle]

    def get(self, request, *args, **kwargs):
        from apps.products.catalog_analytics import get_todays_products

        products, mode = get_todays_products()
        data = ProductListSerializer(products, many=True, context={"request": request}).data
        return apply_public_cache_headers(
            Response({"results": data, "mode": mode, "count": len(data)})
        )
