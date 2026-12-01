import { describe, expect, it } from 'vitest';
import {
  buildDailyWorkingHours,
  formatWorkingHours,
  isDailySchedule,
  parseOpenClose,
} from './workingHours';

describe('workingHours', () => {
  it('detects daily schedule and formats it', () => {
    const wh = buildDailyWorkingHours('10:00', '20:00');
    expect(isDailySchedule(wh)).toBe(true);
    expect(formatWorkingHours(wh)).toBe('Ежедневно 10:00–20:00');
  });

  it('formats per-day schedule', () => {
    const wh = {
      monday: '10:00-20:00',
      tuesday: '11:00-19:00',
    };
    expect(isDailySchedule(wh)).toBe(false);
    expect(formatWorkingHours(wh)).toContain('Пн:');
    expect(formatWorkingHours(wh)).toContain('Вт:');
  });

  it('parses open/close', () => {
    expect(parseOpenClose(buildDailyWorkingHours('09:30', '21:15'))).toEqual({
      open: '09:30',
      close: '21:15',
    });
  });

  it('treats identical daily schedules as daily', () => {
    const a = buildDailyWorkingHours('10:00', '20:00');
    const b = buildDailyWorkingHours('10:00', '20:00');
    expect(formatWorkingHours(a)).toBe(formatWorkingHours(b));
    expect(isDailySchedule(a)).toBe(true);
  });
});
