'use client';

import { useMemo } from 'react';
import { AnimatePresence } from 'framer-motion';
import { ShoppingCart } from 'lucide-react';
import Link from 'next/link';
import { useCart, useRemoveCartItem, useUpdateCartItem } from '@/lib/hooks/useCart';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Skeleton } from '@/components/ui/Loading';
import { PlaceholderBlock } from '@/components/ui/PlaceholderBlock';
import { FreeDeliveryHighlight } from '@/components/ui/FreeDeliveryBadge';
import { CartItem } from '@/components/features/cart/CartItem';
import { CURRENCY_SYMBOL } from '@/lib/constants';
import { calcCashPrice, calcNonCashPrice, formatMoneyRu } from '@/lib/product-pricing';
import { getFriendlyErrorMessage } from '@/lib/errors';
import { Ringik } from '@/components/ringik/Ringik';
import { PageContainer } from '@/components/layout/PageContainer';

function sumLines(amounts: string[]): string {
  let kopecks = 0n;
  for (const a of amounts) {
    const [whole, frac = '0'] = calcCashPrice(a).split('.');
    kopecks += BigInt(whole) * 100n + BigInt(frac.padEnd(2, '0').slice(0, 2));
  }
  const rub = kopecks / 100n;
  const kop = kopecks % 100n;
  return `${rub.toString()}.${kop.toString().padStart(2, '0')}`;
}

export default function CartPage() {
  const { data: cart, isLoading, isError, error, refetch } = useCart();
  const updateMutation = useUpdateCartItem();
  const removeMutation = useRemoveCartItem();

  const isEmpty = !cart || cart.items.length === 0;

  const items = useMemo(() => cart?.items ?? [], [cart]);
  const dualTotals = useMemo(() => {
    const cashLines: string[] = [];
    const nonCashLines: string[] = [];
    for (const item of items) {
      const base = item.price_at_add || item.product.price || '0';
      const cash = calcCashPrice(base);
      const nonCash = calcNonCashPrice(base);
      const [cw, cf = '0'] = cash.split('.');
      const [nw, nf = '0'] = nonCash.split('.');
      const cKop = (BigInt(cw) * 100n + BigInt(cf.padEnd(2, '0').slice(0, 2))) * BigInt(item.quantity);
      const nKop = (BigInt(nw) * 100n + BigInt(nf.padEnd(2, '0').slice(0, 2))) * BigInt(item.quantity);
      cashLines.push(`${cKop / 100n}.${(cKop % 100n).toString().padStart(2, '0')}`);
      nonCashLines.push(`${nKop / 100n}.${(nKop % 100n).toString().padStart(2, '0')}`);
    }
    return { cash: sumLines(cashLines), nonCash: sumLines(nonCashLines) };
  }, [items]);

  if (isLoading) {
    return (
      <PageContainer className="py-6">
        <Skeleton className="mb-6 h-8 w-48" />
        <div className="flex flex-col gap-4">
          {[1, 2, 3].map(i => (
            <div key={i} className="flex gap-4 rounded-xl border border-border bg-white p-4">
              <Skeleton className="h-24 w-24 shrink-0 rounded-lg" />
              <div className="min-w-0 flex-1 space-y-2">
                <Skeleton className="h-4 w-3/4" />
                <Skeleton className="h-4 w-1/2" />
                <Skeleton className="h-9 w-28" />
              </div>
            </div>
          ))}
        </div>
      </PageContainer>
    );
  }

  if (isError) {
    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center px-4 text-center">
        <p className="mb-2 text-sm text-danger">{getFriendlyErrorMessage(error)}</p>
        <p className="mb-4 text-xs text-foreground-muted">Не удалось загрузить корзину.</p>
        <div className="flex flex-wrap justify-center gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              void refetch();
            }}
          >
            Повторить
          </Button>
          <Button asChild>
            <Link href="/catalog">В каталог</Link>
          </Button>
        </div>
      </div>
    );
  }

  if (isEmpty) {
    return (
      <div className="relative flex min-h-[60vh] flex-col items-center justify-center px-4 text-center">
        <Ringik
          pose="sad"
          placement="absolute"
          visible
          showMessage
          message="Пусто... Добавь меня!"
          className="top-10"
        />
        <div className="mb-4">
          <ShoppingCart className="mx-auto mb-2 h-10 w-10 text-foreground-subtle" />
        </div>
        <h1 className="mb-2 text-xl font-semibold text-foreground">Ваша корзина пуста</h1>
        <p className="mb-6 max-w-md text-sm text-foreground-muted">
          Найдите интересные товары в каталоге и добавьте их в корзину, чтобы оформить заказ.
        </p>
        <Button asChild>
          <Link href="/catalog">Перейти в каталог</Link>
        </Button>
      </div>
    );
  }

  return (
    <PageContainer className="py-6">
      <h1 className="mb-6 text-2xl font-semibold text-foreground">Корзина</h1>

      <div className="flex flex-col gap-6 lg:flex-row">
        <div className="flex-1 space-y-4">
          <AnimatePresence initial={false}>
            {items.map(item => {
              const handleDecrease = () => {
                if (item.quantity > 1) {
                  updateMutation.mutate({ itemId: item.id, quantity: item.quantity - 1 });
                }
              };

              const handleIncrease = () => {
                updateMutation.mutate({ itemId: item.id, quantity: item.quantity + 1 });
              };

              return (
                <CartItem
                  key={item.id}
                  item={item}
                  onDecrease={handleDecrease}
                  onIncrease={handleIncrease}
                  onRemove={() => removeMutation.mutate(item.id)}
                />
              );
            })}
          </AnimatePresence>
        </div>

        <aside className="w-full space-y-4 lg:sticky lg:top-24 lg:w-80 lg:max-w-sm">
          <Card className="space-y-4">
            <h2 className="text-lg font-semibold text-foreground">Итоги</h2>
            <div className="space-y-3 text-sm">
              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-foreground-muted">Сумма товаров</span>
                  <span className="font-medium text-foreground">
                    {formatMoneyRu(dualTotals.cash)} {CURRENCY_SYMBOL}
                  </span>
                </div>
                <p className="text-right text-[11px] text-foreground-muted">Цена со скидкой</p>
                <div className="flex items-center justify-between">
                  <span className="text-foreground-muted" />
                  <span className="text-sm text-foreground-muted">
                    {formatMoneyRu(dualTotals.nonCash)} {CURRENCY_SYMBOL}
                  </span>
                </div>
              </div>
              {/* B8-011: UI промокода скрыт — validate API есть, но apply к cart/order не подключён
                  и PROMOCODES_ENABLED по умолчанию выкл. Не имитируем скидку на клиенте. */}
            </div>
            <FreeDeliveryHighlight />
            <Button fullWidth asChild>
              <Link href="/checkout">Оформить заказ</Link>
            </Button>
          </Card>
        </aside>
      </div>

      <div className="mt-8 grid gap-4">
        <PlaceholderBlock
          title="Блок: Рекомендованные товары к покупке"
          note="Тут будет кросс-сейл на основе корзины."
        />
      </div>
    </PageContainer>
  );
}
