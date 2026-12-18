/**
 * Видимость строк складских остатков в админке (распределение товара по магазинам и складам).
 *
 * Строка Stock с quantity = 0 не показывается в интерфейсе. Сами записи в БД не удаляются:
 * они нужны синхронизации с 1С, перемещениям между складами и сериям товара.
 *
 * Признак — фактический остаток (quantity), а не доступное количество: полностью
 * зарезервированная строка с quantity > 0 остаётся видимой. Резерв и available_quantity
 * здесь не пересчитываются.
 */

export type StockRowQuantity = {
  quantity: number | null | undefined;
};

export function isStockRowVisible(row: StockRowQuantity): boolean {
  return typeof row.quantity === 'number' && Number.isFinite(row.quantity) && row.quantity > 0;
}

export function filterVisibleStockRows<T extends StockRowQuantity>(rows: readonly T[]): T[] {
  return rows.filter(isStockRowVisible);
}
