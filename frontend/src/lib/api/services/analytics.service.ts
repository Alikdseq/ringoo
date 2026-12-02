import { apiClient } from '@/lib/api/client';
import { buildInternalDjangoFetchInit } from '@/lib/api/server-fetch';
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
    // Пути apps.products.urls смонтированы под /api/v1/products/ → нужен префикс /products/products/...
    await apiClient.post(
      '/products/products/analytics/events/',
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
  const { data } = await apiClient.get<HomeCollectionResponse>(
    '/products/products/home/popular-now/'
  );
  return {
    results: Array.isArray(data?.results) ? data.results : [],
    mode: data?.mode ?? 'fallback',
    count: data?.count ?? 0,
  };
}

export async function getTodaysProducts(): Promise<HomeCollectionResponse> {
  const { data } = await apiClient.get<HomeCollectionResponse>(
    '/products/products/home/todays/'
  );
  return {
    results: Array.isArray(data?.results) ? data.results : [],
    mode: data?.mode ?? 'fallback',
    count: data?.count ?? 0,
  };
}

/**
 * SSR-загрузка подборок. Не маскируем HTTP-ошибки как «пустой fallback»:
 * при 404/5xx пишем в лог и отдаём mode=http_<status>, чтобы проблема маршрутизации
 * была диагностируемой (раньше fetchInternalJson тихо возвращал []).
 */
async function fetchHomeCollectionServer(path: string): Promise<HomeCollectionResponse> {
  const url = `${getApiV1BaseUrl()}${path}`;
  try {
    const res = await fetch(url, buildInternalDjangoFetchInit({ cache: 'no-store' }));
    if (!res.ok) {
      console.error('[home-collection] unexpected status', { path, status: res.status, url });
      return { results: [], mode: `http_${res.status}`, count: 0 };
    }
    const data = (await res.json()) as Partial<HomeCollectionResponse>;
    const results = Array.isArray(data?.results) ? data.results : [];
    return {
      results,
      mode: data?.mode ?? 'fallback',
      count: typeof data?.count === 'number' ? data.count : results.length,
    };
  } catch (error) {
    // Next.js static generation bailout: нельзя глотать — иначе маршрут «ломается»
    // в fetch_error вместо нормального dynamic SSR.
    const digest =
      error && typeof error === 'object' && 'digest' in error
        ? String((error as { digest?: unknown }).digest ?? '')
        : '';
    if (digest === 'DYNAMIC_SERVER_USAGE') {
      throw error;
    }
    console.error('[home-collection] fetch failed', { path, url, error });
    return { results: [], mode: 'fetch_error', count: 0 };
  }
}

export async function fetchPopularNowServer(): Promise<HomeCollectionResponse> {
  return fetchHomeCollectionServer('/products/products/home/popular-now/');
}

export async function fetchTodaysProductsServer(): Promise<HomeCollectionResponse> {
  return fetchHomeCollectionServer('/products/products/home/todays/');
}
