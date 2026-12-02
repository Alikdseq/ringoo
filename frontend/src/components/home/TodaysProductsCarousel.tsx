'use client';

import { useRef } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import type { Product } from '@/types';
import {
  getTodaysProducts,
  type HomeCollectionResponse,
} from '@/lib/api/services/analytics.service';
import { getFriendlyErrorMessage } from '@/lib/errors';
import { ProductCard } from '@/components/features/products/ProductCard';
import { Ringik, useRingikIntersectionTrigger } from '@/components/ringik/Ringik';
import { useHomePageCopy } from '@/lib/locales/useHomePageCopy';
import { cn } from '@/lib/theme/utils';
import {
  HOME_SECTION_CLASS,
  HOME_SECTION_INNER_CLASS,
  PRODUCT_CARD_GRID_CLASS,
} from '@/lib/theme/spacing';

const DISPLAY_LIMIT = 4;

function ProductCardSkeleton() {
  return (
    <div className="h-full overflow-hidden rounded-[28px] border border-border bg-white">
      <div className="p-5 sm:p-6">
        <div className="relative aspect-square w-full overflow-hidden rounded-[22px] bg-zinc-100" />
      </div>
      <div className="space-y-3 px-5 pb-5 sm:px-6 sm:pb-6">
        <div className="h-4 w-5/6 rounded bg-zinc-100" />
        <div className="h-4 w-3/4 rounded bg-zinc-100" />
        <div className="h-6 w-1/2 rounded bg-zinc-100" />
      </div>
    </div>
  );
}

interface TodaysProductsCarouselProps {
  initialCollection?: HomeCollectionResponse;
}

export function TodaysProductsCarousel({ initialCollection }: TodaysProductsCarouselProps) {
  const home = useHomePageCopy();
  const sectionRef = useRef<HTMLElement>(null);
  const ringik = useRingikIntersectionTrigger(sectionRef, 'home_todays_waving_v2', {
    bubbleMs: 2000,
    visibleMs: 2800,
    threshold: 0.35,
  });

  const query = useQuery({
    queryKey: ['products', 'home', 'todays'],
    queryFn: getTodaysProducts,
    initialData: initialCollection,
    staleTime: 60 * 1000,
  });

  const products: Product[] = (query.data?.results ?? []).slice(0, DISPLAY_LIMIT);
  const isLoading = query.isPending && !initialCollection;
  const mode = query.data?.mode ?? '';
  const collectionFault =
    mode.startsWith('http_') || mode === 'fetch_error'
      ? 'Не удалось загрузить подборку. Обновите страницу или проверьте API.'
      : null;
  const errorText = query.isError
    ? getFriendlyErrorMessage(query.error)
    : collectionFault;

  return (
    <section ref={sectionRef} className={cn('relative', HOME_SECTION_CLASS)}>
      <div className={HOME_SECTION_INNER_CLASS}>
        <div className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-semibold text-foreground sm:text-3xl">
              {home.todayProducts.title}
            </h2>
            <p className="mt-2 text-base text-foreground-muted sm:text-lg">
              {home.todayProducts.subtitle}
            </p>
          </div>
          <Link
            href="/catalog"
            className="text-sm font-medium text-brand hover:underline sm:text-base"
          >
            {home.todayProducts.seeAll}
          </Link>
        </div>

        {isLoading ? (
          <div className={PRODUCT_CARD_GRID_CLASS}>
            {Array.from({ length: DISPLAY_LIMIT }).map((_, i) => (
              <ProductCardSkeleton key={i} />
            ))}
          </div>
        ) : errorText ? (
          <div className="rounded-2xl border border-border bg-white p-6 text-sm text-foreground-muted">
            {errorText}
          </div>
        ) : products.length === 0 ? (
          <div className="rounded-2xl border border-border bg-white p-6 text-sm text-foreground-muted">
            Сейчас нет товаров для отображения.
          </div>
        ) : (
          <div className={PRODUCT_CARD_GRID_CLASS}>
            {products.map((product, index) => (
              <ProductCard
                key={product.id}
                product={product}
                enableTilt
                className={index === DISPLAY_LIMIT - 1 ? 'h-full lg:hidden' : 'h-full'}
              />
            ))}
          </div>
        )}
      </div>

      <Ringik
        pose="waving"
        placement="absolute"
        visible={ringik.visible}
        showMessage={ringik.showMessage}
        message="Листай → тут самое интересное"
        className="left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 scale-[1.15]"
      />
    </section>
  );
}
