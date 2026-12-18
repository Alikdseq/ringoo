import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { DualPrice, shouldShowLastPriceLabel } from './DualPrice';

describe('«Последняя цена» — оформление', () => {
  it('использует зелёный акцент, полужирный шрифт и свечение во всех вариантах', () => {
    const variants = [
      { size: 'card' as const, prices: ['1000', '1000'] },
      { size: 'card' as const, prices: ['1000', '1200'] },
      { size: 'pdp' as const, prices: ['1000', '1200'] },
      { size: 'inline' as const, prices: ['1000', '1200'] },
    ];
    for (const { size, prices } of variants) {
      const { unmount } = render(
        <DualPrice
          cashPrice={prices[0]}
          nonCashPrice={prices[1]}
          size={size}
          showLastPriceLabel
        />
      );
      const label = screen.getByText('Последняя цена');
      expect(label.className).toContain('text-green-700');
      expect(label.className).toContain('font-semibold');
      expect(label.className).toContain('text-[13px]');
      expect(label.className).toContain('sm:text-sm');
      expect(label.className).toContain('text-shadow');
      expect(label.className).not.toContain('text-foreground-muted');
      unmount();
    }
  });

  it('не показывает надпись при null и undefined, даже со свечением-стилем', () => {
    const { rerender } = render(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(null)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();
    rerender(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(undefined)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();
  });
});

describe('shouldShowLastPriceLabel', () => {
  it('shows label only for explicit zero stock', () => {
    expect(shouldShowLastPriceLabel(0)).toBe(true);
    expect(shouldShowLastPriceLabel(1)).toBe(false);
    expect(shouldShowLastPriceLabel(5)).toBe(false);
    expect(shouldShowLastPriceLabel(null)).toBe(false);
    expect(shouldShowLastPriceLabel(undefined)).toBe(false);
  });
});

describe('DualPrice last price label', () => {
  it('stock 5 — regular price, no last-price label', () => {
    render(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(5)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();
    expect(screen.getByText(/1\s*000/)).toBeTruthy();
  });

  it('stock 1 — regular price, no last-price label', () => {
    render(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(1)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();
  });

  it('stock 0 — shows «Последняя цена» above price', () => {
    const { container } = render(
      <DualPrice
        cashPrice="1900"
        nonCashPrice="1900"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(0)}
      />
    );
    const label = screen.getByText('Последняя цена');
    expect(label).toBeTruthy();
    expect(screen.getByText(/1\s*900/)).toBeTruthy();
    expect(container.firstChild?.textContent?.indexOf('Последняя цена')).toBe(0);
  });

  it('null/undefined stock — no last-price label', () => {
    const { rerender } = render(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(null)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();

    rerender(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1000"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(undefined)}
      />
    );
    expect(screen.queryByText('Последняя цена')).toBeNull();

    rerender(<DualPrice cashPrice="1000" nonCashPrice="1000" size="card" />);
    expect(screen.queryByText('Последняя цена')).toBeNull();
  });

  it('discounted product with stock 0 — label + both prices', () => {
    render(
      <DualPrice
        cashPrice="1000"
        nonCashPrice="1200"
        size="card"
        showLastPriceLabel={shouldShowLastPriceLabel(0)}
      />
    );
    expect(screen.getByText('Последняя цена')).toBeTruthy();
    expect(screen.getByText('Цена со скидкой')).toBeTruthy();
    expect(screen.getByText(/1\s*200/)).toBeTruthy();
    expect(screen.getByText(/1\s*000/)).toBeTruthy();
  });

  it('non-discount product with stock 0 — label + single price', () => {
    render(
      <DualPrice
        cashPrice="2500"
        nonCashPrice="2500"
        size="pdp"
        showLastPriceLabel={shouldShowLastPriceLabel(0)}
      />
    );
    expect(screen.getByText('Последняя цена')).toBeTruthy();
    expect(screen.queryByText('Цена со скидкой')).toBeNull();
    expect(screen.getByText(/2\s*500/)).toBeTruthy();
  });
});

describe('DualPrice PDP layout classes', () => {
  it('keeps large nowrap price only from lg breakpoint', () => {
    const { container } = render(
      <DualPrice cashPrice="1900" nonCashPrice="1900" size="pdp" align="right" />
    );
    const price = container.querySelector('p');
    expect(price?.className).toContain('lg:whitespace-nowrap');
    expect(price?.className).toContain('lg:text-[44px]');
    expect(price?.className).not.toContain('sm:whitespace-nowrap');
    expect(screen.getByText(/1\s*900/)).toBeTruthy();
  });

  it('renders dual prices without collapsing title space', () => {
    const { container } = render(
      <DualPrice cashPrice="1000" nonCashPrice="1200" size="pdp" />
    );
    const primary = container.querySelectorAll('p')[0];
    expect(primary?.className).toContain('break-words');
    expect(primary?.className).toContain('lg:whitespace-nowrap');
    expect(screen.getByText('Цена со скидкой')).toBeTruthy();
  });
});
