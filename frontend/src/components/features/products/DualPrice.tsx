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
  /**
   * Только при достоверном нулевом остатке (available_quantity_total === 0).
   * null/undefined не передавать — надпись не показывают.
   */
  showLastPriceLabel?: boolean;
};

/**
 * Надпись «Последняя цена»: акцент фирменного зелёного с мягким свечением.
 * Текст green-700 (контраст ≈5:1 на белом и #f9fafb); неон — только в text-shadow,
 * чтобы сам текст оставался читаемым. Размер: 13px на мобильных, 14px от sm.
 */
const LAST_PRICE_LABEL_CLASS =
  'text-[13px] font-semibold leading-tight text-green-700 sm:text-sm [text-shadow:0_0_10px_rgba(34,197,94,0.35)]';

function LastPriceLabel({ className }: { className?: string }) {
  return <p className={cn(LAST_PRICE_LABEL_CLASS, className)}>Последняя цена</p>;
}

function pricesEqual(cashPrice: string, nonCashPrice: string): boolean {
  const a = Number(cashPrice);
  const b = Number(nonCashPrice);
  if (Number.isFinite(a) && Number.isFinite(b)) return a === b;
  return String(cashPrice) === String(nonCashPrice);
}

/**
 * Цены витрины:
 * - серийный: сверху безнал (base×1.20), снизу «Цена со скидкой» = base;
 * - несерийный (cash === nonCash): одна цена без второй строки.
 */
export function DualPrice({
  cashPrice,
  nonCashPrice,
  size = 'card',
  className,
  align = 'left',
  showLastPriceLabel = false,
}: DualPriceProps) {
  const alignCls = align === 'right' ? 'items-end text-right' : 'items-start text-left';
  const single = pricesEqual(cashPrice, nonCashPrice);
  const lastPrice = showLastPriceLabel ? <LastPriceLabel /> : null;

  if (size === 'inline') {
    if (single) {
      return (
        <span className={cn('inline-flex flex-wrap items-baseline gap-x-2 gap-y-0.5', className)}>
          {showLastPriceLabel ? (
            <span className={cn('basis-full', LAST_PRICE_LABEL_CLASS)}>Последняя цена</span>
          ) : null}
          <span className="whitespace-nowrap font-semibold text-foreground">
            {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
          </span>
        </span>
      );
    }
    return (
      <span className={cn('inline-flex flex-wrap items-baseline gap-x-2 gap-y-0.5', className)}>
        {showLastPriceLabel ? (
          <span className={cn('basis-full', LAST_PRICE_LABEL_CLASS)}>Последняя цена</span>
        ) : null}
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
    if (single) {
      return (
        <div className={cn('flex min-w-0 max-w-full flex-col gap-1', alignCls, className)}>
          {lastPrice}
          <p className="max-w-full break-words text-[clamp(1.5rem,7vw,2.75rem)] font-semibold leading-none text-foreground tabular-nums lg:whitespace-nowrap lg:text-[44px] xl:text-[56px]">
            {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
          </p>
        </div>
      );
    }
    return (
      <div className={cn('flex min-w-0 max-w-full flex-col gap-1', alignCls, className)}>
        {lastPrice}
        <p className="max-w-full break-words text-[clamp(1.5rem,7vw,2.75rem)] font-semibold leading-none text-foreground tabular-nums lg:whitespace-nowrap lg:text-[44px] xl:text-[56px]">
          {formatMoneyRu(nonCashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </p>
        <p className="text-sm text-foreground-muted">Цена со скидкой</p>
        <p className="max-w-full break-words text-base font-medium text-foreground-muted tabular-nums lg:whitespace-nowrap lg:text-xl">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </p>
      </div>
    );
  }

  if (single) {
    return (
      <div className={cn('flex min-w-0 max-w-full flex-col gap-0.5 overflow-hidden', alignCls, className)}>
        {lastPrice}
        <span className="max-w-full break-words text-[19px] font-semibold leading-snug tabular-nums text-foreground sm:text-[20px]">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </span>
      </div>
    );
  }

  return (
    <div className={cn('flex min-w-0 max-w-full flex-col gap-0.5 overflow-hidden', alignCls, className)}>
      {lastPrice}
      <span className="max-w-full break-words text-[19px] font-semibold leading-snug tabular-nums text-foreground sm:text-[20px]">
        {formatMoneyRu(nonCashPrice)}&nbsp;{CURRENCY_SYMBOL}
      </span>
      <div className="flex min-w-0 max-w-full flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
        <span className="shrink-0 text-xs text-foreground-muted">Цена со скидкой</span>
        <span className="max-w-full break-words text-sm tabular-nums text-foreground-muted">
          {formatMoneyRu(cashPrice)}&nbsp;{CURRENCY_SYMBOL}
        </span>
      </div>
    </div>
  );
}

/** Только явный ноль. null/undefined — не «последняя цена». */
export function shouldShowLastPriceLabel(
  availableQuantityTotal: number | null | undefined
): boolean {
  return typeof availableQuantityTotal === 'number' && availableQuantityTotal === 0;
}
