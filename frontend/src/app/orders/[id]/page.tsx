'use client';

import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import {
  Package,
  Truck,
  CreditCard,
  User as UserIcon,
  MessageCircle,
  RotateCcw,
} from 'lucide-react';
import type { Order } from '@/types';
import {
  cancelOrder,
  getOrder,
  reorderOrder,
} from '@/lib/api/services/orders.service';
import {
  initiateOrderPayment,
  isOnlinePaymentUiEnabled,
  stashPayAuth,
} from '@/lib/api/services/payments.service';
import { useAuth } from '@/lib/hooks/useAuth';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Loading } from '@/components/ui/Loading';
import { CURRENCY_SYMBOL } from '@/lib/constants';
import { getApiErrorStatus, getFriendlyErrorMessage } from '@/lib/errors';
import { LEGAL_ORG } from '@/lib/legal/constants';
import { isOrderIdParam } from '@/lib/validation/route-params';
import {
  deliveryTypeLabel,
  orderStatusLabel,
  paymentStatusLabel,
  paymentTypeLabel,
} from '@/lib/orders/status-labels';
import { CancelRequestNotice } from '@/components/orders/CancelRequestNotice';
import { OrderItemProductRating } from '@/components/orders/OrderItemProductRating';

function formatDate(date: string): string {
  const d = new Date(date);
  if (Number.isNaN(d.getTime())) return date;
  return d.toLocaleString();
}

function OrderStatusBadge({
  status,
  closureResult,
  deliveryType,
}: {
  status: string;
  closureResult?: string | null;
  deliveryType?: string | null;
}): ReactElement {
  return (
    <span className="inline-flex items-center rounded-full bg-brand-soft px-3 py-1 text-xs font-medium text-brand-muted">
      {orderStatusLabel(status, { closureResult, deliveryType })}
    </span>
  );
}

