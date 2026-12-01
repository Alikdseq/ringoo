/**
 * Навигация внутри каталога: стек URL + точка возврата с карточки товара.
 * Не использует произвольный browser history (чтобы не уходить на внешние сайты).
 */

const STACK_KEY = 'ringoo_catalog_nav_stack';
const RETURN_KEY = 'ringoo_catalog_return_url';
const SCROLL_PREFIX = 'ringoo_catalog_scroll:';
/** Один раз открыть каталог с верха (PDP «Назад» / вход снаружи каталога). */
const FORCE_TOP_KEY = 'ringoo_catalog_force_top';
/** Один раз восстановить scrollY (кнопка «Назад» внутри каталога). */
const RESTORE_ONCE_KEY = 'ringoo_catalog_restore_once';
const MAX_STACK = 40;

export function isCatalogPath(pathname: string): boolean {
  return pathname === '/catalog' || pathname.startsWith('/catalog/');
}

export function isProductPath(pathname: string): boolean {
  return pathname.startsWith('/products/');
}

function readStack(): string[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = sessionStorage.getItem(STACK_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter(u => typeof u === 'string') : [];
  } catch {
    return [];
  }
}

function writeStack(stack: string[]) {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(STACK_KEY, JSON.stringify(stack.slice(-MAX_STACK)));
  } catch {
    /* ignore quota */
  }
}

export function catalogLocationKey(pathname: string, search = ''): string {
  const qs = search.startsWith('?') ? search : search ? `?${search}` : '';
  return `${pathname}${qs}`;
}

/** Запомнить текущую страницу каталога (стек + return URL для PDP). */
export function rememberCatalogLocation(pathname: string, search = ''): void {
  if (typeof window === 'undefined' || !isCatalogPath(pathname)) return;
  const url = catalogLocationKey(pathname, search);
  const stack = readStack();
  if (stack[stack.length - 1] !== url) {
    stack.push(url);
    writeStack(stack);
  }
  try {
    sessionStorage.setItem(RETURN_KEY, url);
  } catch {
    /* ignore */
  }
}

/** Предыдущий URL каталога относительно current (или null). */
export function peekPreviousCatalogUrl(currentUrl: string): string | null {
  const stack = readStack();
  for (let i = stack.length - 1; i >= 0; i -= 1) {
    if (stack[i] !== currentUrl) return stack[i];
  }
  return null;
}

/** Убрать текущий URL с вершины стека и вернуть предыдущий каталожный. */
export function popCatalogBackTarget(currentUrl: string): string | null {
  const stack = readStack();
  while (stack.length && stack[stack.length - 1] === currentUrl) {
    stack.pop();
  }
  const prev = stack.length ? stack[stack.length - 1] : null;
  writeStack(stack);
  return prev;
}

export function getCatalogReturnUrl(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const url = sessionStorage.getItem(RETURN_KEY);
    if (!url) return null;
    const path = url.split('?')[0] ?? '';
    return isCatalogPath(path) ? url : null;
  } catch {
    return null;
  }
}

export function saveCatalogScroll(url: string, y: number): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(`${SCROLL_PREFIX}${url}`, String(Math.max(0, Math.round(y))));
  } catch {
    /* ignore */
  }
}

export function clearCatalogScroll(url: string): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.removeItem(`${SCROLL_PREFIX}${url}`);
  } catch {
    /* ignore */
  }
}

/** Следующий заход в каталог — только с scrollY=0 (после «Назад» с карточки товара). */
export function markCatalogOpenAtTop(): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(FORCE_TOP_KEY, '1');
  } catch {
    /* ignore */
  }
}

/** true один раз, если был markCatalogOpenAtTop(); флаг снимается. */
export function consumeCatalogOpenAtTop(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    if (sessionStorage.getItem(FORCE_TOP_KEY) !== '1') return false;
    sessionStorage.removeItem(FORCE_TOP_KEY);
    return true;
  } catch {
    return false;
  }
}

/** Следующий заход в каталог — восстановить сохранённый scrollY (только внутри каталога). */
export function markCatalogRestoreScroll(): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(RESTORE_ONCE_KEY, '1');
  } catch {
    /* ignore */
  }
}

/** true один раз, если был markCatalogRestoreScroll(); флаг снимается. */
export function consumeCatalogRestoreScroll(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    if (sessionStorage.getItem(RESTORE_ONCE_KEY) !== '1') return false;
    sessionStorage.removeItem(RESTORE_ONCE_KEY);
    return true;
  } catch {
    return false;
  }
}

function scrollCatalogToTop(): void {
  const toTop = () => window.scrollTo({ top: 0, behavior: 'auto' });
  // Сразу + следующий кадр: перекрыть восстановление scroll у Next/router cache.
  toTop();
  requestAnimationFrame(() => {
    toTop();
    requestAnimationFrame(toTop);
  });
}

/**
 * Применить отложенный scroll-intent:
 * - force-top → scrollY=0;
 * - restore-once → сохранённый Y;
 * - иначе ничего (не трогаем stale sessionStorage и не мешаем фильтрам).
 */
export function restoreCatalogScroll(url: string): void {
  if (typeof window === 'undefined') return;
  try {
    if (consumeCatalogOpenAtTop()) {
      // Сбросить чужой restore-once, если остался в sessionStorage.
      consumeCatalogRestoreScroll();
      clearCatalogScroll(url);
      scrollCatalogToTop();
      return;
    }
    if (!consumeCatalogRestoreScroll()) {
      return;
    }
    const raw = sessionStorage.getItem(`${SCROLL_PREFIX}${url}`);
    if (raw == null) return;
    const y = Number(raw);
    if (!Number.isFinite(y)) return;
    requestAnimationFrame(() => {
      window.scrollTo({ top: y, behavior: 'auto' });
    });
  } catch {
    /* ignore */
  }
}
