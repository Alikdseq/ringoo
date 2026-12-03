import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { UiModeProvider } from '@/lib/providers/UiModeProvider';
import PromotionsPage from './page';

// JSDOM: polyfill for code that checks prefers-reduced-motion etc.
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
});

vi.mock('@/lib/api/services/promotions.service', () => ({
  getPromotions: vi.fn(),
}));

vi.mock('@/lib/api/services/analytics.service', () => ({
  getTodaysProducts: vi.fn().mockResolvedValue({ results: [], mode: 'fallback', count: 0 }),
}));

vi.mock('@/lib/hooks/useProducts', () => ({
  useCategories: vi.fn(() => ({ data: [] })),
}));

const mockGetPromotions = vi.mocked(
  (await import('@/lib/api/services/promotions.service')).getPromotions
);

const futureEnd = new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString();
const mockPromotions = [
  {
    id: 'p1',
    title: 'Скидка 10%',
    description: 'На все товары категории Электроника',
    image: null,
    discount_type: 'percent' as const,
    discount_value: '10.00',
    start_date: new Date(Date.now() - 86400000).toISOString(),
    end_date: futureEnd,
    category_slugs: ['electronics'],
    created_at: new Date().toISOString(),
  },
];

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <UiModeProvider initialMode="official">{ui}</UiModeProvider>
    </QueryClientProvider>
  );
}

describe('PromotionsPage', () => {
  beforeEach(() => {
    mockGetPromotions.mockResolvedValue(mockPromotions);
  });

  it('renders hero and filters', async () => {
    renderWithClient(<PromotionsPage />);

    expect(screen.getByText('Экономить — это умно. А у нас ещё и выгодно.')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Все акции' }).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Рассрочка 0%' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Скидка %' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Подарок' })).not.toBeInTheDocument();
  });

  it('renders list of promotions with discount and timer', async () => {
    renderWithClient(<PromotionsPage />);

    expect((await screen.findAllByText('Скидка 10%')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('На все товары категории Электроника').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/До конца:/).length).toBeGreaterThan(0);
  });

  it('shows empty state when no promotions', async () => {
    mockGetPromotions.mockResolvedValue([]);

    renderWithClient(<PromotionsPage />);

    expect(await screen.findByText(/Сейчас нет активных акций/)).toBeInTheDocument();
  });
});
