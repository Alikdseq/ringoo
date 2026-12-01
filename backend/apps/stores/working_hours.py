"""Единый формат графика работы магазинов (JSON по дням недели)."""

from __future__ import annotations

WEEKDAY_KEYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

DEFAULT_OPEN = "10:00"
DEFAULT_CLOSE = "20:00"


def normalize_time(value: str | None, *, fallback: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return fallback
    # HH:MM или H:MM
    parts = raw.split(":")
    if len(parts) != 2:
        return fallback
    try:
        h = int(parts[0])
        m = int(parts[1])
    except ValueError:
        return fallback
    if h < 0 or h > 23 or m < 0 or m > 59:
        return fallback
    return f"{h:02d}:{m:02d}"


def range_string(open_time: str, close_time: str) -> str:
    o = normalize_time(open_time, fallback=DEFAULT_OPEN)
    c = normalize_time(close_time, fallback=DEFAULT_CLOSE)
    return f"{o}-{c}"


def daily_working_hours(
    open_time: str = DEFAULT_OPEN,
    close_time: str = DEFAULT_CLOSE,
) -> dict[str, str]:
    value = range_string(open_time, close_time)
    return {day: value for day in WEEKDAY_KEYS}


def is_daily_schedule(working_hours: dict | None) -> bool:
    if not working_hours:
        return False
    values = [str(working_hours.get(day) or "").strip() for day in WEEKDAY_KEYS]
    if any(not v for v in values):
        return False
    return len(set(values)) == 1


def parse_open_close(working_hours: dict | None) -> tuple[str, str]:
    """Открытие/закрытие для ежедневного графика (или первый заполненный день)."""
    if not working_hours:
        return DEFAULT_OPEN, DEFAULT_CLOSE
    for day in WEEKDAY_KEYS:
        raw = str(working_hours.get(day) or "").strip()
        if not raw:
            continue
        for sep in ("-", "–", "—"):
            if sep in raw:
                left, right = raw.split(sep, 1)
                return (
                    normalize_time(left, fallback=DEFAULT_OPEN),
                    normalize_time(right, fallback=DEFAULT_CLOSE),
                )
    return DEFAULT_OPEN, DEFAULT_CLOSE


def build_working_hours(
    *,
    daily: bool,
    open_time: str = DEFAULT_OPEN,
    close_time: str = DEFAULT_CLOSE,
    per_day: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """
    daily=True → один интервал на все дни.
    daily=False → per_day[day] = {open, close}; пустой день пропускается.
    """
    if daily:
        return daily_working_hours(open_time, close_time)

    out: dict[str, str] = {}
    per_day = per_day or {}
    for day in WEEKDAY_KEYS:
        cfg = per_day.get(day) or {}
        o = (cfg.get("open") or "").strip()
        c = (cfg.get("close") or "").strip()
        if not o and not c:
            continue
        out[day] = range_string(o or open_time, c or close_time)
    return out or daily_working_hours(open_time, close_time)


def format_working_hours_display(working_hours: dict | None) -> str:
    """Человекочитаемая строка для сайта / админки."""
    if not working_hours:
        return "—"
    if is_daily_schedule(working_hours):
        open_t, close_t = parse_open_close(working_hours)
        return f"Ежедневно {open_t}–{close_t}"
    labels = {
        "monday": "Пн",
        "tuesday": "Вт",
        "wednesday": "Ср",
        "thursday": "Чт",
        "friday": "Пт",
        "saturday": "Сб",
        "sunday": "Вс",
    }
    parts = []
    for day in WEEKDAY_KEYS:
        raw = str(working_hours.get(day) or "").strip()
        if raw:
            parts.append(f"{labels[day]}: {raw}")
    return ", ".join(parts) if parts else "—"
