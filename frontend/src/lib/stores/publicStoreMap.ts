import type { Store } from '@/types';

/**
 * Склад/Apple Room без подтверждённого уличного адреса не показываем
 * на публичных картах магазинов (маркеры / витринные карты).
 * В checkout и наличии товара точка может оставаться доступной отдельно.
 */
export function isPublicStoreMapCandidate(store: Store): boolean {
  if (!store.is_warehouse) return true;
  const addr = (store.address || '').trim().toLowerCase();
  if (!addr || addr === 'склад') return false;
  return Boolean(store.coordinates);
}
