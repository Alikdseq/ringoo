'use client';

import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider, isServer } from '@tanstack/react-query';

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Публичные списки. Корзина/заказы/auth переопределяют локально (staleTime: 0 + focus refetch).
        staleTime: 60_000,
        refetchOnWindowFocus: false,
        retry: 1,
      },
      mutations: {
        retry: 0,
      },
    },
  });
}

let browserQueryClient: QueryClient | undefined;

/**
 * Сервер: новый клиент на каждый SSR-рендер — иначе кэш (gcTime=Infinity на сервере)
 * переживает запросы, initialData игнорируется и HTML несёт чужие/старые данные.
 * Браузер: один клиент на вкладку (корзина, auth, optimistic updates).
 */
export function getQueryClient(): QueryClient {
  if (isServer) {
    return makeQueryClient();
  }
  if (!browserQueryClient) {
    browserQueryClient = makeQueryClient();
  }
  return browserQueryClient;
}

interface QueryProviderProps {
  children: ReactNode;
}

export function QueryProvider({ children }: QueryProviderProps) {
  // Без useState: при suspend первого рендера React отбросил бы состояние,
  // а getQueryClient и так стабилен в браузере.
  const queryClient = getQueryClient();
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
