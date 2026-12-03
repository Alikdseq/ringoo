import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { OrderItem } from '@/types';
import { OrderItemProductRating } from './OrderItemProductRating';

const submitProductRating = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api/services/orders.service', () => ({
  submitProductRating: (...args: unknown[]) => submitProductRating(...args),
}));

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function item(overrides: Partial<OrderItem> = {}): OrderItem {
  return {
    id: 'oi-1',
    product: 'p-1',
    product_title: 'Телефон',
    quantity: 1,
    price: '1000.00',
    item_total: '1000.00',
    can_rate_product: true,
    product_review: null,
    ...overrides,
  };
}

describe('OrderItemProductRating', () => {
  beforeEach(() => {
    submitProductRating.mockReset();
  });

  it('shows hint when order is not fulfilled', () => {
    wrap(
      <OrderItemProductRating item={item()} orderId="o1" orderFulfilled={false} />
    );
    expect(
      screen.getByText(/Оценка будет доступна после выполнения заказа/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Оценить товар/i })).not.toBeInTheDocument();
  });

  it('shows saved rating and hides rate button', () => {
    wrap(
      <OrderItemProductRating
        item={item({
          can_rate_product: false,
          product_review: { id: 'r1', rating: 4, comment: 'Норм' },
        })}
        orderId="o1"
        orderFulfilled
      />
    );
    expect(screen.getByText(/Вы оценили этот товар/i)).toBeInTheDocument();
    expect(screen.getByText('Норм')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Оценить товар/i })).not.toBeInTheDocument();
  });

  it('submits rating once and disables while pending', async () => {
    const user = userEvent.setup();
    let resolvePromise: (value: unknown) => void = () => undefined;
    submitProductRating.mockImplementation(
      () =>
        new Promise(resolve => {
          resolvePromise = resolve;
        })
    );

    wrap(<OrderItemProductRating item={item()} orderId="o1" orderFulfilled />);
    await user.click(screen.getByRole('button', { name: /Оценить товар/i }));
    await user.click(screen.getByRole('button', { name: /Отправить оценку/i }));

    expect(submitProductRating).toHaveBeenCalledTimes(1);
    expect(submitProductRating).toHaveBeenCalledWith({
      order_item_id: 'oi-1',
      rating: 5,
      comment: undefined,
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Отправить оценку/i })).toBeDisabled();
    });

    resolvePromise({
      id: 'r1',
      product: 'p-1',
      name: 'Buyer',
      rating: 5,
      comment: '',
      is_verified_purchase: true,
      created_at: '2026-01-01T00:00:00Z',
    });
  });

  it('shows API error message', async () => {
    const user = userEvent.setup();
    submitProductRating.mockRejectedValue({
      response: { data: { detail: 'Оценка для этой позиции уже отправлена.' } },
    });

    wrap(<OrderItemProductRating item={item()} orderId="o1" orderFulfilled />);
    await user.click(screen.getByRole('button', { name: /Оценить товар/i }));
    await user.click(screen.getByRole('button', { name: /Отправить оценку/i }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });
  });
});
