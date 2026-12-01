'use client';

import { useMemo } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { MapPin, Clock } from 'lucide-react';
import type { Store } from '@/types';
import { getStores } from '@/lib/api/services/stores.service';
import { getFriendlyErrorMessage } from '@/lib/errors';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { useHomePageCopy } from '@/lib/locales/useHomePageCopy';
import { cn } from '@/lib/theme/utils';
import { HOME_SECTION_CLASS, HOME_SECTION_INNER_CLASS } from '@/lib/theme/spacing';
import { formatWorkingHours } from '@/lib/stores/workingHours';
import { isPublicStoreMapCandidate } from '@/lib/stores/publicStoreMap';
import dynamic from 'next/dynamic';

const StoresMapDynamic = dynamic(
  () =>
    import('@/components/features/stores/StoresMap').then(m => ({
      default: m.StoresMap,
    })),
  {
    loading: () => <div className="h-[320px] w-full animate-pulse rounded-[32px] bg-zinc-100" />,
    ssr: false,
  }
);

function buildYandexRouteUrl(store: Store): string {
  if (store.coordinates) {
    const lon = store.coordinates.longitude;
    const lat = store.coordinates.latitude;
    return `https://yandex.ru/maps/?pt=${lon},${lat}&z=16`;
  }
  const query = encodeURIComponent([store.city, store.address].filter(Boolean).join(', '));
  return `https://yandex.ru/maps/?text=${query}`;
}

export function NearbyStoresSection() {
  const home = useHomePageCopy();
  const ns = home.nearbyStores;

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['stores', 'home-nearby'],
    queryFn: () => getStores({ is_active: true }),
    staleTime: 5 * 60 * 1000,
  });

  const stores = useMemo(() => {
    const list = (data?.results ?? []).filter(isPublicStoreMapCandidate);
    list.sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    return list;
  }, [data?.results]);

  const top3 = useMemo(() => stores.slice(0, 3), [stores]);

  const errorText = isError ? getFriendlyErrorMessage(error) : null;

  return (
    <section className={HOME_SECTION_CLASS}>
      <div className={HOME_SECTION_INNER_CLASS}>
        <div className="mb-6 flex flex-col gap-4 max-md:items-stretch md:flex-row md:items-end md:justify-between">
          <div className="min-w-0">
            <h2 className="text-2xl font-semibold leading-tight tracking-tight text-foreground sm:text-3xl">
              {ns.title}
            </h2>
            <p className="mt-2 max-w-none text-sm text-foreground-muted sm:text-base">
              {ns.subtitle}
            </p>
          </div>
          <div className="flex flex-wrap gap-2 max-md:w-full md:shrink-0 md:justify-end">
            <Button
              asChild
              variant="secondary"
              size="sm"
              className="max-md:flex-1 sm:max-md:flex-none"
            >
              <Link href="/stores">{ns.allStores}</Link>
            </Button>
          </div>
        </div>

        {isLoading ? (
          <div className="grid gap-6 lg:grid-cols-[1.2fr_0.8fr]">
            <div className="h-[320px] animate-pulse rounded-[32px] border border-border bg-zinc-100" />
            <div className="space-y-3">
              <div className="h-[98px] animate-pulse rounded-[28px] border border-border bg-zinc-100" />
              <div className="h-[98px] animate-pulse rounded-[28px] border border-border bg-zinc-100" />
              <div className="h-[98px] animate-pulse rounded-[28px] border border-border bg-zinc-100" />
            </div>
          </div>
        ) : errorText ? (
          <div className="rounded-2xl border border-border bg-white p-6 text-sm text-foreground-muted">
            {errorText}
          </div>
        ) : stores.length === 0 ? (
          <div className="rounded-2xl border border-border bg-white p-6 text-sm text-foreground-muted">
            Сейчас нет активных магазинов для отображения.
          </div>
        ) : (
          <div className="grid gap-6 lg:grid-cols-[1.2fr_0.8fr]">
            <Card className="relative overflow-hidden rounded-[32px] border border-border bg-white p-0">
              <StoresMapDynamic stores={stores} />
            </Card>

            <div className="space-y-3">
              {top3.map(store => {
                const hours = formatWorkingHours(store.working_hours);
                return (
                  <Card
                    key={store.id}
                    className={cn(
                      'rounded-[28px] border border-border bg-white p-5',
                      'transition-shadow hover:shadow-md'
                    )}
                  >
                    <div className="flex items-start justify-between gap-4">
                      <div className="min-w-0">
                        <p className="font-semibold text-foreground">{store.name}</p>
                        <p className="mt-1 flex items-start gap-2 text-sm text-foreground-muted">
                          <MapPin className="mt-0.5 h-4 w-4 shrink-0" />
                          <span className="line-clamp-2">
                            {store.city}, {store.address}
                          </span>
                        </p>
                        {hours !== '—' && (
                          <p className="mt-2 flex items-center gap-2 text-sm text-foreground-muted">
                            <Clock className="h-4 w-4 shrink-0" />
                            <span>{hours}</span>
                          </p>
                        )}
                      </div>
                      <div className="shrink-0 text-right">
                        <a
                          href={buildYandexRouteUrl(store)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex text-sm font-medium text-brand hover:underline"
                        >
                          {ns.route}
                        </a>
                      </div>
                    </div>
                  </Card>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
