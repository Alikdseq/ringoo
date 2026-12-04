import type { Store } from '@/types';

/**
 * Публичные карты магазинов: только розничные точки.
 * Внутренний склад (is_warehouse) скрыт; остатки склада учитываются отдельно.
 */
export function isPublicStoreMapCandidate(store: Store): boolean {
  return !store.is_warehouse;
}
