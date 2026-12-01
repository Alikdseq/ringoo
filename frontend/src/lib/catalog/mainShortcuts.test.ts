import { describe, expect, it } from 'vitest';
import type { Category } from '@/types/api';
import {
  CATALOG_MAIN_SHORTCUTS,
  categoryPageHref,
  resolveCategoryShortcut,
  shortcutById,
  shortcutHref,
} from '@/lib/catalog/mainShortcuts';

function cat(
  partial: Pick<Category, 'id' | 'title' | 'slug'> &
    Partial<Pick<Category, 'parent' | 'children_count' | 'is_catalog_main'>>
): Category {
  return {
    id: partial.id,
    title: partial.title,
    slug: partial.slug,
    parent: partial.parent ?? null,
    description: null,
    image: null,
    sort_order: 0,
    is_active: true,
    is_catalog_main: partial.is_catalog_main ?? false,
    catalog_main_sort: 0,
    children_count: partial.children_count ?? 0,
    products_count: 0,
    created_at: '',
    updated_at: '',
  } as Category;
}

/** Упрощённое дерево как на ringoo15.store. */
function productionLikeTree(): Category[] {
  const root = cat({ id: 'root', title: 'Сотовые телефоны/планшеты', slug: '1' });
  const phones = cat({
    id: 'phones',
    title: 'Сотовые Телефоны',
    slug: '11',
    parent: root.id,
    is_catalog_main: true,
    children_count: 4,
  });
  const androids = cat({
    id: 'androids',
    title: 'Андроиды',
    slug: '00-00000200',
    parent: phones.id,
    children_count: 7,
  });
  const apple = cat({
    id: 'apple',
    title: 'APPLE',
    slug: 'apple-2',
    parent: phones.id,
    children_count: 7,
  });
  const samsung = cat({
    id: 'samsung',
    title: 'SAMSUNG',
    slug: 'samsung-2',
    parent: androids.id,
    children_count: 3,
  });
  const xiaomiPhones = cat({
    id: 'xiaomi-phones',
    title: 'XIAOMI',
    slug: 'xiaomi-2',
    parent: androids.id,
    children_count: 3,
  });
  const powerbanks = cat({
    id: 'pb',
    title: 'Доп.аккумуляторы',
    slug: '32',
    is_catalog_main: true,
    children_count: 8,
  });
  const xiaomiPower = cat({
    id: 'xiaomi-pb',
    title: 'XIAOMI',
    slug: 'xiaomi-10',
    parent: powerbanks.id,
    children_count: 0,
  });
  const casesIphone = cat({
    id: 'cases-iphone',
    title: 'iPhone',
    slug: 'iphone',
    parent: 'cases',
    children_count: 24,
  });
  const appliances = cat({
    id: 'app',
    title: 'Бытовая техника',
    slug: '6',
    is_catalog_main: true,
  });
  const headphones = cat({
    id: 'hp',
    title: 'Наушники',
    slug: '31',
    is_catalog_main: true,
  });
  const watches = cat({
    id: 'sw',
    title: 'Smart часы',
    slug: '33smart',
    is_catalog_main: true,
  });

  return [
    root,
    phones,
    androids,
    apple,
    samsung,
    xiaomiPhones,
    powerbanks,
    xiaomiPower,
    casesIphone,
    appliances,
    headphones,
    watches,
  ];
}

describe('mainShortcuts brand + category binding', () => {
  const cats = productionLikeTree();

  it('binds all seven shortcuts to category URLs without search', () => {
    for (const sc of CATALOG_MAIN_SHORTCUTS) {
      const href = shortcutHref(sc, cats, categoryPageHref);
      expect(href).toBeTruthy();
      expect(href).toMatch(/^\/catalog\/category\//);
      expect(href).not.toContain('search=');
    }
  });

  it('resolves Apple/Samsung/Xiaomi to phone subcategories', () => {
    expect(resolveCategoryShortcut(shortcutById('iphones')!, cats)?.slug).toBe('apple-2');
    expect(resolveCategoryShortcut(shortcutById('samsung')!, cats)?.slug).toBe('samsung-2');
    expect(resolveCategoryShortcut(shortcutById('xiaomi')!, cats)?.slug).toBe('xiaomi-2');
  });

  it('does not pick XIAOMI under powerbanks or iPhone cases', () => {
    expect(resolveCategoryShortcut(shortcutById('xiaomi')!, cats)?.slug).not.toBe('xiaomi-10');
    expect(resolveCategoryShortcut(shortcutById('iphones')!, cats)?.slug).not.toBe('iphone');
  });

  it('resolves four accessory/home mains', () => {
    expect(resolveCategoryShortcut(shortcutById('appliances')!, cats)?.slug).toBe('6');
    expect(resolveCategoryShortcut(shortcutById('headphones')!, cats)?.slug).toBe('31');
    expect(resolveCategoryShortcut(shortcutById('smartwatches')!, cats)?.slug).toBe('33smart');
    expect(resolveCategoryShortcut(shortcutById('powerbanks')!, cats)?.slug).toBe('32');
  });

  it('returns null when categories are empty (no search fallback)', () => {
    expect(shortcutHref(shortcutById('iphones')!, [], categoryPageHref)).toBeNull();
  });
});
