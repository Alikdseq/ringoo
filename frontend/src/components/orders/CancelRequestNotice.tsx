import type { ReactElement } from 'react';

import type { Order } from '@/types';

/** Состояние запроса отмены, пока заказ ещё не отменён (ждём ответ 1С). */
export function CancelRequestNotice({
  status,
}: {
  status: Order['cancel_request_status'];
}): ReactElement | null {
  if (status === 'pending') {
    return (
      <p
        className="w-full rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-800"
        role="status"
      >
        Запрос на отмену принят и ожидает подтверждения. Статус обновится автоматически.
      </p>
    );
  }
  if (status === 'rejected') {
    return (
      <p
        className="w-full rounded-xl bg-red-50 px-3 py-2 text-sm text-red-700"
        role="alert"
      >
        Отменить заказ автоматически не удалось. Свяжитесь с магазином.
      </p>
    );
  }
  return null;
}
