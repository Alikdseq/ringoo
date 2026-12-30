/** Единые подписи статусов заказа и оплаты для витрины и админки. */

export const ORDER_STATUS_LABELS: Record<string, string> = {
  new: 'Заказ принят',
  processing: 'Готовим ваш заказ',
  ready: 'Готов',
  closed: 'Заказ выполнен',
  // legacy (до миграции / старые ответы)
  confirmed: 'Готовим ваш заказ',
  in_progress: 'Готовим ваш заказ',
  completed: 'Заказ выполнен',
  cancelled: 'Заказ отменён',
};

export const PAYMENT_STATUS_LABELS: Record<string, string> = {
  unpaid: 'Не оплачен',
  paid: 'Оплачен',
  refunded: 'Возвращён',
  // acquirer raw (на случай старых ответов)
  pending: 'Ожидает оплаты',
  created: 'Ожидает оплаты',
  registered: 'Ожидает оплаты',
  failed: 'Ошибка оплаты',
  expired: 'Истёк',
};

/** Короткие подписи (админка / компактные списки). */
export const PAYMENT_TYPE_LABELS: Record<string, string> = {
  cash: 'Наличными',
  card_on_delivery: 'Картой при получении',
  card_on_pickup: 'Картой при получении',
  bank_transfer: 'Банковский перевод',
  online: 'Онлайн',
};

/** Пользовательские названия как на шаге выбора оплаты в checkout. */
export const CHECKOUT_PAYMENT_TYPE_LABELS: Record<string, string> = {
  cash: 'Наличными при получении',
  card_on_delivery: 'Картой при получении',
  card_on_pickup: 'Картой при получении',
  bank_transfer: 'Банковский перевод',
  online: 'Онлайн-оплата',
};

/** Подпись способа оплаты для витрины. Неизвестный код — без выдуманного названия. */
export function paymentTypeLabel(
  type: string | null | undefined,
  opts?: { checkoutStyle?: boolean }
): string {
  if (!type) return 'не выбрана';
  const map = opts?.checkoutStyle === false ? PAYMENT_TYPE_LABELS : CHECKOUT_PAYMENT_TYPE_LABELS;
  return map[type] ?? 'Способ оплаты уточняется';
}

export const DELIVERY_TYPE_LABELS: Record<string, string> = {
  pickup: 'Самовывоз',
  delivery: 'Доставка',
};

export function deliveryTypeLabel(type: string | null | undefined): string {
  if (!type) return '—';
  return DELIVERY_TYPE_LABELS[type] ?? 'Способ получения уточняется';
}

export function orderStatusLabel(
  status: string,
  opts?: { closureResult?: string | null; deliveryType?: string | null }
): string {
  if (status === 'ready') {
    return opts?.deliveryType === 'delivery' ? 'Готов к отправке' : 'Готов к выдаче';
  }
  if (status === 'closed') {
    if (opts?.closureResult === 'cancelled') return 'Заказ отменён';
    if (opts?.closureResult === 'completed') return 'Заказ выполнен';
    return 'Заказ выполнен';
  }
  return ORDER_STATUS_LABELS[status] ?? status;
}

const PAY_ON_RECEIPT_TYPES = new Set(['cash', 'card_on_delivery', 'card_on_pickup']);

export function paymentStatusLabel(
  status: string | null | undefined,
  opts?: {
    paymentType?: string | null;
    orderStatus?: string | null;
    closureResult?: string | null;
  }
): string {
  // 1С не присылает оплату на кассе: payment_status остаётся unpaid, выдача = оплата при получении.
  if (
    (!status || status === 'unpaid') &&
    opts?.orderStatus === 'closed' &&
    opts.closureResult === 'completed' &&
    PAY_ON_RECEIPT_TYPES.has(opts.paymentType ?? '')
  ) {
    return 'Оплачено при получении';
  }
  if (!status) return PAYMENT_STATUS_LABELS.unpaid;
  return PAYMENT_STATUS_LABELS[status] ?? status;
}

/** FSM для админ-селекта (без legacy-кодов). */
export const ORDER_STATUS_TRANSITIONS: Record<string, string[]> = {
  new: ['processing', 'closed'],
  processing: ['ready', 'closed'],
  ready: ['closed'],
  closed: [],
  // legacy maps
  confirmed: ['ready', 'closed'],
  in_progress: ['ready', 'closed'],
  completed: [],
  cancelled: [],
};

export function allowedOrderStatusOptions(
  current: string,
  labels: Record<string, string> = ORDER_STATUS_LABELS
): { value: string; label: string }[] {
  const next = ORDER_STATUS_TRANSITIONS[current] ?? [];
  const options = [{ value: current, label: labels[current] ?? current }];
  for (const value of next) {
    if (value === 'closed') {
      options.push({ value: 'completed', label: 'Заказ выполнен' });
      options.push({ value: 'cancelled', label: 'Заказ отменён' });
    } else {
      options.push({ value, label: labels[value] ?? value });
    }
  }
  return options;
}
