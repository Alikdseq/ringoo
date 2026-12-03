import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { UiModeProvider } from '@/lib/providers/UiModeProvider';
import type { ProductDetail } from '@/types';
import ProductPage from './page';

const { product, notFoundMock } = vi.hoisted(() => {
  const product = {
    id: '1',
    title: 'Тестовый товар',
    slug: 'test',
    price: '1000.00',
    old_price: '1200.00',
    rating: 4.5,
    reviews_count: 10,
    category: {
      id: 'cat1',
      title: 'Категория',
      slug: 'cat',
      parent: null,
      description: null,
    },
    short_description: 'Краткое описание',
    images: [],
    discount_percent: 20,
    is_featured: false,
    sku: 'SKU-1',
    description: 'Описание товара',
    brand: 'Бренд',
    is_active: true,
    specs: [],
    stock: [],
    is_in_user_cart: false,
    created_at: '',
    updated_at: '',
  } as ProductDetail;
  return { product, notFoundMock: vi.fn() };
});

vi.mock('next/navigation', () => ({
  notFound: () => {
    notFoundMock();
    throw new Error('NEXT_NOT_FOUND');
  },
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
  usePathname: () => '/products/test',
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock('@/lib/api/services/products.service', () => ({
  fetchProductDetailServer: vi.fn(async () => ({ state: 'found' as const, product })),
}));

vi.mock('@/lib/api/services/stores.service', () => ({
  getStores: vi.fn().mockResolvedValue({
    count: 0,
    next: null,
    previous: null,
    results: [],
  }),
}));

vi.mock('@/lib/api/services/content.service', () => ({
  getProductReviews: vi.fn().mockResolvedValue({
    count: 0,
    next: null,
    previous: null,
    results: [],
  }),
}));

vi.mock('@/lib/hooks/useProducts', () => ({
  useProduct: () => ({
    data: product,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    isFetching: false,
  }),
}));

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient();
  return render(
    <QueryClientProvider client={client}>
      <UiModeProvider initialMode="official">{ui}</UiModeProvider>
    </QueryClientProvider>
  );
}

describe('ProductPage', () => {
  it('renders product title', async () => {
    const page = await ProductPage({ params: Promise.resolve({ slug: 'test' }) });
    renderWithClient(page);

    expect(screen.getByText('Тестовый товар')).toBeInTheDocument();
  });

  it('does not hard-404 when SSR product fetch is temporarily unavailable', async () => {
    const { fetchProductDetailServer } = await import('@/lib/api/services/products.service');
    vi.mocked(fetchProductDetailServer).mockResolvedValueOnce({
      state: 'unavailable',
      httpStatus: 429,
    });

    const page = await ProductPage({ params: Promise.resolve({ slug: 'test' }) });
    renderWithClient(page);

    expect(notFoundMock).not.toHaveBeenCalled();
    // Клиентский хук всё ещё отдаёт товар — страница не уходит в not-found.
    expect(screen.getByText('Тестовый товар')).toBeInTheDocument();
  });

  it('hard-404s when API reports the product is missing', async () => {
    const { fetchProductDetailServer } = await import('@/lib/api/services/products.service');
    vi.mocked(fetchProductDetailServer).mockResolvedValueOnce({ state: 'not_found' });

    await expect(ProductPage({ params: Promise.resolve({ slug: 'missing' }) })).rejects.toThrow(
      'NEXT_NOT_FOUND'
    );
    expect(notFoundMock).toHaveBeenCalled();
  });
});
