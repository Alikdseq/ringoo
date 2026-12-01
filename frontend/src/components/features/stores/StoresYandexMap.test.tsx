import { describe, expect, it, vi } from 'vitest';
import type { Store } from '@/types';

vi.mock('@tanstack/react-query', () => ({
  useQuery: () => ({ data: undefined }),
}));

import { isPublicStoreMapCandidate } from '@/lib/stores/publicStoreMap';
import { storeToMarker } from './StoresYandexMap';

function store(partial: Partial<Store> & Pick<Store, 'id' | 'name'>): Store {
  return {
    slug: partial.slug ?? partial.id,
    city: partial.city ?? 'Владикавказ',
    address: partial.address ?? 'ул. Тест, 1',
    phone: partial.phone ?? null,
    coordinates: partial.coordinates ?? null,
    working_hours: partial.working_hours ?? { monday: '10:00-20:00' },
    ...partial,
  };
}

describe('storeToMarker', () => {
  it('skips stores without coordinates', () => {
    expect(storeToMarker(store({ id: '1', name: 'A', coordinates: null }))).toBeNull();
  });

  it('skips non-finite coordinates', () => {
    expect(
      storeToMarker(
        store({
          id: '2',
          name: 'B',
          coordinates: { latitude: 'abc', longitude: '44.1' },
        })
      )
    ).toBeNull();
  });

  it('builds one marker per store with real coordinates', () => {
    const stores = [
      store({
        id: 's1',
        name: 'Кирова, 41',
        coordinates: { latitude: '43.024600', longitude: '44.681800' },
      }),
      store({
        id: 's2',
        name: 'Доватора, 5',
        coordinates: { latitude: '43.035000', longitude: '44.670000' },
      }),
      store({ id: 's3', name: 'Без координат', coordinates: null }),
    ];
    const markers = stores
      .map(s => storeToMarker(s, 's2'))
      .filter((m): m is NonNullable<typeof m> => Boolean(m));
    expect(markers).toHaveLength(2);
    expect(markers.map(m => m.id)).toEqual(['s1', 's2']);
    expect(markers[1]?.selected).toBe(true);
    expect(markers[0]?.coordinates).toEqual([43.0246, 44.6818]);
  });

  it('keeps distinct coordinates for eight retail stores (warehouse excluded from public map)', () => {
    const retail = Array.from({ length: 8 }, (_, i) =>
      store({
        id: `id-${i}`,
        name: `Store ${i}`,
        coordinates: {
          latitude: String(43.02 + i * 0.01),
          longitude: String(44.68 + i * 0.01),
        },
      })
    );
    const warehouse = store({
      id: 'tech-sklad',
      name: 'Склад',
      address: 'Склад',
      coordinates: null,
      is_warehouse: true,
    });
    const markers = [...retail, warehouse]
      .filter(isPublicStoreMapCandidate)
      .map(s => storeToMarker(s))
      .filter(Boolean);
    expect(markers).toHaveLength(8);
    const keys = new Set(markers.map(m => m!.coordinates.join(',')));
    expect(keys.size).toBe(8);
  });
});
