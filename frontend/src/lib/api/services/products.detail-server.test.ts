import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

describe('fetchProductDetailServer status mapping', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('API_INTERNAL_V1_URL', 'http://web:8000/api/v1');
    vi.stubEnv('VERCEL', '');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('returns found on HTTP 200', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        Response.json({
          id: '1',
          title: 'Case',
          slug: 'case',
          is_active: true,
        })
      )
    );
    const { fetchProductDetailServer } = await import('./products.service');
    await expect(fetchProductDetailServer('case')).resolves.toEqual({
      state: 'found',
      product: expect.objectContaining({ slug: 'case', title: 'Case' }),
    });
  });

  it('returns not_found on HTTP 404', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('missing', { status: 404 }))
    );
    const { fetchProductDetailServer } = await import('./products.service');
    await expect(fetchProductDetailServer('gone')).resolves.toEqual({ state: 'not_found' });
  });

  it('returns unavailable on HTTP 429', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('slow down', { status: 429 }))
    );
    const { fetchProductDetailServer } = await import('./products.service');
    await expect(fetchProductDetailServer('case')).resolves.toEqual({
      state: 'unavailable',
      httpStatus: 429,
    });
  });

  it('returns unavailable on network failure', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('network down');
      })
    );
    const { fetchProductDetailServer } = await import('./products.service');
    await expect(fetchProductDetailServer('case')).resolves.toEqual({
      state: 'unavailable',
      httpStatus: null,
    });
  });
});
