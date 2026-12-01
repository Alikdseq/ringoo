import { describe, expect, it } from 'vitest';
import type { Store } from '@/types';
import { isPublicStoreMapCandidate } from './publicStoreMap';

function store(partial: Partial<Store> & Pick<Store, 'id' | 'name'>): Store {
  return {
    slug: partial.slug ?? partial.id,
    city: partial.city ?? 'Владикавказ',
    address: partial.address ?? 'ул. Тест, 1',
    phone: null,
    coordinates: partial.coordinates ?? null,
    working_hours: null,
    ...partial,
  };
}

describe('isPublicStoreMapCandidate', () => {
  it('allows ordinary retail stores', () => {
    expect(
      isPublicStoreMapCandidate(
        store({
          id: '1',
          name: 'Кирова',
          coordinates: { latitude: '43.03', longitude: '44.68' },
        })
      )
    ).toBe(true);
  });

  it('hides warehouse labeled only as Склад without coords', () => {
    expect(
      isPublicStoreMapCandidate(
        store({
          id: 'w',
          name: 'Склад',
          address: 'Склад',
          is_warehouse: true,
          coordinates: null,
        })
      )
    ).toBe(false);
  });

  it('hides warehouse with Склад address even if coords somehow set', () => {
    expect(
      isPublicStoreMapCandidate(
        store({
          id: 'w2',
          name: 'Склад',
          address: 'Склад',
          is_warehouse: true,
          coordinates: { latitude: '43.0', longitude: '44.6' },
        })
      )
    ).toBe(false);
  });
});
