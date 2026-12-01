"""Утилиты приложения stores."""

from django.utils.text import slugify

# Локальная транслитерация RU→LAT (как в примере «Магазин Центр» → magazin-centr).
_RU_TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "c",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def transliterate_ru(value: str) -> str:
    out = []
    for ch in value or "":
        lower = ch.lower()
        if lower in _RU_TRANSLIT:
            out.append(_RU_TRANSLIT[lower])
        else:
            out.append(ch)
    return "".join(out)


def slugify_store_name(name: str) -> str:
    base = slugify(transliterate_ru((name or "").strip()), allow_unicode=False)
    return base or "store"


def generate_unique_manager_slug(name: str, *, exclude_pk=None) -> str:
    """Уникальный slug менеджера из ФИО."""
    from .models import Manager

    base = slugify(name, allow_unicode=True) or "manager"
    slug = base
    n = 2
    qs = Manager.objects.all()
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    while qs.filter(slug=slug).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


def generate_unique_store_slug(name: str, *, exclude_pk=None) -> str:
    """Уникальный URL-безопасный slug магазина из названия."""
    from .models import Store

    base = slugify_store_name(name)
    slug = base
    n = 2
    qs = Store.objects.all()
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    while qs.filter(slug=slug).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug
