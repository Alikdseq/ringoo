import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type FetchCall = [string, RequestInit & { next?: { revalidate?: number | false } }];

describe('server catalog fetches bypass the Next.js Data Cache', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('API_INTERNAL_V1_URL', 'http://web:8000/api/v1');
    vi.stubEnv('VERCEL', '');
    fetchMock = vi.fn(async () => Response.json([]));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  function callsTo(pathPart: string): FetchCall[] {
    return (fetchMock.mock.calls as FetchCall[]).filter(([url]) => url.includes(pathPart));
  }

  function expectNoStore(calls: FetchCall[]) {
    expect(calls.length).toBeGreaterThan(0);
    for (const [, init] of calls) {
      expect(init.cache).toBe('no-store');
      expect(init.next?.revalidate).toBeUndefined();
    }
  }

  it('fetchCategoriesServer (root layout, catalog, category page)', async () => {
    const { fetchCategoriesServer } = await import('./products.service');
    await fetchCategoriesServer();
    await fetchCategoriesServer({ main: true, parent: 'phones' });
    expectNoStore(callsTo('/products/categories/'));
  });

  it('fetchBrandsServer', async () => {
    const { fetchBrandsServer } = await import('./products.service');
    await fetchBrandsServer();
    expectNoStore(callsTo('/products/products/brands/'));
  });

  it('fetchCategoryBySlugServer, including the list fallback', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('/products/categories/phones/')
        ? new Response('missing', { status: 404 })
        : Response.json([{ id: 'c-1', slug: 'phones', title: 'Смартфоны' }])
    );
    const { fetchCategoryBySlugServer } = await import('./products.service');
    await expect(fetchCategoryBySlugServer('phones')).resolves.toMatchObject({ slug: 'phones' });
    expectNoStore(callsTo('/products/categories/'));
    expect(callsTo('/products/categories/phones/')).toHaveLength(1);
  });

  it('product list and detail stay no-store', async () => {
    fetchMock.mockImplementation(async () => Response.json({ count: 0, results: [] }));
    const { fetchProductsServer, fetchProductDetailServer } = await import('./products.service');
    await fetchProductsServer({ category: 'phones' });
    await fetchProductDetailServer('case');
    expectNoStore(callsTo('/products/products/'));
  });
});