function OrderDetail({
  order,
  onReorder,
  isReordering,
  onPay,
  isPaying,
  payError,
  onCancel,
  isCancelling,
  cancelError,
}: {
  order: Order;
  onReorder?: () => void;
  isReordering?: boolean;
  onPay?: () => void;
  isPaying?: boolean;
  payError?: string | null;
  onCancel?: () => void;
  isCancelling?: boolean;
  cancelError?: string | null;
}): ReactElement {
  const showPay =
    Boolean(order.can_pay) &&
    isOnlinePaymentUiEnabled() &&
    typeof onPay === 'function';
  const showCancel = Boolean(order.can_cancel) && typeof onCancel === 'function';

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
      <div className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-50">
            Заказ №{order.order_number}
          </h1>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Оформлен {formatDate(order.created_at)}
          </p>
        </div>
        <OrderStatusBadge
          status={order.status}
          closureResult={order.closure_result}
          deliveryType={order.delivery_type}
        />
      </div>

      <div className="mb-6 grid gap-4 md:grid-cols-2">
        <Card>
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            <Package className="h-4 w-4" />
            Сводка заказа
          </div>
          <dl className="space-y-1 text-sm text-zinc-600 dark:text-zinc-300">
            <div className="flex justify-between">
              <dt>Сумма товаров</dt>
              <dd>
                {order.total_amount} {CURRENCY_SYMBOL}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt>Стоимость доставки</dt>
              <dd>
                {order.delivery_cost} {CURRENCY_SYMBOL}
              </dd>
            </div>
          </dl>
        </Card>

        <Card>
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            <UserIcon className="h-4 w-4" />
            Получатель
          </div>
          <div className="space-y-1 text-sm text-zinc-600 dark:text-zinc-300">
            <p>{order.full_name}</p>
            <p>{order.phone}</p>
            {order.email && <p>{order.email}</p>}
            {order.comment && (
              <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
                Комментарий: {order.comment}
              </p>
            )}
          </div>
        </Card>
      </div>

      <div className="mb-6 grid gap-4 md:grid-cols-2">
        <Card>
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            <Truck className="h-4 w-4" />
            Доставка
          </div>
          <div className="space-y-1 text-sm text-zinc-600 dark:text-zinc-300">
            <p>Способ получения: {deliveryTypeLabel(order.delivery_type)}</p>
            {order.store && <p>Магазин: {order.store}</p>}
          </div>
        </Card>

        <Card>
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            <CreditCard className="h-4 w-4" />
            Оплата
          </div>
          <div className="space-y-1 text-sm text-zinc-600 dark:text-zinc-300">
            <p>Способ оплаты: {paymentTypeLabel(order.payment_type)}</p>
            {order.payment_status && (
              <p>
                Статус оплаты:{' '}
                {paymentStatusLabel(order.payment_status, {
                  paymentType: order.payment_type,
                  orderStatus: order.status,
                  closureResult: order.closure_result,
                })}
              </p>
            )}
            {showPay && (
              <div className="pt-3">
                <Button
                  type="button"
                  onClick={onPay}
                  loading={isPaying}
                  disabled={isPaying}
                  className="w-full sm:w-auto"
                >
                  Оплатить
                </Button>
                {payError && (
                  <p className="mt-2 text-sm text-red-600" role="alert">
                    {payError}
                  </p>
                )}
              </div>
            )}
          </div>
        </Card>
      </div>

      <Card className="mb-6">
        <h2 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-50">
          Товары в заказе
        </h2>
        <ul className="divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
          {order.items.map(item => (
            <li key={item.id} className="flex flex-col gap-1 py-3 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium text-zinc-900 dark:text-zinc-50">{item.product_title}</p>
                <p className="text-xs text-zinc-500 dark:text-zinc-400">
                  {item.quantity} × {item.price} {CURRENCY_SYMBOL}
                  {item.color_label ? ` · ${item.color_label}` : ''}
                </p>
                <OrderItemProductRating
                  item={item}
                  orderId={order.id}
                  orderFulfilled={
                    order.status === 'closed' && order.closure_result === 'completed'
                  }
                />
              </div>
              <p className="text-sm font-semibold text-zinc-900 dark:text-zinc-50 sm:pt-0.5">
                {item.item_total} {CURRENCY_SYMBOL}
              </p>
            </li>
          ))}
        </ul>
      </Card>

      <div className="flex flex-col gap-3 sm:flex-row sm:justify-between">
        <div className="flex flex-wrap gap-2">
          {onReorder && (
            <Button
              variant="outline"
              className="flex items-center gap-2"
              onClick={onReorder}
              loading={isReordering}
              disabled={isReordering || isPaying || isCancelling}
            >
              <RotateCcw className="h-4 w-4" />
              Повтор заказа
            </Button>
          )}
          {showCancel && (
            <Button
              variant="outline"
              className="flex items-center gap-2 text-red-700"
              onClick={onCancel}
              loading={isCancelling}
              disabled={isCancelling || isPaying || isReordering}
            >
              Отменить заказ
            </Button>
          )}
          {cancelError && (
            <p className="w-full text-sm text-red-600" role="alert">
              {cancelError}
            </p>
          )}
          <CancelRequestNotice status={order.cancel_request_status} />
          <Button asChild variant="outline">
            <a
              className="inline-flex items-center gap-2"
              href={`mailto:${LEGAL_ORG.email}?subject=${encodeURIComponent(
                `Заказ ${order.order_number}`
              )}`}
            >
              <MessageCircle className="h-4 w-4" />
              Написать на {LEGAL_ORG.email}
            </a>
          </Button>
        </div>
        <div className="flex gap-2 sm:justify-end">
          <Link
            href="/orders"
            className="inline-flex items-center justify-center rounded-full border border-zinc-300 px-5 py-2 text-sm font-medium text-zinc-900 transition-colors hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-100 dark:hover:bg-zinc-900"
          >
            К списку заказов
          </Link>
          <Link
            href="/catalog"
            className="inline-flex items-center justify-center rounded-full bg-[var(--color-brand)] px-5 py-2 text-sm font-medium text-white transition-colors hover:bg-[var(--color-brand-muted)]"
          >
            В каталог
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function OrderDetailPage(): ReactElement {
  const params = useParams<{ id: string }>();
  const rawId = params.id;
  const id = typeof rawId === 'string' ? rawId : '';
  const idValid = isOrderIdParam(id);
  const router = useRouter();
  const { isAuthenticated, isLoading: authLoading, hasToken } = useAuth();
  const [payError, setPayError] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [isRedirectingToPay, setIsRedirectingToPay] = useState(false);

  const queryClient = useQueryClient();
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['order', id],
    queryFn: () => getOrder(id),
    enabled: isAuthenticated && idValid,
    // Не опираться на устаревший can_pay после оплаты в другой вкладке.
    staleTime: 0,
    refetchOnMount: 'always',
    retry: (failureCount, err) => {
      const status = getApiErrorStatus(err);
      if (status === 404 || status === 403 || status === 401) return false;
      return failureCount < 1;
    },
  });

  const reorderMutation = useMutation({
    mutationFn: () => reorderOrder(id),
    onSuccess: result => {
      queryClient.invalidateQueries({ queryKey: ['cart'] });
      if (result.partial && result.skipped?.length) {
        const names = result.skipped
          .slice(0, 3)
          .map(s => s.product_title)
          .join(', ');
        window.alert(
          `В корзину добавлено ${result.added_count} поз. Часть позиций недоступна: ${names}${
            result.skipped.length > 3 ? '…' : ''
          }`
        );
      }
      router.push('/cart');
    },
  });

  const payMutation = useMutation({
    mutationFn: async (order: Order) => {
      const guestToken = order.guest_access_token;
      stashPayAuth(order.id, {
        phone: order.phone,
        order_number: order.order_number,
        guest_token: guestToken,
      });
      return initiateOrderPayment(order.id, {
        phone: order.phone,
        order_number: order.order_number,
        guest_token: guestToken,
      });
    },
    onSuccess: result => {
      const redirectUrl = result.confirmation_url || result.form_url;
      if (!redirectUrl) {
        setPayError('Не получена ссылка на оплату. Попробуйте ещё раз.');
        return;
      }
      setIsRedirectingToPay(true);
      void queryClient.invalidateQueries({ queryKey: ['order', id] });
      window.location.assign(redirectUrl);
    },
    onError: err => {
      setPayError(getFriendlyErrorMessage(err));
      void queryClient.invalidateQueries({ queryKey: ['order', id] });
    },
  });

  const handleReorder = () => {
    reorderMutation.mutate();
  };

  const cancelMutation = useMutation({
    mutationFn: () => cancelOrder(id),
    onSuccess: () => {
      setCancelError(null);
      void queryClient.invalidateQueries({ queryKey: ['order', id] });
      void queryClient.invalidateQueries({ queryKey: ['orders'] });
    },
    onError: err => {
      setCancelError(getFriendlyErrorMessage(err));
    },
  });

  const handlePay = () => {
    if (!data || payMutation.isPending || isRedirectingToPay) return;
    if (!data.can_pay) {
      setPayError('Оплата этого заказа сейчас недоступна.');
      void queryClient.invalidateQueries({ queryKey: ['order', id] });
      return;
    }
    setPayError(null);
    payMutation.mutate(data);
  };

  const handleCancel = () => {
    if (!data || cancelMutation.isPending) return;
    if (!window.confirm('Отменить этот заказ?')) return;
    setCancelError(null);
    cancelMutation.mutate();
  };

  useEffect(() => {
    if (!idValid) {
      router.replace('/orders');
      return;
    }
    if (authLoading) return;
    if (hasToken) return;
    if (!isAuthenticated) {
      router.replace(`/login?next=${encodeURIComponent(`/orders/${id}`)}`);
    }
  }, [authLoading, hasToken, isAuthenticated, router, id, idValid]);

  if (!idValid) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  if (authLoading || !isAuthenticated) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  if (isError || !data) {
    const status = getApiErrorStatus(error);
    const isNotFound = status === 404;
    const isForbidden = status === 403;
    // 404/403: не раскрываем, свой ли это заказ — одна формулировка not-found.
    const title =
      isNotFound || isForbidden || !data
        ? 'Заказ не найден'
        : 'Не удалось загрузить данные заказа';
    const detail =
      isNotFound || isForbidden || !data
        ? 'Проверьте ссылку или откройте заказ из списка. Если заказ оформляли как гость — используйте «Статус заказа».'
        : getFriendlyErrorMessage(error);

    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center px-4 text-center">
        <h1 className="mb-2 text-xl font-semibold text-zinc-900 dark:text-zinc-50">{title}</h1>
        <p className="mb-4 max-w-md text-sm text-zinc-600 dark:text-zinc-300">{detail}</p>
        <div className="flex flex-wrap justify-center gap-2">
          {!isNotFound && !isForbidden ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                void refetch();
              }}
            >
              Повторить
            </Button>
          ) : null}
          <Button asChild>
            <Link href="/orders">К списку заказов</Link>
          </Button>
          <Button asChild variant="outline">
            <Link href="/order-status">Статус заказа</Link>
          </Button>
        </div>
      </div>
    );
  }

  const paying = payMutation.isPending || isRedirectingToPay;

  return (
    <OrderDetail
      order={data}
      onReorder={handleReorder}
      isReordering={reorderMutation.isPending}
      onPay={handlePay}
      isPaying={paying}
      payError={payError}
      onCancel={handleCancel}
      isCancelling={cancelMutation.isPending}
      cancelError={cancelError}
    />
  );
}
