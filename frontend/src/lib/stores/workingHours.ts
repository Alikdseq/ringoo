/** Единое форматирование графика магазина (данные из API working_hours). */

export const WEEKDAY_KEYS = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
] as const;

export type WeekdayKey = (typeof WEEKDAY_KEYS)[number];

const DAY_LABELS: Record<WeekdayKey, string> = {
  monday: 'Пн',
  tuesday: 'Вт',
  wednesday: 'Ср',
  thursday: 'Чт',
  friday: 'Пт',
  saturday: 'Сб',
  sunday: 'Вс',
};

export function isDailySchedule(working_hours: Record<string, string> | null | undefined): boolean {
  if (!working_hours) return false;
  const values = WEEKDAY_KEYS.map(k => (working_hours[k] || '').trim()).filter(Boolean);
  if (values.length !== WEEKDAY_KEYS.length) return false;
  return new Set(values).size === 1;
}

/** Человекочитаемая строка: «Ежедневно 10:00–20:00» или по дням. */
export function formatWorkingHours(
  working_hours: Record<string, string> | null | undefined
): string {
  if (!working_hours || Object.keys(working_hours).length === 0) return '—';
  if (isDailySchedule(working_hours)) {
    const raw = (working_hours.monday || '').trim();
    const pretty = raw.replace(/\s*[-–—]\s*/, '–');
    return pretty ? `Ежедневно ${pretty}` : '—';
  }
  return WEEKDAY_KEYS.filter(key => working_hours[key])
    .map(key => `${DAY_LABELS[key]}: ${working_hours[key]}`)
    .join(', ');
}

export function buildDailyWorkingHours(openTime: string, closeTime: string): Record<string, string> {
  const value = `${openTime}-${closeTime}`;
  return Object.fromEntries(WEEKDAY_KEYS.map(k => [k, value]));
}

export function parseOpenClose(
  working_hours: Record<string, string> | null | undefined
): { open: string; close: string } {
  const fallback = { open: '10:00', close: '20:00' };
  if (!working_hours) return fallback;
  for (const key of WEEKDAY_KEYS) {
    const raw = (working_hours[key] || '').trim();
    if (!raw) continue;
    const m = raw.match(/(\d{1,2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2})/);
    if (m) {
      return { open: m[1]!, close: m[2]! };
    }
  }
  return fallback;
}
