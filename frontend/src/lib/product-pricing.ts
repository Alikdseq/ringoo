import type { Product, ProductColor, ProductListColor } from '@/types';

type ColorLike =
  | (Pick<ProductColor, 'id' | 'price' | 'old_price'> & {
      cash_price?: string | null;
      non_cash_price?: string | null;
    })
  | (ProductListColor & {
      cash_price?: string | null;
      non_cash_price?: string | null;
    });

export type ProductDisplayPrice = {
  /** Базовая цена каталога / 1С (для совместимости = cash_price). */
  price: string;
  /** Маркетинговая «было» (старое поле; в UI двух цен не зачёркиваем). */
  old_price: string | null;
  discount_percent: number;
  /** Цена при оплате наличными = base. */
  cash_price: string;
  /** Безнал: серийный = base × 1.20; несерийный = base. */
  non_cash_price: string;
  /** Серийный товар (наценка 20% на безнал). */
  is_serial: boolean;
};

/** Безналичные способы оплаты Order.payment_type. */
export const NON_CASH_PAYMENT_TYPES = new Set([
  'card_on_delivery',
  'bank_transfer',
  'online',
]);

function parseAmount(value: string | null | undefined): number | null {
  if (value == null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function calcDiscountPercent(price: number, oldPrice: number | null): number {
  if (oldPrice == null || oldPrice <= price || oldPrice <= 0) return 0;
  return Math.round(((oldPrice - price) / oldPrice) * 100);
}

function findColor(
  colors: ColorLike[] | undefined,
  colorId: string | null | undefined
): ColorLike | undefined {
  if (!colorId || !colors?.length) return undefined;
  return colors.find(c => c.id === colorId);
}

/** Целые копейки → строка «R.KK» без float-ошибок для ×1.20. */
function kopecksToMoney(kopecks: bigint): string {
  const neg = kopecks < 0n;
  const abs = neg ? -kopecks : kopecks;
  const rub = abs / 100n;
  const kop = abs % 100n;
  const body = `${rub.toString()}.${kop.toString().padStart(2, '0')}`;
  return neg ? `-${body}` : body;
}

function moneyToKopecks(value: string | number): bigint {
  const raw = String(value).trim().replace(',', '.');
  const m = raw.match(/^(-?)(\d+)(?:\.(\d{0,2})\d*)?$/);
  if (!m) {
    const n = Math.round(Number(raw) * 100);
    return BigInt(Number.isFinite(n) ? n : 0);
  }
  const sign = m[1] === '-' ? -1n : 1n;
  const whole = BigInt(m[2] || '0');
  const frac = BigInt((m[3] || '0').padEnd(2, '0').slice(0, 2));
  return sign * (whole * 100n + frac);
}

/** cash_price = base (квантование до копеек). */
export function calcCashPrice(base: string | number): string {
  return kopecksToMoney(moneyToKopecks(base));
}

/** non_cash_price для серийного = base × 1.20 (целочисленно по копейкам). */
export function calcNonCashPrice(base: string | number, isSerial = true): string {
  if (!isSerial) return calcCashPrice(base);
  const marked = (moneyToKopecks(base) * 120n) / 100n;
  return kopecksToMoney(marked);
}

export function unitPriceForPayment(
  base: string | number,
  paymentType: string | null | undefined,
  isSerial = true
): string {
  if (!isSerial) return calcCashPrice(base);
  if (paymentType === 'cash') return calcCashPrice(base);
  return calcNonCashPrice(base, true);
}

export function formatMoneyRu(value: string | number): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  return Math.round(n).toLocaleString('ru-RU');
}

/**
 * Цена для отображения с учётом выбранного цвета.
 * cash/non_cash: предпочитаем значения API (уже посчитаны на сервере),
 * иначе считаем локально от base без повторной наценки на non_cash.
 */
export function resolveProductDisplayPrice(
  product: Pick<
    Product,
    | 'price'
    | 'old_price'
    | 'discount_percent'
    | 'colors'
    | 'cash_price'
    | 'non_cash_price'
    | 'is_serial'
  >,
  colorId?: string | null
): ProductDisplayPrice {
  const color = findColor(product.colors, colorId);
  const basePrice = parseAmount(product.price) ?? 0;
  const baseOld = parseAmount(product.old_price);
  const isSerial = Boolean(product.is_serial);

  const colorPrice = color ? parseAmount(color.price ?? undefined) : null;
  const colorOld = color ? parseAmount(color.old_price ?? undefined) : null;

  const priceNum = colorPrice ?? basePrice;
  const oldNum = colorOld ?? (colorPrice != null ? null : baseOld);

  const discount =
    product.discount_percent != null && colorPrice == null
      ? Math.round(Number(product.discount_percent))
      : calcDiscountPercent(priceNum, oldNum);

  const apiCash = color?.cash_price || (colorPrice == null ? product.cash_price : null);
  const apiNonCash =
    color?.non_cash_price || (colorPrice == null ? product.non_cash_price : null);

  const cashFinal = apiCash ? calcCashPrice(apiCash) : calcCashPrice(priceNum);
  // API уже посчитал с учётом is_serial — только квантуем; иначе считаем от base.
  const nonCashFinal = apiNonCash
    ? calcCashPrice(apiNonCash)
    : calcNonCashPrice(priceNum, isSerial);

  return {
    price: String(priceNum),
    old_price: oldNum != null && oldNum > priceNum ? String(oldNum) : null,
    discount_percent: discount > 0 ? discount : 0,
    cash_price: cashFinal,
    non_cash_price: nonCashFinal,
    is_serial: isSerial,
  };
}
