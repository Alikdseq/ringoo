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
 * Две цены витрины: базовая («Цена со скидкой») и +20% без зачёркивания
 * и без подписей про наличные/карту.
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
        <span className="font-semibold text-foreground">
          {formatMoneyRu(cashPrice)} {CURRENCY_SYMBOL}
        </span>
        <span className="text-xs text-foreground-muted">Цена со скидкой</span>
        <span className="text-sm text-foreground-muted">
          {formatMoneyRu(nonCashPrice)} {CURRENCY_SYMBOL}
        </span>
      </span>
    );
  }

  if (size === 'pdp') {
    return (
      <div className={cn('flex flex-col gap-1', alignCls, className)}>
        <p className="text-3xl font-semibold leading-none text-foreground sm:text-[44px] lg:text-[56px]">
          {formatMoneyRu(cashPrice)}
        </p>
        <p className="text-sm text-foreground-muted">Цена со скидкой</p>
        <p className="text-lg font-medium text-foreground-muted sm:text-xl">
          {formatMoneyRu(nonCashPrice)} {CURRENCY_SYMBOL}
        </p>
        <p className="text-sm text-foreground-muted">{CURRENCY_SYMBOL}</p>
      </div>
    );
  }

  return (
    <div className={cn('flex min-w-0 flex-col gap-0.5', alignCls, className)}>
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span className="text-[19px] font-semibold text-foreground sm:text-[20px]">
          {formatMoneyRu(cashPrice)} {CURRENCY_SYMBOL}
        </span>
        <span className="text-xs text-foreground-muted">Цена со скидкой</span>
      </div>
      <span className="text-sm text-foreground-muted">
        {formatMoneyRu(nonCashPrice)} {CURRENCY_SYMBOL}
      </span>
    </div>
  );
}
