"""
Определение витринного каталога и отображения исходных Category → StorefrontCategory.

Используется storefront_import. Правила — универсальные (path/slug/title),
без Product UUID.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


SECTION_PRIMARY = "primary"
SECTION_ADDITIONAL = "additional"


@dataclass(frozen=True, slots=True)
class CategoryDef:
    slug: str
    title: str
    section_type: str = SECTION_PRIMARY
    parent_slug: str | None = None
    sort_order: int = 0
    description: str | None = None


@dataclass(frozen=True, slots=True)
class PathRuleDef:
    """Правило по пути/slug исходной Category → витринная категория."""

    code: str
    title: str
    target_slug: str
    priority: int
    # Хотя бы одно условие должно быть задано
    path_contains_any: tuple[str, ...] = ()
    path_contains_all: tuple[str, ...] = ()
    slug_in: tuple[str, ...] = ()
    # Исключения: если path содержит — правило не применяется
    path_excludes_any: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TitleExceptionDef:
    """Точечное title_contains-исключение (выше path-правил по priority)."""

    code: str
    title: str
    target_slug: str
    priority: int
    contains: tuple[str, ...]
    match: str = "any"


# --- Витринное дерево ---

STOREFRONT_CATEGORIES: tuple[CategoryDef, ...] = (
    # Primary (sort_order 10..150)
    CategoryDef("smartfony", "Смартфоны", SECTION_PRIMARY, sort_order=10),
    CategoryDef(
        "smartfony-knopochnye",
        "Кнопочные телефоны",
        SECTION_PRIMARY,
        parent_slug="smartfony",
        sort_order=11,
        description="Кнопочные телефоны в разделе смартфонов",
    ),
    CategoryDef("planshety", "Планшеты", SECTION_PRIMARY, sort_order=20),
    CategoryDef("chehly-i-zashchita", "Чехлы и защита", SECTION_PRIMARY, sort_order=30),
    CategoryDef("zaryadki-i-kabeli", "Зарядки и кабели", SECTION_PRIMARY, sort_order=40),
    CategoryDef("naushniki", "Наушники", SECTION_PRIMARY, sort_order=50),
    CategoryDef("umnye-chasy", "Умные часы", SECTION_PRIMARY, sort_order=60),
    CategoryDef(
        "portativnaya-elektronika",
        "Портативная электроника",
        SECTION_PRIMARY,
        sort_order=70,
    ),
    CategoryDef("avtoaksessuary", "Автоаксессуары", SECTION_PRIMARY, sort_order=80),
    CategoryDef("kolonki-i-akustika", "Колонки и акустика", SECTION_PRIMARY, sort_order=90),
    CategoryDef(
        "fleshki-i-nakopiteli",
        "Флешки и накопители",
        SECTION_PRIMARY,
        sort_order=100,
    ),
    CategoryDef(
        "kompyutery-i-periferiya",
        "Компьютеры и периферия",
        SECTION_PRIMARY,
        sort_order=110,
    ),
    CategoryDef("tekhnika-dlya-doma", "Техника для дома", SECTION_PRIMARY, sort_order=120),
    CategoryDef("dyson", "Dyson", SECTION_PRIMARY, sort_order=130),
    CategoryDef(
        "proektory-i-foto",
        "Проекторы и фотооборудование",
        SECTION_PRIMARY,
        sort_order=140,
    ),
    CategoryDef("detskie-tovary", "Детские товары", SECTION_PRIMARY, sort_order=150),
    # Additional
    CategoryDef("ochki", "Очки", SECTION_ADDITIONAL, sort_order=200),
    CategoryDef("sim-karty", "SIM-карты", SECTION_ADDITIONAL, sort_order=210),
    CategoryDef(
        "soputstvuyushchie",
        "Сопутствующие товары",
        SECTION_ADDITIONAL,
        sort_order=220,
    ),
    CategoryDef("uslugi", "Услуги", SECTION_ADDITIONAL, sort_order=230),
)


# Path-правила: меньший priority = выше. Исключения title — ещё выше (10–40).
PATH_RULES: tuple[PathRuleDef, ...] = (
    # Dyson
    PathRuleDef(
        code="path-dyson",
        title="Путь: Dyson",
        target_slug="dyson",
        priority=50,
        path_contains_any=("DYSON", "Dyson", "dyson"),
    ),
    # SIM
    PathRuleDef(
        code="path-sim",
        title="Путь: SIM-карты",
        target_slug="sim-karty",
        priority=55,
        path_contains_any=("Сим карты", "SIM", "Сим "),
    ),
    # Очки (обычные RayBan и т.п.)
    PathRuleDef(
        code="path-ochki",
        title="Путь: Очки",
        target_slug="ochki",
        priority=60,
        path_contains_any=("Очки",),
    ),
    # Детские
    PathRuleDef(
        code="path-detskie",
        title="Путь: Детские товары",
        target_slug="detskie-tovary",
        priority=65,
        path_contains_any=("Детские товары", "Детские часы", "3.9.Детские"),
    ),
    # Умные часы / ремешки / watch
    PathRuleDef(
        code="path-chasy",
        title="Путь: Умные часы и ремешки",
        target_slug="umnye-chasy",
        priority=70,
        path_contains_any=(
            "Smart часы",
            "Ремешки",
            "Apple Watch",
            "Samsung Watch",
        ),
    ),
    # Авто
    PathRuleDef(
        code="path-avto",
        title="Путь: Автоаксессуары",
        target_slug="avtoaksessuary",
        priority=75,
        path_contains_any=(
            "АВТО-аксессуары",
            "АВТО-зарядки",
            "Автомагнитолы",
            "FM-Модулятор",
        ),
    ),
    # Наушники
    PathRuleDef(
        code="path-naushniki",
        title="Путь: Наушники",
        target_slug="naushniki",
        priority=80,
        path_contains_any=("Наушники", "AirPods", "Samsung Buds", "Buds"),
    ),
    # Чехлы и защита
    PathRuleDef(
        code="path-chehly",
        title="Путь: Чехлы и защита",
        target_slug="chehly-i-zashchita",
        priority=85,
        path_contains_any=("Чехлы", "Стекла", "Пленки для плоттера", "2.1.Стекла", "2.3.Чехлы"),
    ),
    # Зарядки (не авто — авто уже выше)
    PathRuleDef(
        code="path-zaryadki",
        title="Путь: Зарядки и кабели / Power Bank",
        target_slug="zaryadki-i-kabeli",
        priority=90,
        path_contains_any=(
            "Зарядки/адаптеры",
            "Доп.аккумуляторы",
            "2.4.Зарядки",
            "3.2.Доп.аккумуляторы",
        ),
        path_excludes_any=("АВТО",),
    ),
    # Накопители
    PathRuleDef(
        code="path-nakopiteli",
        title="Путь: Флешки и накопители",
        target_slug="fleshki-i-nakopiteli",
        priority=95,
        path_contains_any=("Флешки", "Жесткие диски", "3.5.Флешки"),
    ),
    # Колонки / акустика (не автомагнитолы — уже avto)
    PathRuleDef(
        code="path-kolonki",
        title="Путь: Колонки и акустика",
        target_slug="kolonki-i-akustika",
        priority=100,
        path_contains_any=(
            "Динамики",
            "Саундбары",
            "Колонки компьютерные",
            "Микрофонные системы",
        ),
    ),
    # Планшеты (только ветка 1.2 — не путать с корнем «телефоны/планшеты»)
    PathRuleDef(
        code="path-planshety",
        title="Путь: Планшеты",
        target_slug="planshety",
        priority=105,
        path_contains_any=("1.2.Планшеты",),
    ),
    # Смартфоны / кнопочные (только ветка 1.1 и явные маркеры)
    PathRuleDef(
        code="path-smartfony",
        title="Путь: Смартфоны и кнопочные",
        target_slug="smartfony",
        priority=110,
        path_contains_any=(
            "1.1.Сотовые Телефоны",
            "Кнопочные",
            "Андроиды",
            "APPLE / IPhone",
            "IPhone",
        ),
    ),
    # Фото / проекторы
    PathRuleDef(
        code="path-foto",
        title="Путь: Проекторы и фото",
        target_slug="proektory-i-foto",
        priority=115,
        path_contains_any=(
            "Проекторы",
            "Фототехника",
            "Кольцевые лампы",
            "штативы",
            "моноподы",
        ),
    ),
    # Компьютеры / периферия / роутеры / ноутбуки
    PathRuleDef(
        code="path-pc",
        title="Путь: Компьютеры и периферия",
        target_slug="kompyutery-i-periferiya",
        priority=120,
        path_contains_any=(
            "Клавиатуры",
            "мышки",
            "Карманные роутеры",
            "Ноутбуки",
            "MacBook",
        ),
    ),
    # Техника для дома (бытовая)
    PathRuleDef(
        code="path-dom",
        title="Путь: Техника для дома",
        target_slug="tekhnika-dlya-doma",
        priority=130,
        path_contains_any=(
            "Бытовая техника",
            "Микроволновые",
            "Мультиварки",
            "Мясорубки",
            "Миксеры",
            "Весы",
            "Тостеры",
            "Грили",
            "Кондиционеры",
            "Увлажнители",
            "Чайники",
            "Пылесосы",
            "Утюги",
            "Холодильники",
            "тиральные машины",
            "Блендеры",
            "Телевизоры",
            "Встраиваемая",
            "Красота и Здоровье",
        ),
        path_excludes_any=("Автомагнитолы", "Саундбары", "Колонки компьютерные"),
    ),
)


# Точечные title-исключения (выше slug-правил). Только маркеры из согласованных
# правил и образцов CSV — без выдуманных SKU.
TITLE_EXCEPTIONS: tuple[TitleExceptionDef, ...] = (
    TitleExceptionDef(
        code="exc-dyson-title",
        title="Исключение: Dyson в названии",
        target_slug="dyson",
        priority=10,
        contains=("dyson",),
    ),
    TitleExceptionDef(
        code="exc-cy01",
        title="Исключение: умные очки CY01 → портативная электроника",
        target_slug="portativnaya-elektronika",
        priority=12,
        contains=("cy01", "cy 01"),
    ),
    TitleExceptionDef(
        code="exc-rayban-ochki",
        title="Исключение: RayBan → очки",
        target_slug="ochki",
        priority=14,
        contains=("rayban", "ray-ban", "ray ban"),
    ),
    TitleExceptionDef(
        code="exc-baby-clipper",
        title="Исключение: Xiaomi Mijia Baby Hair Clipper → детские",
        target_slug="detskie-tovary",
        priority=16,
        contains=("baby hair clipper", "mijia baby"),
    ),
    TitleExceptionDef(
        code="exc-detskie-markers",
        title="Исключение: детские маркеры (кликер/караоке/наклейки/ночник)",
        target_slug="detskie-tovary",
        priority=18,
        contains=("караоке", "кликер", "антистресс", "наклейк", "стикер", "ночник"),
    ),
    TitleExceptionDef(
        code="exc-beauty-home",
        title="Исключение: триммер/фен/эпилятор → техника для дома",
        target_slug="tekhnika-dlya-doma",
        priority=20,
        contains=("триммер", "фен ", "эпилятор", "машинка для стрижки"),
    ),
    TitleExceptionDef(
        code="exc-fitness-band",
        title="Исключение: фитнес-браслет → умные часы",
        target_slug="umnye-chasy",
        priority=22,
        contains=("фитнес браслет", "mi band", "miband"),
    ),
)


@dataclass
class SourceMappingDecision:
    target_slug: str | None
    matched_path_rule: str | None = None
    is_mixed: bool = False
    notes: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return (text or "").casefold()


# Исходные папки 1С, где товары разнородны — нельзя вешать slug-правило на всю папку.
_MIXED_PATH_MARKERS: tuple[str, ...] = (
    "Очки",
    "Красота и Здоровье",
)


def decide_source_mapping(
    *,
    path: str,
    title: str = "",
    slug: str = "",
    samples: list[str] | None = None,
) -> SourceMappingDecision:
    """
    Определяет целевую витринную категорию для строки CSV / исходной Category.

    Не создаёт правил по Product UUID. Для смешанных папок возвращает
    is_mixed=True — import не создаёт onec_category_slug на всю папку;
    классификация идёт через title-исключения на уровне товара.
    """
    blob = " / ".join([path, title, slug])
    samples = samples or []
    _ = samples  # samples используются в отчётах/будущих эвристиках

    for marker in _MIXED_PATH_MARKERS:
        if _norm(marker) in _norm(blob):
            return SourceMappingDecision(
                target_slug=None,
                matched_path_rule="mixed-folder",
                is_mixed=True,
                notes=[
                    f"Смешанная исходная категория ({marker}): "
                    "только точечные title-исключения, без slug-правила."
                ],
            )

    for rule in PATH_RULES:
        if rule.path_excludes_any and any(
            _norm(ex) in _norm(blob) for ex in rule.path_excludes_any
        ):
            continue
        ok_any = True
        if rule.path_contains_any:
            ok_any = any(_norm(p) in _norm(blob) for p in rule.path_contains_any)
        ok_all = True
        if rule.path_contains_all:
            ok_all = all(_norm(p) in _norm(blob) for p in rule.path_contains_all)
        ok_slug = True
        if rule.slug_in:
            ok_slug = slug in rule.slug_in
        if ok_any and ok_all and ok_slug and (
            rule.path_contains_any or rule.path_contains_all or rule.slug_in
        ):
            return SourceMappingDecision(
                target_slug=rule.target_slug,
                matched_path_rule=rule.code,
            )

    # fallback: портативная / сопутствующие
    if path.startswith("3.") or "Дополнительн" in path:
        return SourceMappingDecision(
            target_slug="soputstvuyushchie",
            matched_path_rule="fallback-additional",
            is_mixed=True,
            notes=["fallback дополнительных аксессуаров"],
        )
    return SourceMappingDecision(
        target_slug="soputstvuyushchie",
        matched_path_rule="fallback-unknown",
        is_mixed=True,
        notes=["не сопоставлено явно"],
    )


def build_slug_rule_payload(slugs: list[str], *, mode: str = "exact") -> dict[str, Any]:
    return {"slugs": sorted(set(slugs)), "mode": mode}


def build_path_rule_payload(
    segments: list[str],
    *,
    source: str = "title_path",
    mode: str = "contains_segment",
) -> dict[str, Any]:
    return {"source": source, "segments": list(segments), "mode": mode}


def build_title_rule_payload(contains: list[str], *, match: str = "any") -> dict[str, Any]:
    return {"contains": list(contains), "match": match}
