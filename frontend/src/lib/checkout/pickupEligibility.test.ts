import { describe, expect, it } from 'vitest';
import type { Store } from '@/types';
import { getDisabledStoreIdsForCart } from './pickupEligibility';

function store(partial: Partial<Store> & Pick<Store, 'id' | 'slug' | 'name'>): Store {
  return {
    city: 'Владикавказ',
    address: 'ул. Тест',
    is_active: true,
    is_warehouse: false,
    ...partial,
  };
}

const vatutina = store({ id: 'vat', slug: 'vatutina-33', name: 'Ватутина' });
const vlad = store({ id: 'vlad', slug: 'vladikavkazskaya-35', name: 'Владикавказская' });
const beslan = store({ id: 'bes', slug: 'beslan-sigova-52', name: 'Беслан' });
const warehouse = store({
  id: 'wh',
  slug: 'tech-sklad',
  name: 'Склад',
  is_warehouse: true,
});

describe('getDisabledStoreIdsForCart', () => {
  it('scenario A: two retail sources → both pickups enabled, warehouse disabled', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad, warehouse],
      qtyByProduct: new Map([
        ['phone', 1],
        ['hp', 1],
      ]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [{ store: 'vat', available_quantity: 1 }],
            internalWarehouseAvailable: 0,
          },
        ],
        [
          'hp',
          {
            results: [{ store: 'vlad', available_quantity: 1 }],
            internalWarehouseAvailable: 0,
          },
        ],
      ]),
      deliveryType: 'pickup',
      stockPendingOrError: false,
    });
    expect(disabled).toEqual(['wh']);
  });

  it('scenario B: retail + warehouse-only → every retail pickup enabled', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad, beslan, warehouse],
      qtyByProduct: new Map([
        ['phone', 1],
        ['hp', 2],
      ]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [{ store: 'vlad', available_quantity: 1 }],
            internalWarehouseAvailable: 0,
          },
        ],
        [
          'hp',
          {
            results: [],
            internalWarehouseAvailable: 2,
          },
        ],
      ]),
      deliveryType: 'pickup',
      stockPendingOrError: false,
    });
    expect(disabled).toEqual(['wh']);
  });

  it('scenario C: warehouse-only → every retail pickup enabled', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad, warehouse],
      qtyByProduct: new Map([['phone', 1]]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [],
            internalWarehouseAvailable: 5,
          },
        ],
      ]),
      deliveryType: 'pickup',
      stockPendingOrError: false,
    });
    expect(disabled).toEqual(['wh']);
  });

  it('pickup: retail + warehouse below need → store disabled', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad],
      qtyByProduct: new Map([['phone', 3]]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [{ store: 'vlad', available_quantity: 1 }],
            internalWarehouseAvailable: 1,
          },
        ],
      ]),
      deliveryType: 'pickup',
      stockPendingOrError: false,
    });
    expect(disabled.sort()).toEqual(['vat', 'vlad'].sort());
  });

  it('scenario D: single retail stock → other retail still selectable via transfer', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad, beslan],
      qtyByProduct: new Map([['phone', 1]]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [{ store: 'vlad', available_quantity: 1 }],
            internalWarehouseAvailable: 0,
          },
        ],
      ]),
      deliveryType: 'pickup',
      stockPendingOrError: false,
    });
    expect(disabled).toEqual([]);
  });

  it('blocks all retail while stock is loading or failed', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad],
      qtyByProduct: new Map([['phone', 1]]),
      stockByProduct: new Map(),
      deliveryType: 'pickup',
      stockPendingOrError: true,
    });
    expect(disabled.sort()).toEqual(['vat', 'vlad'].sort());
  });

  it('delivery stays local-only (warehouse stock does not unlock other stores)', () => {
    const disabled = getDisabledStoreIdsForCart({
      stores: [vatutina, vlad],
      qtyByProduct: new Map([['phone', 1]]),
      stockByProduct: new Map([
        [
          'phone',
          {
            results: [],
            internalWarehouseAvailable: 3,
          },
        ],
      ]),
      deliveryType: 'delivery',
      stockPendingOrError: false,
    });
    expect(disabled.sort()).toEqual(['vat', 'vlad'].sort());
  });
});
