'use client';

import { useMemo, useState } from 'react';
import type { Store } from '@/types';
import { StoresMap } from '@/components/features/stores/StoresMap';
import { Input } from '@/components/ui/Input';
import { cn } from '@/lib/theme/utils';

export interface StoreSelectorProps {
  stores: Store[];
  selectedStoreId: string | null;
  onSelectStore: (storeId: string) => void;
  error?: string;
  /** Заголовок над списком (по умолчанию "Выберите магазин") */
  listTitle?: string;
  /** Заголовок над картой (по умолчанию "Магазины на карте") */
  mapTitle?: string;
  /** Магазины без полного наличия корзины — видны, но не выбираются */
  disabledStoreIds?: string[];
}

export function StoreSelector({
  stores,
  selectedStoreId,
  onSelectStore,
  error,
  listTitle = 'Выберите магазин',
  mapTitle = 'Магазины на карте',
  disabledStoreIds = [],
}: StoreSelectorProps) {
  const disabledSet = useMemo(() => new Set(disabledStoreIds), [disabledStoreIds]);
  const [search, setSearch] = useState('');

  const filteredAndSortedStores = useMemo(() => {
    const query = search.trim().toLowerCase();
    let list = query
      ? stores.filter(
          s =>
            s.name.toLowerCase().includes(query) ||
            s.city.toLowerCase().includes(query) ||
            s.address.toLowerCase().includes(query)
        )
      : [...stores];

    list.sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    return list;
  }, [stores, search]);

  if (stores.length === 0) {
    return (
      <p className="text-sm text-zinc-500 dark:text-zinc-400">
        Нет доступных магазинов для самовывоза.
      </p>
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
      <div>
        <h3 className="mb-2 text-sm font-medium text-zinc-700 dark:text-zinc-300">{listTitle}</h3>
        <div className="mb-2">
          <Input
            type="search"
            placeholder="Поиск по городу или адресу..."
            value={search}
            onChange={e => setSearch(e.target.value)}
            className="min-w-0 w-full"
          />
        </div>
        <div className="max-h-64 overflow-y-auto rounded-2xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950">
          <ul className="divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
            {filteredAndSortedStores.map(store => {
              const disabled = disabledSet.has(store.id);
              return (
                <li
                  key={store.id}
                  role="button"
                  tabIndex={disabled ? -1 : 0}
                  aria-disabled={disabled}
                  className={cn(
                    'px-4 py-3 transition-colors',
                    disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer',
                    !disabled && selectedStoreId === store.id
                      ? 'bg-zinc-100 dark:bg-zinc-900'
                      : !disabled
                        ? 'hover:bg-zinc-50 dark:hover:bg-zinc-900/60'
                        : undefined
                  )}
                  onClick={() => {
                    if (!disabled) onSelectStore(store.id);
                  }}
                  onKeyDown={e => {
                    if (disabled) return;
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectStore(store.id);
                    }
                  }}
                >
                  <p className="font-medium text-zinc-900 dark:text-zinc-50">
                    {store.name}
                    {store.is_warehouse ? (
                      <span className="ml-2 text-xs font-normal text-zinc-500">склад</span>
                    ) : null}
                  </p>
                  <p className="text-xs text-zinc-500 dark:text-zinc-400">
                    {store.city}, {store.address}
                    {disabled ? ' — нет полного наличия для корзины' : ''}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
        {filteredAndSortedStores.length === 0 && (
          <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
            По запросу ничего не найдено.
          </p>
        )}
        {error && <p className="mt-1 text-xs text-red-600 dark:text-red-400">{error}</p>}
      </div>
      <div>
        <h3 className="mb-2 text-sm font-medium text-zinc-700 dark:text-zinc-300">{mapTitle}</h3>
        <StoresMap
          stores={filteredAndSortedStores}
          selectedStoreId={selectedStoreId}
          onSelectStore={onSelectStore}
        />
      </div>
    </div>
  );
}
