import { describe, expect, it } from 'vitest';
import { filterVisibleStockRows, isStockRowVisible } from './stockRowVisibility';

type Row = {
  id: string;
  store: string;
  quantity: number;
  reserved_quantity?: number;
  onec_series_id?: string;
};

describe('isStockRowVisible', () => {
  it('скрывает строку с нулевым остатком (сценарий 1)', () => {
    expect(isStockRowVisible({ quantity: 0 })).toBe(false);
  });

  it('показывает строку с положительным остатком (сценарии 2, 3)', () => {
    expect(isStockRowVisible({ quantity: 1 })).toBe(true);
    expect(isStockRowVisible({ quantity: 5 })).toBe(true);
  });

  it('не принимает null, undefined и NaN за наличие товара', () => {
    expect(isStockRowVisible({ quantity: null })).toBe(false);
    expect(isStockRowVisible({ quantity: undefined })).toBe(false);
    expect(isStockRowVisible({ quantity: Number.NaN })).toBe(false);
  });

  it('не скрывает полностью зарезервированную строку с quantity > 0 (сценарий 7)', () => {
    const row: Row = { id: 'a', store: 's1', quantity: 4, reserved_quantity: 4 };
    expect(isStockRowVisible(row)).toBe(true);
  });
});

describe('filterVisibleStockRows', () => {
  it('после перемещения со склада-источника показывает только новый магазин (сценарий 4)', () => {
    const rows: Row[] = [
      { id: 'sklad', store: 'Склад', quantity: 0 },
      { id: 'dovatora', store: 'Доватора, 5', quantity: 3 },
    ];
    expect(filterVisibleStockRows(rows).map(r => r.id)).toEqual(['dovatora']);
  });

  it('строка снова появляется, когда остаток на ранее пустом складе стал больше 0 (сценарий 5)', () => {
    const before: Row[] = [{ id: 'sklad', store: 'Склад', quantity: 0 }];
    expect(filterVisibleStockRows(before)).toEqual([]);

    const after: Row[] = [{ id: 'sklad', store: 'Склад', quantity: 2 }];
    expect(filterVisibleStockRows(after).map(r => r.id)).toEqual(['sklad']);
  });

  it('общий остаток по всем строкам не меняется из-за скрытия нулевых (сценарий 6)', () => {
    const rows: Row[] = [
      { id: 'a', store: 's1', quantity: 0 },
      { id: 'b', store: 's2', quantity: 5 },
      { id: 'c', store: 's3', quantity: 0 },
      { id: 'd', store: 's4', quantity: 7 },
    ];
    const sum = (list: Row[]) => list.reduce((acc, r) => acc + r.quantity, 0);
    expect(sum(filterVisibleStockRows(rows))).toBe(sum(rows));
    expect(sum(rows)).toBe(12);
  });

  it('несколько серий одного товара в одном магазине: скрывается только нулевая серия (сценарий 8)', () => {
    const rows: Row[] = [
      { id: 'ser1', store: 's1', quantity: 0, onec_series_id: 'SERIES-001' },
      { id: 'ser2', store: 's1', quantity: 2, onec_series_id: 'SERIES-002' },
      { id: 'ser3', store: 's1', quantity: 1, onec_series_id: 'SERIES-003' },
    ];
    expect(filterVisibleStockRows(rows).map(r => r.id)).toEqual(['ser2', 'ser3']);
  });

  it('не мутирует исходный массив и не удаляет записи', () => {
    const rows: Row[] = [
      { id: 'a', store: 's1', quantity: 0 },
      { id: 'b', store: 's2', quantity: 1 },
    ];
    const snapshot = JSON.stringify(rows);
    filterVisibleStockRows(rows);
    expect(JSON.stringify(rows)).toBe(snapshot);
    expect(rows).toHaveLength(2);
  });

  it('возвращает пустой массив, если все строки нулевые', () => {
    expect(filterVisibleStockRows([{ quantity: 0 }, { quantity: 0 }])).toEqual([]);
  });
});
