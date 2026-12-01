"""
Ранжирование публичного поиска каталога.

Приоритет:
  0 — title начинается с термина (с учётом синонимов Samsung↔Самсунг);
  1 — термин в title;
  2 — только sku/description.

Явная сортировка каталога (цена/рейтинг) не подменяется.
Дефолтная «popular» при наличии search уступает релевантности.
"""

from __future__ import annotations

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When

from .search_synonyms import get_search_terms

# Явная сортировка пользователя по цене/рейтингу — не подменяем релевантностью.
EXPLICIT_CATALOG_ORDERINGS = frozenset(
    {"price_asc", "price_desc", "rating_desc"}
)

_MIN_PREFIX_TERM_LEN = 5


def _prefix_rank_terms(search: str) -> list[str]:
    """
    Термины для startswith-ранга: исходный запрос/токены пользователя +
    достаточно длинные синонимы (без короткого шума вроде «самс»).
    """
    raw = (search or "").strip()
    user_tokens = {t.lower() for t in raw.lower().split() if t}
    terms = [t for t in get_search_terms(search) if t and str(t).strip()]
    prefix_terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        key = term.lower()
        if key in seen:
            return
        if key in user_tokens or key == raw.lower() or len(key) >= _MIN_PREFIX_TERM_LEN:
            seen.add(key)
            prefix_terms.append(term)

    for term in terms:
        add(term)
        for token in str(term).split():
            tok = token.strip()
            if len(tok) >= 2:
                add(tok)
    return prefix_terms


def annotate_search_relevance(qs: QuerySet, search: str) -> QuerySet:
    terms = _prefix_rank_terms(search)
    if not terms:
        return qs.annotate(search_rank=Value(2, output_field=IntegerField()))

    starts = Q()
    in_title = Q()
    # Для contains используем полный набор get_search_terms (уже без короткого шума).
    contain_terms = [t for t in get_search_terms(search) if t and str(t).strip()] or terms
    for term in terms:
        starts |= Q(title__istartswith=term)
    for term in contain_terms:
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
    return annotate_search_relevance(qs, search).order_by("search_rank", *base_order)
