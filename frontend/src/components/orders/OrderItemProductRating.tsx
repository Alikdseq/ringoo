'use client';

import type { ReactElement } from 'react';
import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { OrderItem } from '@/types';
import { submitProductRating } from '@/lib/api/services/orders.service';
import { ProductRatingPicker, ProductRatingStars } from '@/components/features/products/ProductRatingStars';
import { Button } from '@/components/ui/Button';
import { getFriendlyErrorMessage } from '@/lib/errors';

export function OrderItemProductRating({
  item,
  orderId,
  orderFulfilled,
}: {
  item: OrderItem;
  orderId: string;
  orderFulfilled: boolean;
}): ReactElement | null {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState('');
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      submitProductRating({
        order_item_id: item.id,
        rating,
        comment: comment.trim() || undefined,
      }),
    onSuccess: () => {
      setError(null);
      setOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['order', orderId] });
      void queryClient.invalidateQueries({ queryKey: ['orders'] });
      if (item.product) {
        void queryClient.invalidateQueries({ queryKey: ['product-reviews', item.product] });
        void queryClient.invalidateQueries({ queryKey: ['products'] });
      }
    },
    onError: err => {
      setError(getFriendlyErrorMessage(err));
    },
  });

  if (item.product_review) {
    return (
      <div className="mt-2 rounded-xl bg-zinc-50 px-3 py-2 dark:bg-zinc-900/60">
        <div className="flex flex-wrap items-center gap-2">
          <ProductRatingStars value={item.product_review.rating} size="sm" />
          <span className="text-xs font-medium text-zinc-700 dark:text-zinc-200">
            Вы оценили этот товар
          </span>
        </div>
        {item.product_review.comment?.trim() ? (
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {item.product_review.comment}
          </p>
        ) : null}
      </div>
    );
  }

  if (!orderFulfilled) {
    return (
      <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
        Оценка будет доступна после выполнения заказа.
      </p>
    );
  }

  if (!item.can_rate_product || !item.product) {
    return null;
  }

  if (!open) {
    return (
      <div className="mt-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            setError(null);
            setOpen(true);
          }}
        >
          Оценить товар
        </Button>
      </div>
    );
  }

  return (
    <div className="mt-2 space-y-2 rounded-xl border border-zinc-200 bg-white p-3 dark:border-zinc-700 dark:bg-zinc-950">
      <ProductRatingPicker
        value={rating}
        onChange={setRating}
        disabled={mutation.isPending}
      />
      <label className="block">
        <span className="mb-1 block text-xs text-zinc-500">Комментарий (необязательно)</span>
        <textarea
          value={comment}
          onChange={e => setComment(e.target.value)}
          rows={2}
          maxLength={2000}
          disabled={mutation.isPending}
          className="w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm text-zinc-900 outline-none focus:border-zinc-400 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          placeholder="Что понравилось или нет"
        />
      </label>
      {error ? (
        <p className="text-xs text-red-600" role="alert">
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          loading={mutation.isPending}
          disabled={mutation.isPending || rating < 1}
          onClick={() => mutation.mutate()}
        >
          Отправить оценку
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={mutation.isPending}
          onClick={() => {
            setOpen(false);
            setError(null);
          }}
        >
          Отмена
        </Button>
      </div>
    </div>
  );
}
