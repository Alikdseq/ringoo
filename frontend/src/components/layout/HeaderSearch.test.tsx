import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HeaderSearch } from './HeaderSearch';

const push = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
}));

vi.mock('@/lib/api/services/products.service', () => ({
  getProductAutocomplete: vi.fn().mockResolvedValue([
    {
      id: '1',
      title: 'iPhone 15',
      slug: 'iphone-15',
      price: '100000',
      non_cash_price: '120000',
      is_serial: true,
      image: null,
    },
  ]),
}));

vi.mock('next/image', () => ({
  default: (props: { alt?: string }) => <img alt={props.alt ?? ''} />,
}));

function renderSearch() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <HeaderSearch />
    </QueryClientProvider>
  );
}

describe('HeaderSearch', () => {
  beforeEach(() => {
    push.mockClear();
  });

  it('navigates to product PDP from mobile results (panel not closed by outside mousedown)', async () => {
    const user = userEvent.setup();
    renderSearch();

    await user.click(screen.getByRole('button', { name: 'Открыть поиск' }));
    const input = screen.getByPlaceholderText('Поиск по названию или артикулу...');
    await user.type(input, 'ip');

    await screen.findByText('iPhone 15', { selector: '[data-header-search-panel] p' });
    const panel = document.querySelector('[data-header-search-panel]')!;
    const item = Array.from(panel.querySelectorAll('button')).find(b =>
      /iPhone 15/i.test(b.textContent || '')
    )!;
    // Симулируем типовой mobile порядок: mousedown по результату (вне input-wrapper), затем click.
    item.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    await user.click(item);

    await waitFor(() => {
      expect(push).toHaveBeenCalledWith('/products/iphone-15');
    });
  });
});
