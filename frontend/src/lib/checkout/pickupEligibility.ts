import type { Store } from '@/types';

export type ProductStockSnapshot = {
  results: Array<{ store: string; available_quantity?: number }>;
  internalWarehouseAvailable: number;
};

export const VATUTINA_PICKUP_SLUG = 'vatutina-33';

/**
 * Точки, которые нельзя выбрать как точку получения/комплектации.
 * Самовывоз: сеть розницы; tech-sklad учитывается только для Ватутины.
 * Доставка: только локальный остаток выбранного магазина.
 */
export function getDisabledStoreIdsForCart(params: {
  stores: Store[];
  qtyByProduct: Map<string, number>;
  stockByProduct: Map<string, ProductStockSnapshot>;
  deliveryType: 'pickup' | 'delivery';
  /** Пока остатки не загружены — блокируем все retail, чтобы не показывать ложный выбор. */
  stockPendingOrError: boolean;
}): string[] {
  const { stores, qtyByProduct, stockByProduct, deliveryType, stockPendingOrError } = params;
  const disabled: string[] = [];

  for (const store of stores) {
    if (store.is_warehouse) {
      disabled.push(store.id);
      continue;
    }
    if (stockPendingOrError || qtyByProduct.size === 0) {
      disabled.push(store.id);
      continue;
    }

    let ok = true;
    for (const [productId, need] of qtyByProduct) {
      const stock = stockByProduct.get(productId) ?? {
        results: [],
        internalWarehouseAvailable: 0,
      };
      const rows = stock.results ?? [];
      const local = rows
        .filter(r => r.store === store.id)
        .reduce((sum, r) => sum + (r.available_quantity ?? 0), 0);

      if (deliveryType === 'pickup') {
        const retailNetwork = rows.reduce(
          (sum, r) => sum + (r.available_quantity ?? 0),
          0
        );
        const available =
          store.slug === VATUTINA_PICKUP_SLUG
            ? retailNetwork + (stock.internalWarehouseAvailable ?? 0)
            : retailNetwork;
        if (available < need) {
          ok = false;
          break;
        }
      } else if (local < need) {
        ok = false;
        break;
      }
    }
    if (!ok) disabled.push(store.id);
  }

  return disabled;
}
