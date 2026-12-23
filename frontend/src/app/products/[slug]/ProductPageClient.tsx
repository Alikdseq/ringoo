'use client';

import type { ReactElement } from 'react';
import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ShoppingCart } from 'lucide-react';
import type { ProductDetail, Store } from '@/types';
import { getStores } from '@/lib/api/services/stores.service';
import { addToCart } from '@/lib/api/services/cart.service';
import { getProductReviews } from '@/lib/api/services/content.service';
import { stripDescriptionHtml } from '@/lib/format-description';
import { Loading } from '@/components/ui/Loading';
import { Button } from '@/components/ui/Button';
import { ProductSpecsTable } from '@/components/features/products/ProductSpecsTable';
import { ProductTabs } from '@/components/features/products/ProductTabs';
import { ProductDetailRecommendations } from '@/components/features/products/ProductDetailRecommendations';
import { ProductRatingStars } from '@/components/features/products/ProductRatingStars';
import { FreeDeliveryBadge } from '@/components/ui/FreeDeliveryBadge';
import { useProduct } from '@/lib/hooks/useProducts';
import { getSpecValue, getSpecValues } from '@/lib/utils/product-specs';
import { Ringik, useRingikIntersectionTrigger } from '@/components/ringik/Ringik';
import { recordRecentlyViewedProduct } from '@/lib/recently-viewed-products';
import { useUiMode } from '@/lib/providers/UiModeProvider';
import { addToCartButtonLabel } from '@/lib/ui-mode/copy';
import { resolveProductDisplayPrice } from '@/lib/product-pricing';
import {
  DualPrice,
  shouldShowLastPriceLabel,
} from '@/components/features/products/DualPrice';
import { mergeColorGroups } from '@/lib/product-colors';
import { ProductColorPicker } from '@/components/features/products/ProductColorPicker';
import { PageContainer } from '@/components/layout/PageContainer';
import { CatalogBackButton } from '@/components/catalog/CatalogBackButton';
import { getApiErrorStatus, getFriendlyErrorMessage } from '@/lib/errors';

const ProductMediaArea = dynamic(
  () =>
    import('@/components/features/products/ProductMediaArea').then(m => ({
      default: m.ProductMediaArea,
    })),
  {
    loading: () => <div className="aspect-square w-full animate-pulse rounded-lg bg-zinc-200" />,
    ssr: false,
  }
);

const StoresMap = dynamic(
  () =>
    import('@/components/features/stores/StoresMap').then(m => ({
      default: m.StoresMap,
    })),
  {
    loading: () => <div className="h-64 w-full animate-pulse rounded-lg bg-zinc-200" />,
    ssr: false,
  }
);

interface ProductPageClientProps {
  slug: string;
  /** Может отсутствовать при SSR-промахе — тогда данные грузятся на клиенте. */
  initialProduct?: ProductDetail;
}

