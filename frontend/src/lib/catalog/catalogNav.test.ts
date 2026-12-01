import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearCatalogScroll,
  consumeCatalogOpenAtTop,
  consumeCatalogRestoreScroll,
  markCatalogOpenAtTop,
  markCatalogRestoreScroll,
  restoreCatalogScroll,
  saveCatalogScroll,
} from '@/lib/catalog/catalogNav';

describe('catalogNav scroll helpers', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      cb(0);
      return 0;
    });
  });

  afterEach(() => {
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it('does not restore stale scroll without restore-once intent', () => {
    saveCatalogScroll('/catalog', 800);
    const scrollTo = vi.fn();
    vi.stubGlobal('scrollTo', scrollTo);
    restoreCatalogScroll('/catalog');
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it('clears saved scroll for a catalog url', () => {
    saveCatalogScroll('/catalog', 800);
    clearCatalogScroll('/catalog');
    markCatalogRestoreScroll();
    const scrollTo = vi.fn();
    vi.stubGlobal('scrollTo', scrollTo);
    restoreCatalogScroll('/catalog');
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it('forces top once after markCatalogOpenAtTop and ignores saved y', () => {
    saveCatalogScroll('/catalog/category/apple-2', 1200);
    markCatalogOpenAtTop();
    const scrollTo = vi.fn();
    vi.stubGlobal('scrollTo', scrollTo);
    restoreCatalogScroll('/catalog/category/apple-2');
    expect(scrollTo.mock.calls.length).toBeGreaterThanOrEqual(1);
    expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'auto' });
    expect(scrollTo.mock.calls.every(c => c[0]?.top === 0)).toBe(true);
    expect(consumeCatalogOpenAtTop()).toBe(false);

    scrollTo.mockClear();
    saveCatalogScroll('/catalog/category/apple-2', 400);
    markCatalogRestoreScroll();
    restoreCatalogScroll('/catalog/category/apple-2');
    expect(scrollTo).toHaveBeenCalledWith({ top: 400, behavior: 'auto' });
    expect(consumeCatalogRestoreScroll()).toBe(false);
  });
});
