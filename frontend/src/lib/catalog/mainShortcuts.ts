/**
 * Семь ярлыков быстрого каталога (главная).
 * Ведут только на существующие узлы 1С /catalog/category/{slug} — без ?search=.
 */

import type { Category } from '@/types/api';

export type CatalogMainShortcut = {
  id: string;
  label: string;
  kind: 'category';
  /** Точные Category.title из 1С / API (порядок = приоритет). */
  matchTitles: string[];
  /**
   * Известные slug с production (ringoo15) — используются только если
   * найденная категория проходит ancestor-фильтр.
   */
  preferredSlugs?: string[];
  /**
   * Категория должна лежать под одним из этих предков (title),
   * чтобы не спутать APPLE телефонов с Apple в зарядках/чехлах.
   */
  requireAncestorTitles?: string[];
};

/** Согласованный список для главной / разделов каталога. */
export const CATALOG_MAIN_SHORTCUTS: CatalogMainShortcut[] = [
  {
    id: 'iphones',
    label: 'IPhone',
    kind: 'category',
    matchTitles: ['APPLE', 'APPLE / IPhone'],
    preferredSlugs: ['apple-2'],
    requireAncestorTitles: ['Сотовые Телефоны', '1.1.Сотовые Телефоны'],
  },
  {
    id: 'samsung',
    label: 'Samsung',
    kind: 'category',
    matchTitles: ['SAMSUNG'],
    preferredSlugs: ['samsung-2'],
    requireAncestorTitles: ['Андроиды', 'Сотовые Телефоны', '1.1.Сотовые Телефоны'],
  },
  {
    id: 'xiaomi',
    label: 'Xiaomi',
    kind: 'category',
    matchTitles: ['XIAOMI'],
    preferredSlugs: ['xiaomi-2'],
    // Только ветка телефонов (не XIAOMI под Доп.аккумуляторы).
    requireAncestorTitles: ['Андроиды', 'Сотовые Телефоны', '1.1.Сотовые Телефоны'],
  },
  {
    id: 'appliances',
    label: 'Бытовая техника',
    kind: 'category',
    matchTitles: ['Бытовая техника', '6.Бытовая техника', 'Техника для дома'],
    preferredSlugs: ['6'],
  },
  {
    id: 'headphones',
    label: 'Наушники',
    kind: 'category',
    matchTitles: ['Наушники', '3.1.Наушники'],
    preferredSlugs: ['31'],
  },
  {
    id: 'smartwatches',
    label: 'Смарт-часы',
    kind: 'category',
    matchTitles: ['Smart часы', '3.3.Smart часы', 'Умные часы'],
    preferredSlugs: ['33smart'],
  },
  {
    id: 'powerbanks',
    label: 'Дополнительные аккумуляторы',
    kind: 'category',
    matchTitles: ['Доп.аккумуляторы', '3.2.Доп.аккумуляторы', 'Power Bank'],
    preferredSlugs: ['32'],
  },
];

function normalizeTitle(t: string): string {
  return t.trim().toLowerCase().replace(/\s+/g, ' ');
}

function buildParentMap(categories: Category[]): Map<string, Category> {
  const byId = new Map<string, Category>();
  for (const c of categories) byId.set(c.id, c);
  return byId;
}

function ancestorTitles(cat: Category, byId: Map<string, Category>): string[] {
  const out: string[] = [];
  let parentId = cat.parent ?? null;
  const seen = new Set<string>();
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId);
    const parent = byId.get(parentId);
    if (!parent) break;
    out.push(parent.title);
    parentId = parent.parent ?? null;
  }
  return out;
}

function passesAncestorFilter(
  cat: Category,
  byId: Map<string, Category>,
  requireAncestorTitles?: string[]
): boolean {
  if (!requireAncestorTitles?.length) return true;
  const wanted = new Set(requireAncestorTitles.map(normalizeTitle));
  return ancestorTitles(cat, byId).some(t => wanted.has(normalizeTitle(t)));
}

export function resolveCategoryShortcut(
  shortcut: CatalogMainShortcut,
  categories: Category[]
): Category | null {
  if (!categories.length) return null;
  const byId = buildParentMap(categories);

  if (shortcut.preferredSlugs?.length) {
    for (const slug of shortcut.preferredSlugs) {
      const hit = categories.find(c => c.slug === slug);
      if (hit && passesAncestorFilter(hit, byId, shortcut.requireAncestorTitles)) {
        return hit;
      }
    }
  }

  const wanted = shortcut.matchTitles.map(normalizeTitle);
  const exact = categories.filter(c => wanted.includes(normalizeTitle(c.title)));
  const exactOk = exact.filter(c =>
    passesAncestorFilter(c, byId, shortcut.requireAncestorTitles)
  );
  if (exactOk.length === 1) return exactOk[0];
  if (exactOk.length > 1) {
    // Предпочитаем узел с вложенными моделями (как APPLE → IPhone 11…17).
    return [...exactOk].sort(
      (a, b) => (b.children_count ?? 0) - (a.children_count ?? 0)
    )[0];
  }

  const partial = categories.filter(c =>
    shortcut.matchTitles.some(m => normalizeTitle(c.title).includes(normalizeTitle(m)))
  );
  const partialOk = partial.filter(c =>
    passesAncestorFilter(c, byId, shortcut.requireAncestorTitles)
  );
  if (partialOk.length === 1) return partialOk[0];
  if (partialOk.length > 1) {
    return [...partialOk].sort(
      (a, b) => (b.children_count ?? 0) - (a.children_count ?? 0)
    )[0];
  }
  return null;
}

/** null — категория ещё не найдена; search-fallback запрещён. */
export function shortcutHref(
  shortcut: CatalogMainShortcut,
  categories: Category[],
  categoryPageHref: (slug: string) => string
): string | null {
  const cat = resolveCategoryShortcut(shortcut, categories);
  if (!cat) return null;
  return categoryPageHref(cat.slug);
}

export function shortcutById(id: string): CatalogMainShortcut | undefined {
  return CATALOG_MAIN_SHORTCUTS.find(s => s.id === id);
}

export function categoryPageHref(slug: string): string {
  return `/catalog/category/${encodeURIComponent(slug)}`;
}
