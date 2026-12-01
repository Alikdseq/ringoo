'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Star } from 'lucide-react';
import { getManagers } from '@/lib/api/services/stores.service';
import { getOrders, submitOrderRating } from '@/lib/api/services/orders.service';
import { useAuth } from '@/lib/hooks/useAuth';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Loading } from '@/components/ui/Loading';
import { cn } from '@/lib/theme/utils';
import type { Order } from '@/types';

function getRatingErrorMessage(error: unknown): string {
  if (error && typeof error === 'object') {
    const obj = error as { response?: { data?: { detail?: string } }; message?: string };
    if (typeof obj?.response?.data?.detail === 'string') return obj.response.data.detail;
    if (typeof obj?.message === 'string') return obj.message;
  }
  return 'Не удалось отправить оценку.';
}

/** Завершённый заказ: closed + completed (как Order.is_fulfilled на backend). */
function isFulfilledOrder(order: Order): boolean {
  return order.status === 'closed' && order.closure_result === 'completed';
}

function isRateableOrder(order: Order): boolean {
  if (!order.store) return false;
  if (!isFulfilledOrder(order)) return false;
  if (order.has_rating) return false;
  return true;
}

function OrderRateContent() {
  const searchParams = useSearchParams();
  const orderIdFromUrl = searchParams.get('order_id') ?? '';

  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [selectedOrderId, setSelectedOrderId] = useState(orderIdFromUrl);
  const [managerId, setManagerId] = useState('');
  const [rating, setRating] = useState<number>(0);
  const [comment, setComment] = useState('');
  const [success, setSuccess] = useState(false);

  const {
    data: ordersData,
    isLoading: ordersLoading,
    isError: ordersError,
    refetch: refetchOrders,
  } = useQuery({
    queryKey: ['orders', 'rateable-fulfilled'],
    queryFn: () => getOrders({ page_size: 100 }),
    enabled: isAuthenticated,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });

  const {
    data: managers = [],
    isLoading: managersLoading,
    isError: managersError,
    refetch: refetchManagers,
  } = useQuery({
    queryKey: ['managers'],
    queryFn: getManagers,
    enabled: isAuthenticated,
    staleTime: 5 * 60 * 1000,
  });

  const rateableOrders = useMemo(() => {
    const list = ordersData?.results ?? [];
    return list.filter(isRateableOrder);
  }, [ordersData?.results]);

  useEffect(() => {
    if (!selectedOrderId && rateableOrders.length === 1) {
      setSelectedOrderId(rateableOrders[0]!.id);
    }
    if (
      selectedOrderId &&
      rateableOrders.length > 0 &&
      !rateableOrders.some(o => o.id === selectedOrderId)
    ) {
      setSelectedOrderId(rateableOrders[0]?.id ?? '');
    }
  }, [rateableOrders, selectedOrderId]);

  const selectedOrder = useMemo(
    () => rateableOrders.find(o => o.id === selectedOrderId) ?? null,
    [rateableOrders, selectedOrderId]
  );

  const storeManagers = useMemo(() => {
    if (!selectedOrder?.store) return [];
    const storeId = String(selectedOrder.store);
    return managers.filter(m => String(m.store.id) === storeId);
  }, [managers, selectedOrder?.store]);

  useEffect(() => {
    if (storeManagers.length === 1) {
      setManagerId(storeManagers[0]!.id);
      return;
    }
    if (managerId && !storeManagers.some(m => m.id === managerId)) {
      setManagerId('');
    }
  }, [storeManagers, managerId]);

  const mutation = useMutation({
    mutationFn: submitOrderRating,
    onSuccess: () => setSuccess(true),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedOrderId || !managerId || rating < 1) return;
    mutation.mutate({
      order_id: selectedOrderId,
      manager_id: managerId,
      rating,
      comment: comment || undefined,
    });
  };

  if (authLoading) {
    return (
      <div className="flex min-h-[40vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div className="mx-auto w-full max-w-xl px-4 py-10 sm:px-6 lg:px-8">
        <Card className="space-y-4 p-8 text-center">
          <p className="text-lg font-medium text-foreground">
            Оценка менеджера доступна только из личного кабинета после завершения заказа.
          </p>
          <Button asChild>
            <Link href={`/login?next=${encodeURIComponent('/profile')}`}>Войти</Link>
          </Button>
        </Card>
      </div>
    );
  }

  if (success) {
    return (
      <div className="mx-auto w-full max-w-xl px-4 py-10 sm:px-6 lg:px-8">
        <Card className="p-8 text-center">
          <p className="mb-4 text-lg font-medium text-foreground">Спасибо! Ваша оценка учтена.</p>
          <div className="flex flex-col gap-2 sm:flex-row sm:justify-center">
            <Button asChild>
              <Link href="/profile">В личный кабинет</Link>
            </Button>
            <Button asChild variant="outline">
              <Link href="/about">На страницу «О нас»</Link>
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  const noOrders = !ordersLoading && !ordersError && rateableOrders.length === 0;
  const ambiguousManagers =
    Boolean(selectedOrder) &&
    !managersLoading &&
    storeManagers.length > 1 &&
    !managerId;
  const canSubmit =
    Boolean(selectedOrderId) &&
    Boolean(managerId) &&
    rating >= 1 &&
    !mutation.isPending &&
    storeManagers.length > 0 &&
    !ambiguousManagers;

  return (
    <div className="mx-auto w-full max-w-xl px-4 py-10 sm:px-6 lg:px-8">
      <nav
        className="mb-6 flex items-center gap-2 text-sm text-foreground-muted"
        aria-label="Хлебные крошки"
      >
        <Link href="/" className="hover:text-foreground">
          Главная
        </Link>
        <span aria-hidden>/</span>
        <Link href="/profile" className="hover:text-foreground">
          Личный кабинет
        </Link>
        <span aria-hidden>/</span>
        <span className="text-foreground">Оценка менеджера</span>
      </nav>

      <h1 className="mb-2 text-2xl font-semibold text-foreground">Оцените работу менеджера</h1>
      <p className="mb-6 text-sm text-foreground-muted">
        Доступны только ваши завершённые заказы без оценки. Менеджер выбирается из сотрудников
        магазина заказа.
      </p>

      <form onSubmit={handleSubmit}>
        <Card className="space-y-4 p-6">
          {ordersLoading ? (
            <p className="text-sm text-foreground-muted">Загрузка заказов…</p>
          ) : ordersError ? (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              <p className="mb-2">Не удалось загрузить заказы.</p>
              <Button variant="outline" size="sm" onClick={() => refetchOrders()}>
                Повторить
              </Button>
            </div>
          ) : noOrders ? (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
              Нет завершённых заказов, по которым можно оставить отзыв.
              <div className="mt-3 flex flex-wrap gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href="/profile">Личный кабинет</Link>
                </Button>
                <Button asChild variant="outline" size="sm">
                  <Link href="/orders">Мои заказы</Link>
                </Button>
              </div>
            </div>
          ) : (
            <div>
              <label htmlFor="rate-order" className="mb-1 block text-sm text-foreground-muted">
                Заказ <span className="text-danger">*</span>
              </label>
              <select
                id="rate-order"
                value={selectedOrderId}
                onChange={e => setSelectedOrderId(e.target.value)}
                required
                className="w-full rounded-lg border border-border bg-white px-3 py-2 text-sm text-foreground focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:bg-zinc-900"
              >
                <option value="">Выберите заказ</option>
                {rateableOrders.map(o => (
                  <option key={o.id} value={o.id}>
                    {o.order_number}
                  </option>
                ))}
              </select>
            </div>
          )}

          {!noOrders && selectedOrder ? (
            <div>
              <label htmlFor="rate-manager" className="mb-1 block text-sm text-foreground-muted">
                Менеджер магазина заказа <span className="text-danger">*</span>
              </label>
              {managersLoading ? (
                <p className="text-sm text-foreground-muted">Загрузка списка менеджеров…</p>
              ) : managersError ? (
                <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                  <p className="mb-2">Не удалось загрузить список менеджеров.</p>
                  <Button variant="outline" size="sm" onClick={() => refetchManagers()}>
                    Повторить
                  </Button>
                </div>
              ) : storeManagers.length === 0 ? (
                <p className="text-sm text-foreground-muted">
                  Для магазина этого заказа нет активных менеджеров. Отправка недоступна.
                </p>
              ) : storeManagers.length === 1 ? (
                <p className="rounded-lg border border-border bg-zinc-50 px-3 py-2 text-sm text-foreground">
                  {storeManagers[0]!.name}
                </p>
              ) : (
                <select
                  id="rate-manager"
                  value={managerId}
                  onChange={e => setManagerId(e.target.value)}
                  required
                  className="w-full rounded-lg border border-border bg-white px-3 py-2 text-sm text-foreground focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:bg-zinc-900"
                >
                  <option value="">Выберите менеджера</option>
                  {storeManagers.map(m => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              )}
              {ambiguousManagers ? (
                <p className="mt-2 text-sm text-amber-800">
                  В магазине несколько менеджеров — выберите того, кто вас обслуживал.
                </p>
              ) : null}
            </div>
          ) : null}

          {!noOrders ? (
            <>
              <div>
                <span className="mb-2 block text-sm text-foreground-muted">
                  Оценка <span className="text-danger">*</span>
                </span>
                <div className="flex gap-1">
                  {[1, 2, 3, 4, 5].map(v => (
                    <button
                      key={v}
                      type="button"
                      onClick={() => setRating(v)}
                      className={cn(
                        'rounded p-2 transition-colors',
                        rating >= v ? 'text-amber-500' : 'text-zinc-300 hover:text-zinc-400'
                      )}
                      aria-label={`Оценка ${v}`}
                    >
                      <Star className={cn('h-8 w-8', rating >= v && 'fill-current')} />
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label htmlFor="rate-comment" className="mb-1 block text-sm text-foreground-muted">
                  Комментарий (необязательно)
                </label>
                <textarea
                  id="rate-comment"
                  value={comment}
                  onChange={e => setComment(e.target.value)}
                  rows={3}
                  maxLength={2000}
                  className="w-full rounded-lg border border-border bg-white px-3 py-2 text-sm focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:bg-zinc-900"
                />
              </div>
            </>
          ) : null}

          {mutation.isError && (
            <p className="text-sm text-red-600 dark:text-red-400">
              {getRatingErrorMessage(mutation.error)}
            </p>
          )}

          <Button type="submit" disabled={!canSubmit}>
            {mutation.isPending ? 'Отправка…' : 'Отправить оценку'}
          </Button>
        </Card>
      </form>
    </div>
  );
}

export default function OrderRatePage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[40vh] items-center justify-center">
          <div className="h-12 w-12 animate-spin rounded-full border-2 border-[var(--color-brand)] border-t-transparent" />
        </div>
      }
    >
      <OrderRateContent />
    </Suspense>
  );
}
