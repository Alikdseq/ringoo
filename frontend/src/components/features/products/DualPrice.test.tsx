import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { DualPrice } from './DualPrice';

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