function ProductContent({ product }: { product: ProductDetail }): ReactElement {
  const { mode } = useUiMode();
  const [selectedStoreId, setSelectedStoreId] = useState<string | null>(null);
  const [selectedColorId, setSelectedColorId] = useState<string | null>(null);
  const colorGroups = useMemo(() => mergeColorGroups(product.colors ?? []), [product.colors]);
  const [selectedGroupKey, setSelectedGroupKey] = useState<string | null>(null);

  useEffect(() => {
    if (!colorGroups.length) {
      setSelectedGroupKey(null);
      return;
    }
    const imgs = product.images ?? [];
    const withImg = colorGroups.find(g =>
      g.colorIds.some(id => imgs.some(img => img.color?.id === id))
    );
    setSelectedGroupKey((withImg ?? colorGroups[0]).key);
  }, [product.id, colorGroups, product.images]);

  useEffect(() => {
    void import('@/lib/api/services/analytics.service').then(({ trackCatalogEvent }) => {
      void trackCatalogEvent('card', product.id);
      void trackCatalogEvent('view', product.id);
    });
  }, [product.id]);

  useEffect(() => {
    const group = colorGroups.find(g => g.key === selectedGroupKey);
    setSelectedColorId(group?.colorIds[0] ?? null);
  }, [selectedGroupKey, colorGroups]);

  const displayPrice = useMemo(
    () => resolveProductDisplayPrice(product, selectedColorId),
    [product, selectedColorId]
  );
  const priceRef = useRef<HTMLDivElement>(null);
  const ringik = useRingikIntersectionTrigger(
    priceRef,
    `pdp_price_${product.slug ?? product.id}_v2`,
    {
      bubbleMs: 2000,
      visibleMs: 2600,
      threshold: 0.2,
      rootMargin: '0px 0px -25% 0px',
    }
  );

  const queryClient = useQueryClient();
  const addToCartMutation = useMutation({
    mutationFn: (quantity: number) =>
      addToCart(product.id, quantity, selectedStoreId ?? undefined, selectedColorId ?? undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cart'] });
      void import('@/lib/api/services/analytics.service').then(({ trackCatalogEvent }) => {
        void trackCatalogEvent('cart_add', product.id);
      });
    },
  });

  const { data: storesData } = useQuery({
    queryKey: ['stores', 'active'],
    queryFn: () => getStores({ is_active: true }),
  });

  const { data: reviewsData } = useQuery({
    queryKey: ['product-reviews', product.id],
    queryFn: () => getProductReviews({ product: product.id, page_size: 8 }),
  });
  const productReviews = reviewsData?.results ?? [];

  const stores: Store[] = storesData?.results ?? [];
  const reviewsCount = Number(product.reviews_count ?? 0);
  const ratingValue = Number(product.rating ?? 0);

  const stockList = product.stock ?? [];
  const warehouseAvailable = Math.max(0, Number(product.internal_warehouse_available ?? 0) || 0);
  // ONEC-010: суммируем серии одного магазина (на случай сырых строк без агрегации API).
  const productStores = (() => {
    const byStore = new Map<string, number>();
    for (const stock of stockList) {
      const storeId = stock.store;
      byStore.set(
        storeId,
        (byStore.get(storeId) ?? 0) + (stock.available_quantity ?? 0)
      );
    }
    return stores
      .filter(store => !store.is_warehouse)
      .map(store => {
        const quantity = byStore.get(store.id);
        // Скрываем нулевой / отсутствующий доступный остаток (резерв, ноль, нет данных).
        if (quantity == null || quantity <= 0) return null;
        return { store, quantity };
      })
      .filter((item): item is { store: Store; quantity: number } => Boolean(item));
  })();

  const selectedStoreAvailable =
    selectedStoreId == null
      ? null
      : (productStores.find(item => item.store.id === selectedStoreId)?.quantity ?? 0);

  const hasAnyAvailability =
    productStores.length > 0 || warehouseAvailable > 0;

  const isOutOfStock =
    product.availability_status === 'out_of_stock' ||
    (selectedStoreAvailable !== null && selectedStoreAvailable <= 0);

  const catalogFallback = product.category?.slug
    ? `/catalog/category/${encodeURIComponent(product.category.slug)}`
    : '/catalog';

  return (
    <>
      <Suspense fallback={null}>
        <CatalogBackButton
          variant="floating"
          fallbackHref={catalogFallback}
          className="lg:bottom-8"
        />
      </Suspense>
      <PageContainer wide className="pb-24 py-6 lg:pb-6">
        <div className="flex flex-col gap-6 lg:grid lg:grid-cols-[1fr_1fr] lg:gap-10">
          <div className="min-w-0 w-full overflow-hidden">
            <ProductMediaArea
              product={product}
              selectedGroupKey={selectedGroupKey}
              onActiveColorIdChange={setSelectedColorId}
            />
          </div>

          <div className="w-full min-w-0 max-w-full overflow-hidden rounded-[32px] border border-border bg-white p-4 sm:p-7 lg:w-auto lg:p-10">
            <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-zinc-800">
              {reviewsCount > 0 ? (
                <>
                  <ProductRatingStars value={ratingValue} />
                  <span className="text-sm font-medium text-foreground">
                    {ratingValue.toFixed(1)}
                  </span>
                  <span className="text-xs text-foreground-muted">
                    {reviewsCount}{' '}
                    {reviewsCount === 1 ? 'оценка' : reviewsCount < 5 ? 'оценки' : 'оценок'}
                  </span>
                </>
              ) : (
                <span className="text-xs text-foreground-muted">Пока нет оценок</span>
              )}
            </div>

            <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between lg:gap-6">
              <div className="min-w-0 flex-1">
                <h1 className="min-w-0 break-words text-2xl font-semibold leading-tight tracking-tight text-foreground sm:text-3xl lg:max-w-[28rem] lg:text-5xl">
                  {product.title ?? 'Без названия'}
                </h1>
                {(() => {
                  const blurb =
                    stripDescriptionHtml(product.short_description) ||
                    stripDescriptionHtml(product.description).slice(0, 200);
                  return blurb ? (
                    <p className="mt-2 break-words text-sm text-foreground-muted">{blurb}</p>
                  ) : null;
                })()}
              </div>
              <div
                ref={priceRef}
                className="relative min-w-0 shrink-0 text-left lg:text-right"
                data-seo-price={displayPrice.price ?? ''}
              >
                <DualPrice
                  cashPrice={displayPrice.cash_price}
                  nonCashPrice={displayPrice.non_cash_price}
                  size="pdp"
                  align="right"
                  showLastPriceLabel={shouldShowLastPriceLabel(
                    product.available_quantity_total
                  )}
                />

                <Ringik
                  pose="sitting"
                  placement="absolute"
                  visible={ringik.visible}
                  showMessage={ringik.showMessage}
                  message="Топ за свои деньги!"
                  className="pointer-events-none hidden scale-[1.05] lg:pointer-events-auto lg:absolute lg:-right-6 lg:-top-12 lg:block"
                />
              </div>
            </div>

            <div className="mb-4 rounded-2xl border border-border bg-[#f7f7f7] p-4">
              <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 shrink-0">
                  <p className="text-xs uppercase tracking-wide text-foreground-muted">
                    Устройство
                  </p>
                  <p className="mt-2 inline-flex rounded-full border border-zinc-900 px-3 py-1 text-sm font-medium text-zinc-900">
                    {product.category?.title ?? '—'}
                  </p>
                </div>
                <ProductColorPicker
                  product={product}
                  selectedGroupKey={selectedGroupKey}
                  onSelectGroupKey={setSelectedGroupKey}
                />
              </div>
            </div>

            <FreeDeliveryBadge className="mb-4" size="sm" />

            {(() => {
              const materials = getSpecValues(product, 'Материал');
              if (materials.length === 0) return null;
              return (
                <div className="mb-4">
                  <p className="mb-2 text-sm font-medium text-foreground">Материал</p>
                  <div className="grid gap-2 sm:grid-cols-3">
                    {materials.map((material, i) => (
                      <span
                        key={`${material}-${i}`}
                        className={`rounded-2xl border p-3 text-left text-sm ${
                          i === 0
                            ? 'border-zinc-900 bg-white'
                            : 'border-border bg-[#f7f7f7] text-foreground-muted'
                        }`}
                      >
                        {material}
                      </span>
                    ))}
                  </div>
                </div>
              );
            })()}

            <p
              className="mb-3 text-xs text-foreground-muted"
              data-seo-availability={isOutOfStock ? 'out' : 'in'}
            >
              {isOutOfStock ? 'Нет в наличии' : 'В наличии'}
              {product.sku ? ` • Артикул: ${product.sku}` : ''}
              {product.brand ? ` • Бренд: ${product.brand}` : ''}
            </p>

            <div className="flex flex-col gap-3 sm:flex-row">
              <Button
                fullWidth
                loading={addToCartMutation.isPending}
                onClick={() => addToCartMutation.mutate(1)}
                disabled={isOutOfStock}
              >
                <ShoppingCart className="mr-2 h-4 w-4" />
                {addToCartButtonLabel(mode, isOutOfStock)}
              </Button>
            </div>

            <Link href="/catalog" className="mt-4 inline-flex text-sm text-info hover:underline">
              ← Назад в каталог
            </Link>
          </div>
        </div>

        <ProductSpecsTable product={product} />
        <ProductTabs product={product} />

        <section className="mt-10">
          <h2 className="mb-3 text-lg font-semibold text-foreground">Оценки покупателей</h2>
          {productReviews.length === 0 ? (
            <p className="text-sm text-foreground-muted">
              Оценок пока нет. Оставить оценку можно в карточке выполненного заказа.
            </p>
          ) : (
            <ul className="space-y-3">
              {productReviews.map(review => (
                <li
                  key={review.id}
                  className="rounded-2xl border border-border bg-white p-4"
                >
                  <div className="mb-2 flex flex-wrap items-center gap-2">
                    <ProductRatingStars value={review.rating} size="sm" />
                    <span className="text-sm font-medium text-foreground">
                      {review.author_display || review.name || 'Покупатель'}
                    </span>
                    {review.is_verified_purchase ? (
                      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                        Покупка подтверждена
                      </span>
                    ) : null}
                  </div>
                  {review.comment?.trim() ? (
                    <p className="text-sm text-foreground-muted">{review.comment}</p>
                  ) : (
                    <p className="text-sm text-foreground-subtle">Без комментария</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        {hasAnyAvailability && (
          <section className="mt-10 grid gap-6 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
            <div>
              <h2 className="mb-3 text-lg font-semibold text-foreground">Наличие в магазинах</h2>
              <div className="overflow-hidden rounded-xl border border-border bg-white ">
                <ul className="divide-y divide-border text-sm">
                  {productStores.map(({ store, quantity }) => (
                    <li
                      key={store.id}
                      className={`cursor-pointer px-4 py-3 transition-colors ${
                        selectedStoreId === store.id
                          ? 'bg-zinc-100 '
                          : 'hover:bg-zinc-50 hover:bg-zinc-50'
                      }`}
                      onClick={() => setSelectedStoreId(store.id)}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <p className="font-medium text-foreground">{store.name}</p>
                          <p className="text-xs text-foreground-muted">
                            {store.city}, {store.address}
                          </p>
                        </div>
                        <span className="text-xs text-foreground-muted">
                          {quantity} шт. в наличии
                        </span>
                      </div>
                    </li>
                  ))}
                  {warehouseAvailable > 0 ? (
                    <li className="px-4 py-3" data-testid="internal-warehouse-stock-row">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <p className="font-medium text-foreground">Склад</p>
                          <p className="text-xs text-foreground-muted">
                            Внутренний склад · самовывоз в любом магазине
                          </p>
                        </div>
                        <span className="text-xs text-foreground-muted">
                          {warehouseAvailable} шт. в наличии
                        </span>
                      </div>
                    </li>
                  ) : null}
                </ul>
              </div>
            </div>

            {productStores.length > 0 ? (
              <div>
                <h2 className="mb-3 text-lg font-semibold text-foreground">Магазины на карте</h2>
                <StoresMap
                  stores={productStores.map(item => item.store)}
                  selectedStoreId={selectedStoreId}
                  onSelectStore={setSelectedStoreId}
                />
              </div>
            ) : null}
          </section>
        )}

        <section className="mt-10 grid gap-4">
          <div className="rounded-2xl border border-border bg-card p-5">
            <h3 className="mb-2 text-lg font-semibold text-foreground">Рассрочка</h3>
            <p className="mb-4 text-sm text-foreground-muted">
              Оформите покупку в рассрочку без переплат. Условия и сроки уточняйте у партнёрского
              банка при оформлении заказа.
            </p>
            <Link
              href="/installment"
              className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline"
            >
              Подробнее об условиях рассрочки
            </Link>
          </div>
          <ProductDetailRecommendations product={product} />
        </section>
      </PageContainer>

      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-border bg-white/95 backdrop-blur lg:hidden">
        <div className="mx-auto flex w-full max-w-7xl gap-2 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <Button
            fullWidth
            loading={addToCartMutation.isPending}
            onClick={() => addToCartMutation.mutate(1)}
            disabled={isOutOfStock}
          >
            <ShoppingCart className="mr-2 h-4 w-4" />
            {addToCartButtonLabel(mode, isOutOfStock)}
          </Button>
        </div>
      </div>
    </>
  );
}

export function ProductPageClient({ slug, initialProduct }: ProductPageClientProps): ReactElement {
  const {
    data: product,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useProduct(slug, {
    ...(initialProduct ? { initialData: initialProduct } : {}),
  });

  useEffect(() => {
    if (product) recordRecentlyViewedProduct(product);
  }, [product]);

  if (isLoading && !product) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  const errorStatus = getApiErrorStatus(error);

  // Реальный 404 с клиента — товар отсутствует.
  if ((isError && errorStatus === 404) || (!isLoading && !isError && !product)) {
    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center px-4 text-center">
        <h1 className="mb-2 text-xl font-semibold text-foreground">Товар не найден</h1>
        <p className="mb-4 text-sm text-foreground-muted">
          Возможно, этот товар был удалён или ссылка устарела.
        </p>
        <Link href="/catalog" className="text-sm text-info hover:underline">
          Вернуться в каталог
        </Link>
      </div>
    );
  }

  // 429 / 5xx / сеть — не маскируем под 404.
  if (isError || !product) {
    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center px-4 text-center">
        <h1 className="mb-2 text-xl font-semibold text-foreground">Не удалось загрузить товар</h1>
        <p className="mb-4 max-w-md text-sm text-foreground-muted">
          {getFriendlyErrorMessage(error)}
        </p>
        <Button type="button" onClick={() => refetch()} disabled={isFetching}>
          {isFetching ? 'Загрузка…' : 'Повторить'}
        </Button>
        <Link href="/catalog" className="mt-3 text-sm text-info hover:underline">
          Вернуться в каталог
        </Link>
      </div>
    );
  }

  return <ProductContent product={product} />;
}
