'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronLeft, ChevronRight } from 'lucide-react';
import Link from 'next/link';
import type { Store } from '@/types';
import { useCart } from '@/lib/hooks/useCart';
import { updateMarketingOptIn } from '@/lib/api/services/auth.service';
import { createOrder, type CreateOrderPayload } from '@/lib/api/services/orders.service';
import {
  initiateOrderPayment,
  isOnlinePaymentUiEnabled,
  stashPayAuth,
} from '@/lib/api/services/payments.service';
import { getFriendlyErrorMessage } from '@/lib/errors';
import {
  buildCheckoutAttemptFingerprint,
  resolveCheckoutIdempotencyKey,
} from '@/lib/orders/checkout-idempotency';
import { resolveCashCheckoutSuccessPath } from '@/lib/orders/checkout-success-path';
import { getProductStock, getStores } from '@/lib/api/services/stores.service';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Input } from '@/components/ui/Input';
import { Loading } from '@/components/ui/Loading';
import { FreeDeliveryBadge } from '@/components/ui/FreeDeliveryBadge';
import { StoreSelector } from '@/components/features/stores/StoreSelector';
import { AddressAutocomplete } from '@/components/features/maps/AddressAutocomplete';
import { CURRENCY_SYMBOL } from '@/lib/constants';
import {
  formatMoneyRu,
  unitPriceForPayment,
} from '@/lib/product-pricing';
import { useAuth } from '@/lib/hooks/useAuth';
import { getAddresses } from '@/lib/api/services/addresses.service';
import { mergeCheckoutFromUser } from '@/lib/user-profile-form';
import { ConsentCheckboxes } from '@/components/legal/ConsentCheckboxes';
import { PageContainer } from '@/components/layout/PageContainer';
import { paymentTypeLabel } from '@/lib/orders/status-labels';
import type { Order } from '@/types';

type DeliveryType = 'pickup' | 'delivery';
/** Новые заказы: cash / card_on_delivery / online. bank_transfer только в истории. */
type PaymentType = 'cash' | 'card_on_delivery' | 'online';

interface DeliveryFormState {
  fullName: string;
  phone: string;
  email: string;
  deliveryType: DeliveryType;
  storeId: string | null;
  city: string;
  addressLine: string;
  comment: string;
  /** Координаты выбранного адреса (из автодополнения). */
  deliveryCoordinates?: { lat: number; lon: number } | null;
}

interface PaymentFormState {
  paymentType: PaymentType | null;
}

interface DeliveryErrors {
  fullName?: string;
  phone?: string;
  storeId?: string;
  city?: string;
  addressLine?: string;
}

/**
 * Поля для API: после normalize на бэкенде должны остаться непустые city, street, house.
 * Город — из поля формы или из первой части адреса «Город, улица, дом, …», если город не ввели отдельно.
 */
function resolveDeliveryAddressForApi(d: DeliveryFormState): {
  city: string;
  street: string;
  house: string;
  apartment: string | null;
} {
  const line = d.addressLine.trim();
  const cityField = d.city.trim();
  const parts = line
    .split(',')
    .map(s => s.trim())
    .filter(Boolean);

  if (cityField) {
    return {
      city: cityField,
      street: parts[0] || line,
      house: parts[1] || (line ? '—' : ''),
      apartment: parts.length >= 3 ? parts[2] : null,
    };
  }
  if (parts.length >= 3) {
    return {
      city: parts[0],
      street: parts[1],
      house: parts[2],
      apartment: parts.length >= 4 ? parts[3] : null,
    };
  }
  return {
    city: '',
    street: parts[0] || line,
    house: parts[1] || (line ? '—' : ''),
    apartment: parts.length >= 3 ? parts[2] : null,
  };
}

interface PaymentErrors {
  paymentType?: string;
}

const STEPS = ['Корзина', 'Способ получения', 'Оплата', 'Подтверждение'] as const;

