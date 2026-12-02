import { apiClient } from '@/lib/api/client';
import { fetchInternalJson } from '@/lib/api/server-fetch';
import { getApiV1BaseUrl } from '@/lib/site-url';
import type { Product } from '@/types';

export type CatalogEventType = 'view' | 'click' | 'card' | 'cart_add';

const SESSION_KEY = 'ringoo_analytics_session';

export function getAnalyticsSessionKey(): string {
  if (typeof window === 'undefined') return '';
  try {
    let key = sessionStorage.getItem(SESSION_KEY);
    if (!key) {
      key =
        typeof crypto !== 'undefined' && 'randomUUID' in crypto
          ? crypto.randomUUID()
          : `s_${Date.now()}_${Math.random().toString(36).slice(2)}`;
      sessionStorage.setItem(SESSION_KEY, key);
    }
    return key;
  } catch {
    return '';
  }
}

export async function trackCatalogEvent(
  eventType: CatalogEventType,
  productId: string
): Promise<void> {
  if (!productId) return;
  try {
    await apiClient.post(
      '/products/analytics/events/',
      {
        event_type: eventType,
        product_id: productId,
        session_key: getAnalyticsSessionKey(),
      },
      { validateStatus: () => true }
    );
  } catch {
    // аналитика не должна ломать UX
  }
}

export interface HomeCollectionResponse {
  results: Product[];
  mode: 'analytics' | 'fallback' | string;
  count: number;
}

export async function getPopularNow(): Promise<HomeCollectionResponse> {
  const { data } = await apiClient.get<HomeCollectionResponse>('/products/home/popular-now/');
  return {
    results: Array.isArray(data?.results) ? data.results : [],
    mode: data?.mode ?? 'fallback',
    count: data?.count ?? 0,
  };
}

export async function getTodaysProducts(): Promise<HomeCollectionResponse> {
  const { data } = await apiClient.get<HomeCollectionResponse>('/products/home/todays/');
  return {
    results: Array.isArray(data?.results) ? data.results : [],
    mode: data?.mode ?? 'fallback',
    count: data?.count ?? 0,
  };
}

const EMPTY_COLLECTION: HomeCollectionResponse = { results: [], mode: 'fallback', count: 0 };

async function fetchHomeCollectionServer(path: string): Promise<HomeCollectionResponse> {
  const base = getApiV1BaseUrl();
  const data = await fetchInternalJson<HomeCollectionResponse>(
    `${base}${path}`,
    EMPTY_COLLECTION,
    { cache: 'no-store' }
  );
  return {
    results: Array.isArray(data?.results) ? data.results : [],
    mode: data?.mode ?? 'fallback',
    count: data?.count ?? 0,
  };
}

export async function fetchPopularNowServer(): Promise<HomeCollectionResponse> {
  return fetchHomeCollectionServer('/products/home/popular-now/');
}

export async function fetchTodaysProductsServer(): Promise<HomeCollectionResponse> {
  return fetchHomeCollectionServer('/products/home/todays/');
}
