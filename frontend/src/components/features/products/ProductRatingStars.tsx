'use client';

import type { ReactElement } from 'react';
import { Star } from 'lucide-react';
import { cn } from '@/lib/theme/utils';

export function ProductRatingStars({
  value,
  max = 5,
  size = 'md',
  className,
}: {
  value: number;
  max?: number;
  size?: 'sm' | 'md';
  className?: string;
}): ReactElement {
  const v = Math.min(max, Math.max(0, Number.isFinite(value) ? value : 0));
  const full = Math.floor(v);
  const hasHalf = v - full >= 0.5;
  const starClass = size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4';

  return (
    <span
      className={cn('inline-flex items-center gap-0.5', className)}
      aria-label={`Оценка ${v.toFixed(1)} из ${max}`}
    >
      {Array.from({ length: max }, (_, i) => {
        const filled = i < full;
        const half = i === full && hasHalf;
        return (
          <Star
            key={i}
            className={cn(
              starClass,
              filled || half
                ? 'fill-amber-400 text-amber-400'
                : 'fill-zinc-200 text-zinc-200 dark:fill-zinc-700 dark:text-zinc-700'
            )}
            style={half ? { clipPath: 'inset(0 50% 0 0)' } : undefined}
            aria-hidden
          />
        );
      })}
    </span>
  );
}

export function ProductRatingPicker({
  value,
  onChange,
  disabled,
}: {
  value: number;
  onChange: (rating: number) => void;
  disabled?: boolean;
}): ReactElement {
  return (
    <div className="flex items-center gap-1" role="radiogroup" aria-label="Оценка товара">
      {Array.from({ length: 5 }, (_, i) => {
        const star = i + 1;
        const active = star <= value;
        return (
          <button
            key={star}
            type="button"
            role="radio"
            aria-checked={value === star}
            aria-label={`${star} из 5`}
            disabled={disabled}
            onClick={() => onChange(star)}
            className={cn(
              'rounded p-0.5 transition-colors disabled:opacity-60',
              active ? 'text-amber-400' : 'text-zinc-300 hover:text-amber-300'
            )}
          >
            <Star className={cn('h-6 w-6', active && 'fill-amber-400')} aria-hidden />
          </button>
        );
      })}
    </div>
  );
}
