/**
 * Согласованные главные разделы витрины (блок 3).
 * Не создают категорий в БД и не меняют 1С:
 * - брендовые ярлыки → search (синонимы Backend: Самсунг↔Samsung);
 * - остальные → существующие Category по title / is_catalog_main.
 */

import type { Category } from '@/types/api';

export type CatalogMainShortcut =
  | { id: string; label: string; kind: 'search'; query: string }
  | {
      id: string;
      label: string;
      kind: 'category';
      /** Точные title из 1С / desired_label из catalog_mains */
      matchTitles: string[];
    };

export const CATALOG_MAIN_SHORTCUTS: CatalogMainShortcut[] = [
  { id: 'iphones', label: 'Айфоны', kind: 'search', query: 'iPhone' },
  { id: 'samsung', label: 'Samsung', kind: 'search', query: 'Samsung' },
  { id: 'xiaomi', label: 'Xiaomi', kind: 'search', query: 'Xiaomi' },
  {
    id: 'appliances',
    label: 'Бытовая техника',
    kind: 'category',
    matchTitles: ['6.Бытовая техника', 'Техника для дома', 'Бытовая техника'],
  },
  {
    id: 'headphones',
    label: 'Наушники',
    kind: 'category',
    matchTitles: ['3.1.Наушники', 'Наушники'],
  },
  {
    id: 'smartwatches',
    label: 'Смарт-часы',
    kind: 'category',
    matchTitles: ['3.3.Smart часы', 'Умные часы', 'Smart часы'],
  },
  {
    id: 'powerbanks',
    label: 'Дополнительные аккумуляторы',
    kind: 'category',
    matchTitles: ['3.2.Доп.аккумуляторы', 'Power Bank', 'Доп.аккумуляторы'],
  },
];

function normalizeTitle(t: string): string {
  return t.trim().toLowerCase().replace(/\s+/g, ' ');
}

export function resolveCategoryShortcut(
  shortcut: Extract<CatalogMainShortcut, { kind: 'category' }>,
  categories: Category[]
): Category | null {
  const wanted = new Set(shortcut.matchTitles.map(normalizeTitle));
  const mains = categories.filter(c => c.is_catalog_main);
  const pools = [mains, categories];
  for (const pool of pools) {
    const hit = pool.find(c => wanted.has(normalizeTitle(c.title)));
    if (hit) return hit;
  }
  // Частичное совпадение хвоста title («…Доп.аккумуляторы»)
  for (const pool of pools) {
    const hit = pool.find(c =>
      shortcut.matchTitles.some(m => normalizeTitle(c.title).includes(normalizeTitle(m)))
    );
    if (hit) return hit;
  }
  return null;
}

export function shortcutHref(
  shortcut: CatalogMainShortcut,
  categories: Category[],
  categoryPageHref: (slug: string) => string
): string {
  if (shortcut.kind === 'search') {
    return `/catalog?search=${encodeURIComponent(shortcut.query)}`;
  }
  const cat = resolveCategoryShortcut(shortcut, categories);
  if (cat) return categoryPageHref(cat.slug);
  // Запасной сценарий: категория ещё не размечена как main — поиск по ярлыку.
  return `/catalog?search=${encodeURIComponent(shortcut.label)}`;
}
