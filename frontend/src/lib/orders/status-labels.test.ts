import { describe, expect, it } from 'vitest';
import { allowedOrderStatusOptions, paymentStatusLabel } from './status-labels';

describe('paymentStatusLabel', () => {
  const done = { orderStatus: 'closed', closureResult: 'completed' };

  it('выданный заказ с оплатой при получении — «Оплачено при получении»', () => {
    expect(paymentStatusLabel('unpaid', { ...done, paymentType: 'cash' })).toBe(
      'Оплачено при получении'
    );
    expect(paymentStatusLabel('unpaid', { ...done, paymentType: 'card_on_delivery' })).toBe(
      'Оплачено при получении'
    );
  });

  it('не выданный, отменённый или онлайн-заказ — исходный статус', () => {
    expect(paymentStatusLabel('unpaid', { orderStatus: 'ready', paymentType: 'cash' })).toBe(
      'Не оплачен'
    );
    expect(
      paymentStatusLabel('unpaid', {
        orderStatus: 'closed',
        closureResult: 'cancelled',
        paymentType: 'cash',
      })
    ).toBe('Не оплачен');
    expect(paymentStatusLabel('unpaid', { ...done, paymentType: 'online' })).toBe('Не оплачен');
    expect(paymentStatusLabel('refunded', { ...done, paymentType: 'cash' })).toBe('Возвращён');
  });
});

describe('allowedOrderStatusOptions', () => {
  it('закрытый заказ показывает свой исход по display_status', () => {
    expect(allowedOrderStatusOptions('cancelled')).toEqual([
      { value: 'cancelled', label: 'Заказ отменён' },
    ]);
    expect(allowedOrderStatusOptions('completed')).toEqual([
      { value: 'completed', label: 'Заказ выполнен' },
    ]);
  });
});
