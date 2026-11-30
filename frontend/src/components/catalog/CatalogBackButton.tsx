'use client';

import { useRouter } from 'next/navigation';
import { ArrowLeft } from 'lucide-react';
import { cn } from '@/lib/theme/utils';

type CatalogBackButtonProps = {
  /** Запасной маршрут, если в истории браузера некуда возвращаться */
  fallbackHref?: string;
  className?: string;
  label?: string;
};

/**
 * Возврат на предыдущий шаг просмотра (history), иначе — в каталог.
 * Не подменяет системную кнопку «Назад» браузера.
 */
export function CatalogBackButton({
  fallbackHref = '/catalog',
  className,
  label = 'Назад',
}: CatalogBackButtonProps) {
  const router = useRouter();

  const handleClick = () => {
    if (typeof window !== 'undefined') {
      const ref = document.referrer;
      const sameOrigin = Boolean(ref) && ref.startsWith(window.location.origin);
      if (sameOrigin || window.history.length > 1) {
        router.back();
        return;
      }
    }
    router.push(fallbackHref);
  };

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
