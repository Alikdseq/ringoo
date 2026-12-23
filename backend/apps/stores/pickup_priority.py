"""
Порядок источников резерва для самовывоза (data/pickup_source_priority.json).

JSON задаёт только очередь проверки точек по slug для каждой точки выдачи;
остатки берутся из Stock. При ошибке конфигурации источники не используются
(только остаток точки выдачи) — без порядка «по умолчанию».
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "pickup_source_priority.json"
SUPPORTED_VERSION = 3


class PickupPriorityConfigError(ValueError):
    """Некорректная конфигурация очереди источников."""


@dataclass(frozen=True)
class PickupPriorityConfig:
    version: int
    distance_method: str
    priority: dict[str, tuple[str, ...]]

    @property
    def all_slugs(self) -> frozenset[str]:
        slugs = set(self.priority)
        for sources in self.priority.values():
            slugs.update(sources)
        return frozenset(slugs)


def parse_pickup_priority(data) -> PickupPriorityConfig:
    if not isinstance(data, dict):
        raise PickupPriorityConfigError("Корень конфигурации должен быть объектом")
    version = data.get("version")
    if isinstance(version, bool) or version != SUPPORTED_VERSION:
        raise PickupPriorityConfigError(f"version должен быть {SUPPORTED_VERSION}, получено {version!r}")
    method = data.get("distance_method")
    if not isinstance(method, str) or not method.strip():
        raise PickupPriorityConfigError("distance_method должен быть непустой строкой")
    raw = data.get("pickup_source_priority")
    if not isinstance(raw, dict) or not raw:
        raise PickupPriorityConfigError("pickup_source_priority должен быть непустым объектом")

    priority: dict[str, tuple[str, ...]] = {}
    for pickup, sources in raw.items():
        if not isinstance(pickup, str) or not pickup.strip():
            raise PickupPriorityConfigError(f"Некорректный slug точки выдачи: {pickup!r}")
        if not isinstance(sources, list) or not sources:
            raise PickupPriorityConfigError(f"{pickup}: список источников должен быть непустым массивом")
        if not all(isinstance(s, str) and s.strip() for s in sources):
            raise PickupPriorityConfigError(f"{pickup}: slug источников должны быть непустыми строками")
        if len(set(sources)) != len(sources):
            raise PickupPriorityConfigError(f"{pickup}: источник указан дважды")
        if pickup in sources:
            raise PickupPriorityConfigError(f"{pickup}: точка выдачи указана в собственном списке источников")
        priority[pickup] = tuple(sources)

    config = PickupPriorityConfig(version=version, distance_method=method, priority=priority)
    universe = config.all_slugs
    for pickup, sources in priority.items():
        missing = sorted(universe - {pickup} - set(sources))
        if missing:
            raise PickupPriorityConfigError(f"{pickup}: в очереди нет точек {', '.join(missing)}")
    return config


def configured_path() -> Path:
    override = getattr(settings, "PICKUP_SOURCE_PRIORITY_FILE", None)
    return Path(override) if override else DEFAULT_PATH


@lru_cache(maxsize=8)
def _load_cached(path: str, mtime_ns: int) -> PickupPriorityConfig:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PickupPriorityConfigError(f"Некорректный JSON: {exc}") from exc
    return parse_pickup_priority(data)


def load_pickup_priority(path: Path | None = None) -> PickupPriorityConfig:
    target = Path(path) if path is not None else configured_path()
    try:
        mtime_ns = target.stat().st_mtime_ns
    except OSError as exc:
        raise PickupPriorityConfigError(f"Файл конфигурации недоступен: {target}") from exc
    return _load_cached(str(target), mtime_ns)


def pickup_source_slugs(pickup_slug: str) -> tuple[str, ...]:
    """Очередь источников для точки выдачи; пусто — только собственный остаток точки."""
    try:
        config = load_pickup_priority()
    except PickupPriorityConfigError as exc:
        logger.error("pickup_priority result=config_invalid pickup=%s error=%s", pickup_slug, exc)
        return ()
    sources = config.priority.get(pickup_slug)
    if sources is None:
        logger.warning("pickup_priority result=pickup_not_configured pickup=%s", pickup_slug)
        return ()
    return sources
