import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { isServer, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { getQueryClient, QueryProvider } from './QueryProvider';

describe('QueryProvider in the browser', () => {
  it('runs in a browser environment', () => {
    expect(isServer).toBe(false);
  });

  it('getQueryClient returns one client per tab', () => {
    expect(getQueryClient()).toBe(getQueryClient());
  });

  it('separate provider mounts share the same client and its cache', () => {
    const seen: QueryClient[] = [];
    function Capture() {
      seen.push(useQueryClient());
      return null;
    }

    const first = render(
      <QueryProvider>
        <Capture />
      </QueryProvider>
    );
    seen[0].setQueryData(['cart'], { items: [{ id: 'line-1' }] });
    first.unmount();

    render(
      <QueryProvider>
        <Capture />
      </QueryProvider>
    );

    expect(seen.length).toBeGreaterThanOrEqual(2);
    expect(seen[seen.length - 1]).toBe(seen[0]);
    expect(seen[seen.length - 1].getQueryData(['cart'])).toEqual({ items: [{ id: 'line-1' }] });
  });

  it('keeps public query defaults unchanged', () => {
    const defaults = getQueryClient().getDefaultOptions();
    expect(defaults.queries?.staleTime).toBe(60_000);
    expect(defaults.queries?.refetchOnWindowFocus).toBe(false);
    expect(defaults.queries?.retry).toBe(1);
    expect(defaults.mutations?.retry).toBe(0);
  });
});