export default function CheckoutPage() {
  const [currentStep, setCurrentStep] = useState(0);

  const { data: cart, isLoading, isError, error: cartError, refetch: refetchCart } = useCart();

  const [delivery, setDelivery] = useState<DeliveryFormState>({
    fullName: '',
    phone: '',
    email: '',
    deliveryType: 'pickup',
    storeId: null,
    city: '',
    addressLine: '',
    comment: '',
    deliveryCoordinates: null,
  });

  const [payment, setPayment] = useState<PaymentFormState>({
    paymentType: null,
  });

  const [deliveryErrors, setDeliveryErrors] = useState<DeliveryErrors>({});
  const [paymentErrors, setPaymentErrors] = useState<PaymentErrors>({});
  const [consentPersonalData, setConsentPersonalData] = useState(false);
  /** Акцепт оферты — отдельно от согласия на ПДн (ст. 9 152-ФЗ) */
  const [consentOffer, setConsentOffer] = useState(false);
  /** Согласие на рассылку — отдельный чекбокс, по умолчанию не отмечен */
  const [consentNewsletter, setConsentNewsletter] = useState(false);
  const [consentError, setConsentError] = useState<string | null>(null);
  /** Пока уходим на ЮKassa — не показывать «пустая корзина» после invalidate. */
  const [isRedirectingToPay, setIsRedirectingToPay] = useState(false);
  /** B8-004: один idempotency key на логическую попытку (не на каждый клик). */
  const idempotencyKeyRef = useRef<string | null>(null);
  const idempotencyFingerprintRef = useRef<string | null>(null);
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isAuthenticated, user } = useAuth();

  const { data: addressesData } = useQuery({
    queryKey: ['addresses'],
    queryFn: getAddresses,
    enabled: isAuthenticated,
    staleTime: 5 * 60 * 1000,
  });

  const defaultAddress = useMemo(() => {
    const list = Array.isArray(addressesData) ? addressesData : [];
    return list.find(a => a.is_default) ?? list[0];
  }, [addressesData]);

  useEffect(() => {
    if (!isAuthenticated || !user) return;
    setDelivery(prev => mergeCheckoutFromUser(prev, user, defaultAddress));
  }, [isAuthenticated, user, defaultAddress]);

  type CheckoutMutationResult = {
    order: Order;
    redirectUrl: string | null;
  };

  type CheckoutMutationError = Error & { orderId?: string; priceChanged?: boolean };
  const [acceptPriceChanges, setAcceptPriceChanges] = useState(false);
  const [priceChangeNotice, setPriceChangeNotice] = useState<string | null>(null);

  const createOrderMutation = useMutation({
    /**
     * Заказ и (для online) платёж — в одном mutationFn:
     * isPending закрывает оба шага, нет гонки с пустой корзиной после invalidate.
     */
    mutationFn: async (payload: {
      data: CreateOrderPayload;
      idempotencyKey: string;
      consentNewsletter: boolean;
    }): Promise<CheckoutMutationResult> => {
      let order;
      try {
        order = await createOrder(payload.data, {
          idempotencyKey: payload.idempotencyKey,
        });
        setPriceChangeNotice(null);
        setAcceptPriceChanges(false);
      } catch (err) {
        const payloadData = (err as { response?: { data?: Record<string, unknown> } })
          ?.response?.data;
        const codeVal = payloadData?.code;
        const priceChanged =
          codeVal === 'price_changed' ||
          (Array.isArray(codeVal) && codeVal.includes('price_changed')) ||
          payloadData?.price_changes != null;
        if (priceChanged) {
          const newTotal = payloadData?.new_total_amount;
          const detail = payloadData?.detail;
          const msg = Array.isArray(detail)
            ? detail.join(' ')
            : typeof detail === 'string'
              ? detail
              : 'Цены изменились. Подтвердите новый итог.';
          setPriceChangeNotice(
            typeof newTotal === 'string' ? `${msg} Новый итог: ${newTotal} ₽` : msg
          );
          const wrapped: CheckoutMutationError = Object.assign(new Error(msg), {
            priceChanged: true,
          });
          throw wrapped;
        }
        throw err;
      }

      if (payload.data.payment_type !== 'online') {
        return { order, redirectUrl: null };
      }

      try {
        if (!isOnlinePaymentUiEnabled()) {
          throw new Error('Онлайн-оплата временно недоступна.');
        }
        const phone = payload.data.phone;
        const orderNumber = order.order_number;
        const guestToken = order.guest_access_token;
        stashPayAuth(order.id, {
          phone,
          order_number: orderNumber,
          guest_token: guestToken,
        });
        const pay = await initiateOrderPayment(order.id, {
          phone,
          order_number: orderNumber,
          guest_token: guestToken,
        });
        const redirectUrl = pay.confirmation_url || pay.form_url;
        if (!redirectUrl) {
          throw new Error('Не получена ссылка на оплату. Попробуйте ещё раз.');
        }
        return { order, redirectUrl };
      } catch (err) {
        const message =
          err instanceof Error ? err.message : getFriendlyErrorMessage(err);
        const wrapped: CheckoutMutationError = Object.assign(new Error(message), {
          orderId: order.id,
        });
        throw wrapped;
      }
    },
    onSuccess: async (result, variables) => {
      if (isAuthenticated && variables.consentNewsletter) {
        try {
          await updateMarketingOptIn(true);
        } catch {
          /* согласие не критично для завершения заказа */
        }
      }

      // Инвалидация после готовности redirect — иначе checkout мигает «пустая корзина».
      if (result.redirectUrl) {
        setIsRedirectingToPay(true);
        idempotencyKeyRef.current = null;
        idempotencyFingerprintRef.current = null;
        queryClient.invalidateQueries({ queryKey: ['cart'] });
        queryClient.invalidateQueries({ queryKey: ['orders'] });
        window.location.assign(result.redirectUrl);
        return;
      }

      queryClient.invalidateQueries({ queryKey: ['cart'] });
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      // Успех → следующая попытка checkout получит новый ключ.
      idempotencyKeyRef.current = null;
      idempotencyFingerprintRef.current = null;

      // B8-001: гость не должен попадать на auth-only getOrder.
      // guest_access_token — только в sessionStorage (не в URL).
      const order = result.order;
      if (order.guest_access_token && order.order_number && order.phone) {
        stashPayAuth(order.id, {
          phone: order.phone,
          order_number: order.order_number,
          guest_token: order.guest_access_token,
        });
      }

      router.push(
        resolveCashCheckoutSuccessPath({
          isAuthenticated,
          orderId: order.id,
          orderNumber: order.order_number,
        })
      );
    },
    onError: error => {
      const orderId = (error as CheckoutMutationError).orderId;
      if (!orderId) return;
      // Заказ создан, но оплата не стартовала — корзина для online сохранена на backend.
      queryClient.invalidateQueries({ queryKey: ['cart'] });
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      router.push(`/orders/${orderId}/payment/fail`);
    },
  });

  const checkoutBusy = createOrderMutation.isPending || isRedirectingToPay;

  const items = useMemo(() => cart?.items ?? [], [cart]);
  /**
   * Итог витрины: от базовой цены корзины × способ оплаты.
   * Финальную сумму всё равно пересчитает backend при создании заказа.
   */
  const cartTotal = useMemo(() => {
    if (!items.length) return 0;
    let sum = 0;
    for (const item of items) {
      const base = item.price_at_add || item.product.price || '0';
      const unit = unitPriceForPayment(
        base,
        payment.paymentType,
        Boolean(item.product.is_serial)
      );
      sum += Number(unit) * item.quantity;
    }
    return sum;
  }, [items, payment.paymentType]);

  const { data: storesData } = useQuery({
    queryKey: ['stores', 'active'],
    queryFn: () => getStores({ is_active: true }),
  });
  const stores: Store[] = storesData?.results ?? [];

  const cartProductIds = useMemo(
    () => [...new Set(items.map(i => i.product.id))],
    [items]
  );
  const stockQueries = useQueries({
    queries: cartProductIds.map(productId => ({
      queryKey: ['product-stock', productId] as const,
      queryFn: () => getProductStock(productId),
      enabled: cartProductIds.length > 0,
      staleTime: 30_000,
    })),
  });
  const storesWithoutFullCartStock = useMemo(() => {
    if (!stores.length || !items.length) return [] as string[];
    if (stockQueries.some(q => q.isLoading || q.isError)) return [] as string[];
    const qtyByProduct = new Map<string, number>();
    for (const item of items) {
      qtyByProduct.set(
        item.product.id,
        (qtyByProduct.get(item.product.id) ?? 0) + item.quantity
      );
    }
    const stockByProduct = new Map<
      string,
      Awaited<ReturnType<typeof getProductStock>>
    >();
    cartProductIds.forEach((id, idx) => {
      stockByProduct.set(
        id,
        stockQueries[idx]?.data ?? { results: [], internalWarehouseAvailable: 0 }
      );
    });
    const disabled: string[] = [];
    for (const store of stores) {
      let ok = true;
      for (const [productId, need] of qtyByProduct) {
        const stock = stockByProduct.get(productId);
        const rows = stock?.results ?? [];
        const local = rows
          .filter(r => r.store === store.id)
          .reduce((sum, r) => sum + (r.available_quantity ?? 0), 0);
        // Stage 5: Ватутина может добирать остаток с внутреннего склада.
        const withTransfer =
          store.slug === 'vatutina-33'
            ? local + (stock?.internalWarehouseAvailable ?? 0)
            : local;
        if (withTransfer < need) {
          ok = false;
          break;
        }
      }
      if (!ok) disabled.push(store.id);
    }
    return disabled;
  }, [stores, items, stockQueries, cartProductIds]);

  const vatutinaNeedsTransfer = useMemo(() => {
    const vatutina = stores.find(s => s.slug === 'vatutina-33');
    if (!vatutina || delivery.storeId !== vatutina.id) return false;
    if (stockQueries.some(q => q.isLoading || q.isError)) return false;
    for (const item of items) {
      const stock = stockQueries[cartProductIds.indexOf(item.product.id)]?.data;
      const local =
        stock?.results
          ?.filter(r => r.store === vatutina.id)
          .reduce((sum, r) => sum + (r.available_quantity ?? 0), 0) ?? 0;
      if (local < item.quantity) return true;
    }
    return false;
  }, [stores, delivery.storeId, items, stockQueries, cartProductIds]);

  useEffect(() => {
    if (delivery.storeId && storesWithoutFullCartStock.includes(delivery.storeId)) {
      setDelivery(prev => ({ ...prev, storeId: null }));
    }
  }, [delivery.storeId, storesWithoutFullCartStock]);

  const validateDeliveryStep = (): boolean => {
    const errors: DeliveryErrors = {};
    if (!delivery.fullName.trim()) {
      errors.fullName = 'Укажите ФИО получателя';
    }
    if (!delivery.phone.trim()) {
      errors.phone = 'Укажите телефон';
    }
    if (!delivery.storeId) {
      errors.storeId =
        delivery.deliveryType === 'pickup'
          ? 'Выберите магазин для самовывоза'
          : 'Выберите магазин комплектации, где все товары есть в наличии';
    }
    if (delivery.deliveryType === 'delivery') {
      if (!delivery.addressLine.trim()) {
        errors.addressLine = 'Укажите адрес доставки';
      } else {
        const addr = resolveDeliveryAddressForApi(delivery);
        if (!addr.city.trim()) {
          errors.city = 'Укажите город или полный адрес через запятую: город, улица, дом';
        }
        if (!addr.street.trim() || !addr.house.trim()) {
          errors.addressLine = errors.addressLine ?? 'Укажите улицу и дом (можно через запятую)';
        }
      }
    }
    setDeliveryErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const validatePaymentStep = (): boolean => {
    const errors: PaymentErrors = {};
    if (!payment.paymentType) {
      errors.paymentType = 'Выберите способ оплаты';
    }
    setPaymentErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const canGoNext = (): boolean => {
    if (!cart || items.length === 0) return false;
    if (currentStep === 0) return true;
    if (currentStep === 1) return validateDeliveryStep();
    if (currentStep === 2) return validatePaymentStep();
    return true;
  };

  const handleNext = () => {
    if (!canGoNext()) return;
    setCurrentStep(prev => Math.min(prev + 1, STEPS.length - 1));
  };

  const handlePrev = () => {
    setCurrentStep(prev => Math.max(prev - 1, 0));
  };

  const handleSubmit = () => {
    if (checkoutBusy) return;
    setConsentError(null);
    if (!validateDeliveryStep() || !validatePaymentStep()) return;
    if (!consentPersonalData || !consentOffer) {
      setConsentError(
        'Чтобы оформить заказ, отметьте согласие на обработку персональных данных и условия оферты'
      );
      return;
    }
    const deliveryAddress =
      delivery.deliveryType === 'delivery'
        ? (() => {
            const a = resolveDeliveryAddressForApi(delivery);
            const out: Record<string, string | null> = {
              city: a.city,
              street: a.street,
              house: a.house,
            };
            if (a.apartment?.trim()) out.apartment = a.apartment.trim();
            return out;
          })()
        : {};
    // Позиции с клиента обязательны при from_cart: иначе на API пустая session-корзина → 400
    // (разные origin / cookie). Суммы и цены пересчитывает бэкенд из каталога.
    const payload = {
      from_cart: true,
      full_name: delivery.fullName.trim(),
      phone: delivery.phone.trim(),
      email: delivery.email.trim() || null,
      delivery_type: delivery.deliveryType,
      delivery_address: deliveryAddress,
      // Магазин обязателен и для самовывоза, и для доставки (точка комплектации с наличием).
      store: delivery.storeId?.trim() ? delivery.storeId.trim() : null,
      payment_type: payment.paymentType!,
      items: items.map(item => ({
        product_id: item.product.id,
        quantity: item.quantity,
        color_id: item.color?.id || null,
        expected_unit_price: unitPriceForPayment(
          item.price_at_add || item.product.price || '0',
          payment.paymentType,
          Boolean(item.product.is_serial)
        ),
      })),
      total_amount: String(cartTotal.toFixed(2)),
      delivery_cost: '0',
      bonus_used: '0',
      comment: delivery.comment.trim() || null,
      consent_personal_data: true,
      consent_offer: true,
      consent_marketing: consentNewsletter,
      accept_price_changes: acceptPriceChanges,
    };
    // B8-004: повторный клик / timeout retry с тем же fingerprint → тот же ключ.
    const fingerprint = buildCheckoutAttemptFingerprint({
      cartId: cart?.id ?? null,
      paymentType: payment.paymentType,
      storeId: delivery.storeId,
      deliveryType: delivery.deliveryType,
      phone: delivery.phone,
      fullName: delivery.fullName,
      itemKeys: items.map(
        i => `${i.product.id}:${i.quantity}:${i.color?.id ?? ''}`
      ),
      acceptPriceChanges,
    });
    const resolved = resolveCheckoutIdempotencyKey({
      fingerprint,
      lastFingerprint: idempotencyFingerprintRef.current,
      currentKey: idempotencyKeyRef.current,
    });
    idempotencyKeyRef.current = resolved.key;
    idempotencyFingerprintRef.current = resolved.fingerprint;

    createOrderMutation.mutate({
      data: payload,
      idempotencyKey: resolved.key,
      consentNewsletter,
    });
  };

  if (isLoading || checkoutBusy) {
    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center gap-3 px-4 text-center">
        <Loading />
        {checkoutBusy ? (
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            {isRedirectingToPay
              ? 'Переходим к оплате…'
              : payment.paymentType === 'online'
                ? 'Создаём заказ и платёж…'
                : 'Оформляем заказ…'}
          </p>
        ) : null}
      </div>
    );
  }

  // B8-012: error ≠ empty — разные сообщения и действия.
  if (isError && !checkoutBusy) {
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center px-4 text-center">
        <p className="mb-2 text-sm text-red-600 dark:text-red-400">
          {getFriendlyErrorMessage(cartError)}
        </p>
        <p className="mb-4 text-sm text-zinc-600 dark:text-zinc-300">
          Не удалось загрузить корзину для оформления заказа.
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              void refetchCart();
            }}
          >
            Повторить
          </Button>
          <Button asChild>
            <Link href="/cart">Вернуться в корзину</Link>
          </Button>
        </div>
      </div>
    );
  }

  if ((!cart || items.length === 0) && !checkoutBusy) {
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center px-4 text-center">
        <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-300">
          Корзина пуста. Добавьте товары, чтобы оформить заказ.
        </p>
        <Button asChild>
          <Link href="/catalog">В каталог</Link>
        </Button>
      </div>
    );
  }

  return (
    <PageContainer className="pb-28 py-6 lg:pb-6">
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-50">
          Оформление заказа
        </h1>
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          Шаг {currentStep + 1} из {STEPS.length}
        </p>
      </div>

      {/* Вернуться к покупкам — корзина сохраняется */}
      <div className="mb-4">
        <Link
          href="/catalog"
          className="inline-flex items-center gap-1 text-sm text-[var(--color-brand)] hover:underline"
        >
          <ChevronLeft className="h-4 w-4" />
          Вернуться к покупкам
        </Link>
      </div>

      {/* Stepper */}
      <div className="mb-6 flex flex-wrap items-center gap-2 sm:gap-4">
        {STEPS.map((label, index) => {
          const isActive = index === currentStep;
          const isCompleted = index < currentStep;
          return (
            <div key={label} className="flex items-center gap-2">
              <div
                className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-medium ${
                  isCompleted
                    ? 'bg-[--color-brand] text-white'
                    : isActive
                      ? 'border-2 border-[--color-brand] bg-white text-[--color-brand]'
                      : 'border border-zinc-300 bg-white text-zinc-500'
                }`}
              >
                {isCompleted ? <Check className="h-4 w-4" /> : index + 1}
              </div>
              <span
                className={`text-sm ${
                  isActive
                    ? 'font-semibold text-zinc-900 dark:text-zinc-50'
                    : 'text-zinc-500 dark:text-zinc-400'
                }`}
              >
                {label}
              </span>
              {index < STEPS.length - 1 && (
                <div className="mx-1 h-px w-8 bg-zinc-200 dark:bg-zinc-800" />
              )}
            </div>
          );
        })}
      </div>

      <div className="flex flex-col gap-6 lg:flex-row">
        {/* Left: step content */}
        <div className="flex-1 space-y-4">
          {currentStep === 0 && (
            <Card className="space-y-3">
              <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                Шаг 1. Корзина
              </h2>
              <p className="text-sm text-zinc-600 dark:text-zinc-400">
                Проверьте состав заказа. Изменить количество или удалить товары можно на странице
                корзины.
              </p>
              <ul className="divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                {items.map(item => (
                  <li key={item.id} className="flex items-center justify-between gap-2 py-2">
                    <div>
                      <p className="font-medium text-zinc-900 dark:text-zinc-50">
                        {item.product.title}
                      </p>
                      <p className="text-xs text-zinc-500 dark:text-zinc-400">
                        {item.quantity} ×{' '}
                        {formatMoneyRu(
                          unitPriceForPayment(
                            item.price_at_add || item.product.price || '0',
                            payment.paymentType,
                            Boolean(item.product.is_serial)
                          )
                        )}
                        &nbsp;{CURRENCY_SYMBOL}
                      </p>
                    </div>
                    <p className="whitespace-nowrap text-sm font-semibold text-zinc-900 dark:text-zinc-50">
                      {formatMoneyRu(
                        (
                          Number(
                            unitPriceForPayment(
                              item.price_at_add || item.product.price || '0',
                              payment.paymentType,
                              Boolean(item.product.is_serial)
                            )
                          ) * item.quantity
                        ).toFixed(2)
                      )}
                      &nbsp;{CURRENCY_SYMBOL}
                    </p>
                  </li>
                ))}
              </ul>
              <div className="flex flex-wrap gap-2">
                <Button
                  asChild
                  variant="outline"
                  size="sm"
                  className="min-h-[44px] min-w-[44px] touch-manipulation sm:min-h-0 sm:min-w-0"
                >
                  <Link href="/cart">Перейти к корзине</Link>
                </Button>
                <Button
                  asChild
                  variant="ghost"
                  size="sm"
                  className="min-h-[44px] touch-manipulation sm:min-h-0"
                >
                  <Link href="/catalog">Вернуться к покупкам</Link>
                </Button>
              </div>
            </Card>
          )}

          {currentStep === 1 && (
            <Card className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                  Шаг 2. Способ получения
                </h2>
                <FreeDeliveryBadge size="sm" />
              </div>

              {/* Контакты */}
              <div className="space-y-3">
                <div>
                  <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                    ФИО получателя
                  </label>
                  <Input
                    value={delivery.fullName}
                    onChange={e =>
                      setDelivery(prev => ({
                        ...prev,
                        fullName: e.target.value,
                      }))
                    }
                    placeholder="Иванов Иван Иванович"
                  />
                  {deliveryErrors.fullName && (
                    <p className="mt-1 text-xs text-red-600">{deliveryErrors.fullName}</p>
                  )}
                </div>
                <div className="flex flex-col gap-3 sm:flex-row">
                  <div className="flex-1">
                    <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                      Телефон
                    </label>
                    <Input
                      type="tel"
                      inputMode="tel"
                      autoComplete="tel"
                      value={delivery.phone}
                      onChange={e =>
                        setDelivery(prev => ({
                          ...prev,
                          phone: e.target.value,
                        }))
                      }
                      placeholder="+7 777 123 45 67"
                    />
                    {deliveryErrors.phone && (
                      <p className="mt-1 text-xs text-red-600">{deliveryErrors.phone}</p>
                    )}
                  </div>
                  <div className="flex-1">
                    <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                      Email (необязательно)
                    </label>
                    <Input
                      value={delivery.email}
                      onChange={e =>
                        setDelivery(prev => ({
                          ...prev,
                          email: e.target.value,
                        }))
                      }
                      placeholder="you@example.com"
                    />
                  </div>
                </div>
              </div>

              {/* Способ получения */}
              <div>
                <label className="mb-2 block text-sm text-zinc-600 dark:text-zinc-400">
                  Способ получения
                </label>
                <div className="flex flex-wrap gap-2 text-sm">
                  <button
                    type="button"
                    className={`min-h-[44px] touch-manipulation rounded-full border px-4 py-2 text-sm active:scale-[0.98] lg:min-h-0 ${
                      delivery.deliveryType === 'pickup'
                        ? 'border-[--color-brand] bg-[--color-brand-soft] text-[--color-brand]'
                        : 'border-zinc-300 text-zinc-700 dark:border-zinc-700 dark:text-zinc-300'
                    }`}
                    onClick={() =>
                      setDelivery(prev => ({
                        ...prev,
                        deliveryType: 'pickup',
                      }))
                    }
                  >
                    Самовывоз
                  </button>
                  <button
                    type="button"
                    className={`min-h-[44px] touch-manipulation rounded-full border px-4 py-2 text-sm active:scale-[0.98] lg:min-h-0 ${
                      delivery.deliveryType === 'delivery'
                        ? 'border-[--color-brand] bg-[--color-brand-soft] text-[--color-brand]'
                        : 'border-zinc-300 text-zinc-700 dark:border-zinc-700 dark:text-zinc-300'
                    }`}
                    onClick={() =>
                      setDelivery(prev => ({
                        ...prev,
                        deliveryType: 'delivery',
                      }))
                    }
                  >
                    Доставка
                  </button>
                </div>
              </div>

              <StoreSelector
                stores={stores}
                selectedStoreId={delivery.storeId}
                onSelectStore={storeId => setDelivery(prev => ({ ...prev, storeId }))}
                error={deliveryErrors.storeId}
                listTitle={
                  delivery.deliveryType === 'pickup'
                    ? 'Магазин самовывоза (только с наличием всех товаров)'
                    : 'Магазин комплектации доставки (только с наличием всех товаров)'
                }
                disabledStoreIds={storesWithoutFullCartStock}
              />

              {delivery.deliveryType === 'pickup' && vatutinaNeedsTransfer && (
                <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-100">
                  Доступен для заказа. Потребуется доставка в магазин Ватутина.
                </p>
              )}

              {delivery.deliveryType === 'delivery' && (
                <div className="space-y-3">
                  <div className="flex flex-col gap-3 sm:flex-row">
                    <div className="flex-1">
                      <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                        Город
                      </label>
                      <Input
                        value={delivery.city}
                        onChange={e =>
                          setDelivery(prev => ({
                            ...prev,
                            city: e.target.value,
                          }))
                        }
                        placeholder="Город"
                      />
                      {deliveryErrors.city && (
                        <p className="mt-1 text-xs text-red-600">{deliveryErrors.city}</p>
                      )}
                    </div>
                    <div className="flex-[2]">
                      <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                        Адрес доставки
                      </label>
                      <AddressAutocomplete
                        value={delivery.addressLine}
                        onChange={addressLine =>
                          setDelivery(prev => ({
                            ...prev,
                            addressLine,
                          }))
                        }
                        onSelect={({ address, coordinates }) =>
                          setDelivery(prev => ({
                            ...prev,
                            addressLine: address,
                            deliveryCoordinates: coordinates ?? null,
                          }))
                        }
                        placeholder="Улица, дом, квартира"
                        aria-label="Адрес доставки"
                      />
                      {deliveryErrors.addressLine && (
                        <p className="mt-1 text-xs text-red-600">{deliveryErrors.addressLine}</p>
                      )}
                    </div>
                  </div>
                </div>
              )}

              <div>
                <label className="mb-1 block text-sm text-zinc-600 dark:text-zinc-400">
                  Комментарий к заказу (необязательно)
                </label>
                <Input
                  value={delivery.comment}
                  onChange={e =>
                    setDelivery(prev => ({
                      ...prev,
                      comment: e.target.value,
                    }))
                  }
                  placeholder="Например: позвонить за час до доставки"
                />
              </div>
            </Card>
          )}

          {currentStep === 2 && (
            <Card className="space-y-4">
              <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                Шаг 3. Оплата
              </h2>
              <div className="space-y-3">
                <p className="text-sm text-zinc-600 dark:text-zinc-400">
                  Выберите удобный способ оплаты.
                </p>
                <div className="grid gap-2 text-sm sm:grid-cols-2">
                  {(
                    [
                      { value: 'cash', label: 'Наличными при получении' },
                      { value: 'card_on_delivery', label: 'Картой при получении' },
                      ...(isOnlinePaymentUiEnabled()
                        ? ([{ value: 'online', label: 'Онлайн-оплата' }] as const)
                        : []),
                    ] as const
                  ).map(opt => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`min-h-[44px] touch-manipulation rounded-xl border px-3 py-2.5 text-left text-sm active:scale-[0.99] lg:min-h-0 ${
                        payment.paymentType === opt.value
                          ? 'border-[--color-brand] bg-[--color-brand-soft]'
                          : 'border-zinc-300 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-900'
                      }`}
                      onClick={() =>
                        setPayment({
                          paymentType: opt.value as PaymentType,
                        })
                      }
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                {paymentErrors.paymentType && (
                  <p className="mt-1 text-xs text-red-600">{paymentErrors.paymentType}</p>
                )}
              </div>
            </Card>
          )}

          {currentStep === 3 && (
            <Card className="space-y-4">
              <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                Шаг 4. Подтверждение
              </h2>
              <div className="space-y-3 text-sm text-zinc-700 dark:text-zinc-300">
                <p>
                  Проверьте данные перед подтверждением. После нажатия кнопки «Подтвердить заказ» он
                  будет отправлен в обработку.
                </p>
                <ul className="space-y-1">
                  <li>
                    <span className="font-medium">Получатель:</span> {delivery.fullName || '—'},{' '}
                    {delivery.phone || 'телефон не указан'}
                  </li>
                  <li>
                    <span className="font-medium">Способ получения:</span>{' '}
                    {delivery.deliveryType === 'pickup' ? 'Самовывоз' : 'Доставка'}
                  </li>
                  <li>
                    <span className="font-medium">Адрес / магазин:</span>{' '}
                    {delivery.deliveryType === 'pickup'
                      ? (stores.find(s => s.id === delivery.storeId)?.name ?? 'не выбран')
                      : delivery.addressLine || 'не указан'}
                  </li>
                  <li>
                    <span className="font-medium">Оплата:</span>{' '}
                    {paymentTypeLabel(payment.paymentType)}
                  </li>
                </ul>
                <ConsentCheckboxes
                  className="mt-3 border-0 bg-transparent p-0"
                  consentPersonal={consentPersonalData}
                  onConsentPersonalChange={setConsentPersonalData}
                  consentOffer={consentOffer}
                  onConsentOfferChange={setConsentOffer}
                  unifiedRequired
                  consentMarketing={consentNewsletter}
                  onConsentMarketingChange={setConsentNewsletter}
                />
                {consentError && (
                  <p className="text-xs text-red-600 dark:text-red-400">{consentError}</p>
                )}
                {priceChangeNotice && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                    <p>{priceChangeNotice}</p>
                    <label className="mt-2 flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={acceptPriceChanges}
                        onChange={e => setAcceptPriceChanges(e.target.checked)}
                      />
                      Подтверждаю новые цены
                    </label>
                  </div>
                )}
                {createOrderMutation.isError &&
                  !(createOrderMutation.error as CheckoutMutationError)?.priceChanged && (
                  <p className="text-xs text-red-600 dark:text-red-400">
                    {getFriendlyErrorMessage(createOrderMutation.error)}
                  </p>
                )}
              </div>
            </Card>
          )}
        </div>

        {/* Right: totals */}
        <aside className="w-full space-y-4 lg:sticky lg:top-24 lg:w-80 lg:max-w-sm">
          <Card className="space-y-3">
            <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
              Итоговая сумма
            </h2>
            <div className="space-y-2 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-zinc-500 dark:text-zinc-400">Сумма товаров</span>
                <span className="whitespace-nowrap font-medium text-zinc-900 dark:text-zinc-50">
                  {payment.paymentType
                    ? `${formatMoneyRu(cartTotal.toFixed(2))}\u00a0${CURRENCY_SYMBOL}`
                    : 'Выберите оплату'}
                </span>
              </div>
              <div className="mt-2 flex items-center justify-between border-t border-dashed border-zinc-200 pt-2 text-sm dark:border-zinc-800">
                <span className="font-medium text-zinc-900 dark:text-zinc-50">Итого к оплате</span>
                <span className="whitespace-nowrap text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                  {payment.paymentType
                    ? `${formatMoneyRu(cartTotal.toFixed(2))}\u00a0${CURRENCY_SYMBOL}`
                    : '—'}
                </span>
              </div>
            </div>
          </Card>

          <div className="hidden gap-2 lg:flex">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={currentStep === 0}
              onClick={handlePrev}
              className="flex-1"
            >
              <ChevronLeft className="mr-1 h-4 w-4" />
              Назад
            </Button>
            {currentStep < STEPS.length - 1 ? (
              <Button type="button" size="sm" onClick={handleNext} className="flex-1">
                Далее
                <ChevronRight className="ml-1 h-4 w-4" />
              </Button>
            ) : (
              <Button
                type="button"
                size="sm"
                onClick={handleSubmit}
                disabled={checkoutBusy}
                loading={checkoutBusy}
                className="flex-1"
              >
                Подтвердить заказ
              </Button>
            )}
          </div>

        </aside>
      </div>

      {/* Mobile: итог + CTA всегда видны над клавиатурой/низом экрана */}
      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-border bg-white/95 backdrop-blur lg:hidden">
        <div className="mx-auto flex w-full max-w-7xl items-center gap-2 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <div className="min-w-0 flex-1">
            <p className="text-xs text-zinc-500">Итого</p>
            <p className="truncate text-base font-semibold tabular-nums text-zinc-900">
              {payment.paymentType
                ? `${formatMoneyRu(cartTotal.toFixed(2))}\u00a0${CURRENCY_SYMBOL}`
                : '—'}
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={currentStep === 0}
            onClick={handlePrev}
            className="min-h-[44px] shrink-0 touch-manipulation"
            aria-label="Назад"
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
          {currentStep < STEPS.length - 1 ? (
            <Button
              type="button"
              size="sm"
              onClick={handleNext}
              className="min-h-[44px] min-w-[7.5rem] shrink-0 touch-manipulation"
            >
              Далее
            </Button>
          ) : (
            <Button
              type="button"
              size="sm"
              onClick={handleSubmit}
              disabled={checkoutBusy}
              loading={checkoutBusy}
              className="min-h-[44px] min-w-[8.5rem] shrink-0 touch-manipulation"
            >
              Подтвердить
            </Button>
          )}
        </div>
      </div>
    </PageContainer>
  );
}
