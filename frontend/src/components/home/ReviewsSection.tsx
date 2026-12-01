'use client';

import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, MapPin, Star } from 'lucide-react';
import { TYPOGRAPHY, TYPOGRAPHY_MUTED } from '@/lib/theme/typography';
import { cn } from '@/lib/theme/utils';
import { getRatingsSummary } from '@/lib/api/services/orders.service';

const REVIEW_TAGS = ['обработка', 'магазин', 'продукт', 'подарок', 'сервис'];

function formatReviewDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' });
  } catch {
    return '';
  }
}

export function ReviewsSection() {
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [slideIndex, setSlideIndex] = useState(0);
  const scrollRef = useRef<HTMLDivElement>(null);

  const { data: summary, isLoading } = useQuery({
    queryKey: ['ratings-summary', 'home-reviews'],
    queryFn: getRatingsSummary,
    staleTime: 5 * 60 * 1000,
  });

  const reviews = (summary?.recent ?? []).filter(r => (r.comment || '').trim().length > 0);
  const average = Number(summary?.average ?? 0);
  const count = Number(summary?.count ?? 0);

  const scroll = (dir: 'left' | 'right') => {
    if (!scrollRef.current) return;
    const step = 320;
    scrollRef.current.scrollBy({
      left: dir === 'left' ? -step : step,
      behavior: 'smooth',
    });
    setSlideIndex(i => (dir === 'left' ? Math.max(0, i - 1) : i + 1));
  };

  return (
    <section className="border-t border-border bg-zinc-50 px-4 py-12 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-6xl">
        <h2 className={TYPOGRAPHY.h2 + ' mb-6 text-center uppercase tracking-wide text-foreground'}>
          Отзывы
        </h2>

        <div className="mb-6 flex flex-wrap items-center justify-center gap-4 rounded-xl border border-border bg-white px-4 py-3">
          <div className="flex items-center gap-2">
            <span className="text-2xl font-semibold text-foreground">
              {count > 0 ? average.toFixed(1) : '—'}
            </span>
            <Star className="h-5 w-5 fill-amber-400 text-amber-400" />
            <span className="text-sm text-foreground-muted">
              | {count > 0 ? `${count} отзывов` : 'пока нет отзывов'}
            </span>
          </div>
        </div>

        <div className="mb-6 flex flex-wrap justify-center gap-2">
          {REVIEW_TAGS.map(tag => (
            <button
              key={tag}
              type="button"
              onClick={() => setActiveTag(activeTag === tag ? null : tag)}
              className={cn(
                'rounded-full px-4 py-2 text-sm font-medium transition-colors',
                activeTag === tag
                  ? 'bg-brand text-white'
                  : 'bg-white text-foreground-muted shadow-sm hover:bg-zinc-100'
              )}
            >
              {tag}
            </button>
          ))}
        </div>

        {isLoading ? (
          <p className="py-8 text-center text-sm text-foreground-muted">Загрузка отзывов…</p>
        ) : reviews.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-white px-4 py-10 text-center text-sm text-foreground-muted">
            Отзывов пока нет.
          </p>
        ) : (
          <div className="relative">
            <button
              type="button"
              onClick={() => scroll('left')}
              className="absolute left-0 top-1/2 z-10 -translate-y-1/2 rounded-full bg-white/90 p-2 shadow-md transition-opacity hover:bg-white"
              aria-label="Назад"
            >
              <ChevronLeft className="h-6 w-6 text-foreground" />
            </button>
            <button
              type="button"
              onClick={() => scroll('right')}
              className="absolute right-0 top-1/2 z-10 -translate-y-1/2 rounded-full bg-white/90 p-2 shadow-md transition-opacity hover:bg-white"
              aria-label="Вперёд"
            >
              <ChevronRight className="h-6 w-6 text-foreground" />
            </button>

            <div
              ref={scrollRef}
              className="flex gap-4 overflow-x-auto scroll-smooth py-2 pb-4 [scrollbar-width:none] [-webkit-overflow-scrolling:touch] [&::-webkit-scrollbar]:hidden"
            >
              {reviews.map((r, idx) => (
                <article
                  key={`${r.created_at}-${idx}`}
                  className="min-w-[280px] max-w-[320px] shrink-0 rounded-xl border border-border bg-white p-4 shadow-sm"
                >
                  <div className="mb-2 flex items-center gap-1 text-danger">
                    <MapPin className="h-4 w-4" />
                  </div>
                  <p className={TYPOGRAPHY.bodySmall + ' font-medium text-foreground'}>
                    {r.manager_name || 'Покупатель'}
                  </p>
                  <p className={TYPOGRAPHY_MUTED.bodySmall + ' mt-0.5'}>
                    {formatReviewDate(r.created_at)}
                  </p>
                  <div className="mt-2 flex gap-0.5">
                    {[1, 2, 3, 4, 5].map(i => (
                      <Star
                        key={i}
                        className={cn(
                          'h-4 w-4',
                          i <= r.rating ? 'fill-amber-400 text-amber-400' : 'text-zinc-200'
                        )}
                      />
                    ))}
                  </div>
                  <p className={TYPOGRAPHY_MUTED.bodySmall + ' mt-2 line-clamp-3'}>{r.comment}</p>
                </article>
              ))}
            </div>

            <div className="mt-4 flex justify-center gap-2">
              {reviews.map((_, i) => (
                <span
                  key={i}
                  className={cn(
                    'h-2 w-2 rounded-full transition-colors',
                    i === slideIndex ? 'bg-foreground' : 'bg-zinc-300'
                  )}
                  aria-hidden
                />
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
