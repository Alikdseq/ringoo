import { afterEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import type { ProductDetail } from '@/types';

function product(price: string): ProductDetail {
  return { id: 'p-1', slug: 'iphone-16-128gb-white', title: 'IPhone 16', price } as ProductDetail;
}

/** Поднимает QueryProvider + useProduct заново (после resetModules) — сервер или браузер. */
async function loadTree() {
  const { QueryProvider } = await import('./QueryProvider');
  const { useProduct } = await import('@/lib/hooks/useProducts');
  function Price({ initial }: { initial: ProductDetail }) {
    const { data } = useProduct(initial.slug, { initialData: initial });
    return <p data-testid="price">{data?.price}</p>;
  }
  return (initial: ProductDetail) => (
    <QueryProvider>
      <Price initial={initial} />
    </QueryProvider>
  );
}

afterEach(() => {
  vi.doUnmock('@tanstack/react-query');
  vi.resetModules();
});

describe('SSR → hydration', () => {
  it('hydrates the current server price without a mismatch', async () => {
    // Серверная фаза: тот же QueryProvider, но isServer=true (как в Node SSR Next.js).
    vi.resetModules();
    vi.doMock('@tanstack/react-query', async importOriginal => ({
      ...(await importOriginal<typeof import('@tanstack/react-query')>()),
      isServer: true,
    }));
    const { renderToString } = await import('react-dom/server');
    const serverTree = await loadTree();
    renderToString(serverTree(product('68990.00'))); // более ранний SSR-запрос
    const html = renderToString(serverTree(product('71990.00')));
    expect(html).toContain('71990.00');
    expect(html).not.toContain('68990.00');

    // Браузерная фаза: настоящий браузерный клиент гидрирует ту же разметку.
    vi.doUnmock('@tanstack/react-query');
    vi.resetModules();
    const { hydrateRoot } = await import('react-dom/client');
    const clientTree = await loadTree();

    const container = document.createElement('div');
    container.innerHTML = html;
    document.body.appendChild(container);
    const recoverable = vi.fn();
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

    let root: ReturnType<typeof hydrateRoot> | undefined;
    await act(async () => {
      root = hydrateRoot(container, clientTree(product('71990.00')), {
        onRecoverableError: recoverable,
      });
    });

    expect(container.querySelector('[data-testid="price"]')?.textContent).toBe('71990.00');
    expect(recoverable).not.toHaveBeenCalled();
    expect(consoleError).not.toHaveBeenCalled();

    consoleError.mockRestore();
    await act(async () => root?.unmount());
    container.remove();
  });
});
