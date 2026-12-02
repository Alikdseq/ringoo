import { CURRENCY_SYMBOL } from '@/lib/constants';
import { formatMoneyRu } from '@/lib/product-pricing';
import { cn } from '@/lib/theme/utils';

type DualPriceProps = {
  cashPrice: string;
  nonCashPrice: string;
  /** Крупный блок (PDP). */
  size?: 'card' | 'pdp' | 'inline';
  className?: string;
  align?: 'left' | 'right';
};

/**
 * Две цены витрины (ТЗ блок 1):
 * сверху — безнал (base×1.20), основная;
 * снизу — исходная из 1С с подписью «Цена со скидкой».
 * Без зачёркивания и без подписей про наличные/карту.
 */
export function DualPrice({
  cashPrice,
  nonCashPrice,
  size = 'card',
  className,
  align = 'left',
}: DualPriceProps) {
  const alignCls = align === 'right' ? 'items-end text-right' : 'items-start text-left';

  if (size === 'inline') {
    return (
      <span className={cn('inline-flex flex-wrap items-baseline gap-x-2 gap-y-0.5', className)}>
        <span className="whitespace-nowrap font-semibold text-foreground">
          {formatMoneyRu(nonCashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </span>
        <span className="text-xs text-foreground-muted">Цена со скидкой</span>
        <span className="whitespace-nowrap text-sm text-foreground-muted">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </span>
      </span>
    );
  }

  if (size === 'pdp') {
    return (
      <div className={cn('flex min-w-0 max-w-full flex-col gap-1', alignCls, className)}>
        <p className="max-w-full text-[clamp(1.5rem,7vw,3.5rem)] font-semibold leading-none break-words text-foreground tabular-nums sm:whitespace-nowrap sm:text-[44px] lg:text-[56px]">
          {formatMoneyRu(nonCashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </p>
        <p className="text-sm text-foreground-muted">Цена со скидкой</p>
        <p className="max-w-full text-base font-medium break-words text-foreground-muted tabular-nums sm:whitespace-nowrap sm:text-xl">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </p>
      </div>
    );
  }

  return (
    <div className={cn('flex min-w-0 flex-col gap-0.5', alignCls, className)}>
      <span className="whitespace-nowrap text-[19px] font-semibold text-foreground sm:text-[20px]">
        {formatMoneyRu(nonCashPrice)}&nbsp;{CURRENCY_SYMBOL}
      </span>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
        <span className="text-xs text-foreground-muted">Цена со скидкой</span>
        <span className="whitespace-nowrap text-sm text-foreground-muted">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </span>
      </div>
    </div>
  );
}
