"""
Ранжирование публичного поиска: сначала совпадение в начале title,
затем вхождение в title, затем sku/description (уже отфильтрованные).

Синонимы (Samsung ↔ Самсунг) берутся из get_search_terms — без изменения
названий товаров в БД.
"""

from __future__ import annotations

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When

from .search_synonyms import get_search_terms

# Явная сортировка каталога — релевантность поиска не подменяет её.
EXPLICIT_CATALOG_ORDERINGS = frozenset(
    {"price_asc", "price_desc", "rating_desc", "popular"}
)


def annotate_search_relevance(qs: QuerySet, search: str) -> QuerySet:
    """Добавляет search_rank: 0 = начало title, 1 = title contains, 2 = прочее."""
    terms = [t for t in get_search_terms(search) if t and len(t.strip()) >= 1]
    if not terms:
        return qs.annotate(search_rank=Value(2, output_field=IntegerField()))

    starts = Q()
    in_title = Q()
    for term in terms:
        starts |= Q(title__istartswith=term)
        in_title |= Q(title__icontains=term)

    return qs.annotate(
        search_rank=Case(
            When(starts, then=Value(0)),
            When(in_title, then=Value(1)),
            default=Value(2),
            output_field=IntegerField(),
        )
    )


def order_by_search_relevance(
    qs: QuerySet, search: str, base_order: tuple[str, ...]
) -> QuerySet:
    """Сортировка: search_rank, затем исходный base_order."""
    return annotate_search_relevance(qs, search).order_by("search_rank", *base_order)
