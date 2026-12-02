'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import type { Product } from '@/types';
import {
  getPopularNow,
  type HomeCollectionResponse,
} from '@/lib/api/services/analytics.service';
import { getFriendlyErrorMessage } from '@/lib/errors';
import { ProductCard } from '@/components/features/products/ProductCard';
import { Button } from '@/components/ui/Button';
import {
  HOME_SECTION_CLASS,
  HOME_SECTION_INNER_CLASS,
  PRODUCT_CARD_GRID_CLASS,
} from '@/lib/theme/spacing';

interface PopularNowSectionProps {
  initialCollection?: HomeCollectionResponse;
}

export function PopularNowSection({ initialCollection }: PopularNowSectionProps) {
  const query = useQuery({
    queryKey: ['products', 'home', 'popular-now'],
    queryFn: getPopularNow,
    initialData: initialCollection,
    staleTime: 60 * 1000,
  });

  const products: Product[] = (query.data?.results ?? []).slice(0, 3);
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
    <section className={HOME_SECTION_CLASS}>
      <div className={HOME_SECTION_INNER_CLASS}>
        <div className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-semibold text-foreground sm:text-3xl">
              Популярное сейчас
            </h2>
            <p className="mt-2 text-base text-foreground-muted sm:text-lg">
              Подборка по реальному интересу покупателей.
            </p>
          </div>
          <Link
            href="/catalog"
            className="text-sm font-medium text-brand hover:underline sm:text-base"
          >
            Смотреть всё
          </Link>
        </div>

        {isLoading ? (
          <div className={PRODUCT_CARD_GRID_CLASS}>
            {Array.from({ length: 3 }).map((_, idx) => (
              <div
                key={idx}
                className="h-[360px] animate-pulse rounded-[28px] border border-border bg-white"
              />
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
            {products.map(product => (
              <ProductCard key={product.id} product={product} enableTilt className="h-full" />
            ))}
          </div>
        )}

        <div className="mt-8 flex justify-center">
          <Button asChild type="button" variant="secondary">
            <Link href="/catalog">Больше в каталоге</Link>
          </Button>
        </div>
      </div>
    </section>
  );
}
