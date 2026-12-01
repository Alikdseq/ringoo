'use client';

import { useRouter, usePathname, useSearchParams } from 'next/navigation';
import { ArrowLeft } from 'lucide-react';
import { cn } from '@/lib/theme/utils';
import {
  catalogLocationKey,
  clearCatalogScroll,
  getCatalogReturnUrl,
  isCatalogPath,
  isProductPath,
  markCatalogOpenAtTop,
  markCatalogRestoreScroll,
  peekPreviousCatalogUrl,
  popCatalogBackTarget,
  saveCatalogScroll,
} from '@/lib/catalog/catalogNav';

type CatalogBackButtonProps = {
  /** Куда идти, если в стеке каталога нет предыдущего шага */
  fallbackHref?: string;
  className?: string;
  label?: string;
  /** sticky/fixed — видна при прокрутке каталога */
  variant?: 'inline' | 'floating';
};

/**
 * Назад только в контексте каталога (стек sessionStorage), без ухода на внешние сайты.
 */
export function CatalogBackButton({
  fallbackHref = '/catalog',
  className,
  label = 'Назад',
  variant = 'inline',
}: CatalogBackButtonProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const handleClick = () => {
    if (isProductPath(pathname)) {
      // С карточки товара — всегда в начало каталога, без restore старого scrollY.
      const ret = getCatalogReturnUrl() || fallbackHref;
      clearCatalogScroll(ret);
      markCatalogOpenAtTop();
      router.push(ret);
      return;
    }

    if (isCatalogPath(pathname)) {
      const current = catalogLocationKey(pathname, searchParams.toString());
      if (typeof window !== 'undefined') {
        saveCatalogScroll(current, window.scrollY);
      }
      const prev = peekPreviousCatalogUrl(current);
      if (prev) {
        popCatalogBackTarget(current);
        markCatalogRestoreScroll();
        router.push(prev);
        return;
      }
      router.push(fallbackHref);
      return;
    }

    router.push(fallbackHref);
  };

  if (variant === 'floating') {
    return (
      <button
        type="button"
        onClick={handleClick}
        className={cn(
          'fixed bottom-[max(5.5rem,calc(env(safe-area-inset-bottom)+4.5rem))] left-4 z-40 inline-flex min-h-[44px] items-center gap-1.5 rounded-full border border-border bg-white/95 px-3.5 py-2 text-sm font-medium text-foreground shadow-md backdrop-blur transition hover:bg-zinc-50 lg:bottom-8 lg:left-6',
          className
        )}
        aria-label={label}
      >
        <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden />
        <span className="hidden sm:inline">{label}</span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      className={cn(
        'inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-2 py-1.5 text-sm font-medium text-foreground-muted transition-colors hover:bg-zinc-100 hover:text-foreground lg:min-h-0',
        className
      )}
      aria-label={label}
    >
      <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden />
      {label}
    </button>
  );
}
