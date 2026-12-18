// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';
import { renderToString } from 'react-dom/server';
import { isServer, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { ProductPageClient } from '@/app/products/[slug]/ProductPageClient';
import { useProduct } from '@/lib/hooks/useProducts';
import { UiModeProvider } from '@/lib/providers/UiModeProvider';
import type { ProductDetail } from '@/types';
import { QueryProvider } from './QueryProvider';

vi.mock('@/lib/api/services/stores.service', () => ({
  getStores: vi.fn(async () => ({ count: 0, next: null, previous: null, results: [] })),
}));

vi.mock('@/lib/api/services/content.service', () => ({
  getProductReviews: vi.fn(async () => ({ count: 0, next: null, previous: null, results: [] })),
}));

function productWithPrice(price: string): ProductDetail {
  return {
    id: 'p-1',
    title: 'IPhone 16 128GB white',
    slug: 'iphone-16-128gb-white',
    price,
    cash_price: price,
    old_price: null,
    rating: 0,
    reviews_count: 0,
    category: { id: 'c-1', title: 'Смартфоны', slug: 'phones', parent: null, description: null },
    short_description: '',
    images: [],
    discount_percent: 0,
    is_featured: false,
    sku: '00-00034128',
    description: '',
    brand: 'Apple',
    is_active: true,
    specs: [],
    stock: [],
    is_in_user_cart: false,
    created_at: '',
    updated_at: '',
  } as unknown as ProductDetail;
}

function ssrProductPage(product: ProductDetail): string {
  return renderToString(
    <QueryProvider>
      <UiModeProvider initialMode="official">
        <ProductPageClient slug={product.slug} initialProduct={product} />
      </UiModeProvider>
    </QueryProvider>
  );
}

function seoPrice(html: string): string | undefined {
  return /data-seo-price="([^"]*)"/.exec(html)?.[1];
}

function PriceProbe({ product }: { product: ProductDetail }) {
  const { data } = useProduct(product.slug, { initialData: product });
  return <span data-price={data?.price} />;
}

describe('QueryProvider on the server (real TanStack Query, isServer=true)', () => {
  it('runs in a server environment', () => {
    expect(isServer).toBe(true);
  });

  it('two sequential SSR renders of the same product show the current price', () => {
    const first = ssrProductPage(productWithPrice('68990.00'));
    const second = ssrProductPage(productWithPrice('71990.00'));

    expect(seoPrice(first)).toBe('68990');
    expect(seoPrice(second)).toBe('71990');
  });

  it('useProduct initialData is applied on every SSR request', () => {
    const render = (price: string) =>
      renderToString(
        <QueryProvider>
          <PriceProbe product={productWithPrice(price)} />
        </QueryProvider>
      );

    expect(render('100000.00')).toContain('data-price="100000.00"');
    expect(render('90000.00')).toContain('data-price="90000.00"');
  });

  it('separate SSR requests do not share QueryClient state', () => {
    const clients: QueryClient[] = [];

    function CaptureClient({ seed }: { seed?: string }) {
      const client = useQueryClient();
      clients.push(client);
      if (seed) client.setQueryData(['auth', 'me'], { phone: seed });
      return null;
    }

    function ReadCached() {
      const { data } = useQuery({
        queryKey: ['auth', 'me'],
        queryFn: async () => null,
        enabled: false,
      });
      return <span data-user={data ? JSON.stringify(data) : 'none'} />;
    }

    renderToString(
      <QueryProvider>
        <CaptureClient seed="+79990000001" />
      </QueryProvider>
    );
    const secondHtml = renderToString(
      <QueryProvider>
        <CaptureClient />
        <ReadCached />
      </QueryProvider>
    );

    expect(clients).toHaveLength(2);
    expect(clients[0]).not.toBe(clients[1]);
    expect(clients[1].getQueryData(['auth', 'me'])).toBeUndefined();
    expect(secondHtml).toContain('data-user="none"');
  });
});
