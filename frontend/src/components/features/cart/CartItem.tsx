'use client';

import { motion } from 'framer-motion';
import Image from 'next/image';
import Link from 'next/link';
import { Minus, Plus, Trash2 } from 'lucide-react';
import type { CartItem as CartItemType } from '@/types';
import { Card } from '@/components/ui/Card';
import { getMediaUrl } from '@/lib/image-url';
import { DualPrice } from '@/components/features/products/DualPrice';
import {
  calcCashPrice,
  calcNonCashPrice,
  formatMoneyRu,
} from '@/lib/product-pricing';
import { CURRENCY_SYMBOL } from '@/lib/constants';
import { usePrefersReducedMotion } from '@/lib/hooks/usePrefersReducedMotion';
import { TOUCH_TARGET_MOBILE_CLASS } from '@/lib/theme/spacing';
import { cn } from '@/lib/theme/utils';

interface CartItemProps {
  item: CartItemType;
  onIncrease: () => void;
  onDecrease: () => void;
  onRemove: () => void;
}

export function CartItem({ item, onIncrease, onDecrease, onRemove }: CartItemProps) {
  const reducedMotion = usePrefersReducedMotion();
  const product = item.product;
  const mainImage = product.images?.[0];
  const imageSrc = mainImage ? getMediaUrl(mainImage.image) : null;

  // Корзина хранит базовую цену каталога (1С); витринные цены — от is_serial.
  const base = item.price_at_add || product.price || '0';
  const isSerial = Boolean(product.is_serial);
  const cashUnit = calcCashPrice(base);
  const nonCashUnit = calcNonCashPrice(base, isSerial);
  const qty = item.quantity;
  // Линия = unit × qty (без повторной наценки на сумму).
  const cashLine = calcCashPrice((Number(cashUnit) * qty).toFixed(2));
  const nonCashLine = calcCashPrice((Number(nonCashUnit) * qty).toFixed(2));

  const qtyBtnClass = cn(
    'inline-flex items-center justify-center rounded-full text-zinc-500 hover:bg-zinc-100 active:bg-zinc-200 dark:hover:bg-zinc-800 dark:active:bg-zinc-700',
    TOUCH_TARGET_MOBILE_CLASS
  );

  return (
    <motion.div
      layout={!reducedMotion}
      initial={reducedMotion ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={reducedMotion ? undefined : { opacity: 0, y: -8, scale: 0.98 }}
      transition={{ duration: reducedMotion ? 0 : 0.18 }}
    >
      <Card className="flex max-w-full gap-3 overflow-hidden sm:gap-4">
        <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-zinc-100 dark:bg-zinc-900 sm:h-24 sm:w-24">
          {imageSrc ? (
            <Image
              src={imageSrc}
              alt={mainImage?.alt_text ?? product.title}
              fill
              sizes="96px"
              className="object-cover"
              loading="lazy"
            />
          ) : (
            <div className="flex h-full items-center justify-center text-xs text-zinc-400 dark:text-zinc-600">
              Нет фото
            </div>
          )}
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <Link
                href={`/products/${product.slug}`}
                className="line-clamp-2 break-words text-sm font-medium text-zinc-900 hover:underline active:text-brand dark:text-zinc-50"
              >
                {product.title}
              </Link>
              {item.color?.label ? (
                <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-300">
                  Цвет: {item.color.label}
                </p>
              ) : null}
              <div className="mt-1">
                <p className="text-xs text-zinc-500 dark:text-zinc-400">Цена за шт.</p>
                <DualPrice cashPrice={cashUnit} nonCashPrice={nonCashUnit} size="inline" />
              </div>
            </div>
            <button
              type="button"
              onClick={onRemove}
              className={cn(
                'rounded-full text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 active:bg-zinc-200 dark:text-zinc-500 dark:hover:bg-zinc-800 dark:hover:text-zinc-200',
                TOUCH_TARGET_MOBILE_CLASS
              )}
              aria-label="Удалить из корзины"
            >
              <Trash2 className="h-5 w-5" />
            </button>
          </div>
          <div className="mt-auto flex items-center justify-between gap-4">
            <div className="inline-flex items-center gap-1 rounded-full border border-zinc-200 bg-white px-1 py-1 dark:border-zinc-700 dark:bg-zinc-900 sm:gap-2 sm:px-2">
              <button
                type="button"
                onClick={onDecrease}
                className={qtyBtnClass}
                aria-label="Уменьшить количество"
              >
                <Minus className="h-4 w-4" />
              </button>
              <span className="w-8 text-center text-sm tabular-nums">{item.quantity}</span>
              <button
                type="button"
                onClick={onIncrease}
                className={qtyBtnClass}
                aria-label="Увеличить количество"
              >
                <Plus className="h-4 w-4" />
              </button>
            </div>
            <div className="text-right">
              <p className="whitespace-nowrap text-sm font-semibold text-zinc-900 dark:text-zinc-50">
                {formatMoneyRu(nonCashLine)}&nbsp;{CURRENCY_SYMBOL}
              </p>
              <p className="text-xs text-zinc-500">Цена со скидкой</p>
              <p className="whitespace-nowrap text-xs text-zinc-500">
                {formatMoneyRu(cashLine)}&nbsp;{CURRENCY_SYMBOL}
              </p>
            </div>
          </div>
        </div>
      </Card>
    </motion.div>
  );
}
