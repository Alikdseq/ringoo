'use client';

import { useParams } from 'next/navigation';
import { useQuery, useMutation } from '@tanstack/react-query';
import Link from 'next/link';
import { AdminQueryError } from '@/components/admin/AdminQueryError';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Loading } from '@/components/ui/Loading';
import {
  getAdminUser,
  updateAdminUser,
  RINGOO_ADMIN_GROUPS,
  hasAdministratorRole,
} from '@/lib/api/services/adminUsers.service';
import { useState } from 'react';
import { formatRuDateTime } from '@/lib/format-date';

interface RouteParams {
  id: string;
}

export default function AdminUserDetailPage() {
  const params = useParams() as unknown as RouteParams;
  const userId = params.id;

  const {
    data: user,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['admin', 'user', userId],
    queryFn: () => getAdminUser(userId),
    retry: (failureCount, err) => {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 404 || status === 403 || status === 401) return false;
      return failureCount < 1;
    },
  });

  const updateMutation = useMutation({
    mutationFn: (payload: {
      is_active?: boolean;
      is_staff?: boolean;
      groups?: string[];
      grant_administrator_role?: boolean;
    }) => updateAdminUser(userId, payload),
    onSuccess: () => {
      setDraftGroups(null);
      void refetch();
    },
  });

  const [draftGroups, setDraftGroups] = useState<string[] | null>(null);

  // B8-007: isError до `!user`, иначе spinner навсегда.
  if (isError) {
    return (
      <AdminQueryError
        error={error}
        resourceLabel="пользователь"
        backHref="/admin/users"
        onRetry={() => {
          void refetch();
        }}
      />
    );
  }

  if (isLoading || !user) {
    return (
      <div className="flex min-h-[300px] items-center justify-center">
        <Loading />
      </div>
    );
  }

  const fullName = [user.profile?.last_name, user.profile?.first_name, user.profile?.middle_name]
    .filter(Boolean)
    .join(' ');

  const created = formatRuDateTime(user.created_at);
  const groups = draftGroups ?? user.groups ?? [];
  const groupsDirty =
    [...(user.groups ?? [])].sort().join(',') !== [...groups].sort().join(',');
  const isAdministrator = hasAdministratorRole(user);
  const canManageRoles = user.is_superuser !== true;

  const toggleGroup = (name: string) => {
    setDraftGroups(prev => {
      const base = prev ?? user.groups ?? [];
      return base.includes(name) ? base.filter(g => g !== name) : [...base, name];
    });
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-zinc-900">Пользователь</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {user.phone} {user.email ? `• ${user.email}` : ''}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant={user.is_active ? 'outline' : 'primary'}
            size="sm"
            onClick={() => updateMutation.mutate({ is_active: !user.is_active })}
            disabled={updateMutation.isPending}
          >
            {user.is_active ? 'Заблокировать' : 'Разблокировать'}
          </Button>
          {user.is_active ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="border-red-200 text-red-700 hover:bg-red-50"
              disabled={updateMutation.isPending}
              onClick={() => {
                const ok = window.confirm(
                  `Удалить (деактивировать) пользователя ${user.phone}?\n\nЗаказы и финансовая история сохранятся.`
                );
                if (!ok) return;
                updateMutation.mutate({ is_active: false });
              }}
            >
              Удалить
            </Button>
          ) : null}
          {canManageRoles ? (
            <>
              <Button
                type="button"
                variant={user.is_staff ? 'outline' : 'primary'}
                size="sm"
                onClick={() => updateMutation.mutate({ is_staff: !user.is_staff })}
                disabled={updateMutation.isPending}
              >
                {user.is_staff ? 'Снять права staff' : 'Выдать staff'}
              </Button>
              <Button
                type="button"
                variant={isAdministrator ? 'outline' : 'primary'}
                size="sm"
                onClick={() =>
                  updateMutation.mutate({ grant_administrator_role: !isAdministrator })
                }
                disabled={updateMutation.isPending}
              >
                {isAdministrator ? 'Снять роль администратора' : 'Назначить администратором'}
              </Button>
            </>
          ) : (
            <span className="self-center text-xs text-zinc-500">Суперпользователь</span>
          )}
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-[1.4fr,1.2fr]">
        {/* Профиль и адреса */}
        <Card className="space-y-4 p-4">
          <h2 className="text-sm font-semibold text-zinc-900">Профиль</h2>
          <div className="space-y-2 text-sm">
            <div>
              <span className="text-zinc-500">ФИО:</span>{' '}
              <span className="font-medium text-zinc-900">{fullName || '—'}</span>
            </div>
            <div>
              <span className="text-zinc-500">Дата регистрации:</span>{' '}
              <span className="text-zinc-900">{created}</span>
            </div>
            <div>
              <span className="text-zinc-500">Дата рождения:</span>{' '}
              <span className="text-zinc-900">{user.profile?.birth_date ?? '—'}</span>
            </div>
            <div>
              <span className="text-zinc-500">Пол:</span>{' '}
              <span className="text-zinc-900">{user.profile?.gender ?? '—'}</span>
            </div>
            <div className="rounded-lg border border-zinc-100 bg-zinc-50 p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                Синхронизация с 1С
              </p>
              <p className="mt-1 text-sm text-zinc-900">
                Статус: {user.onec_partner_status || 'none'}
              </p>
              <p className="mt-1 font-mono text-xs text-zinc-600">
                ID: {user.onec_partner_id || '—'}
              </p>
              {user.onec_partner_synced_at ? (
                <p className="mt-1 text-xs text-zinc-500">
                  Обновлено: {formatRuDateTime(user.onec_partner_synced_at)}
                </p>
              ) : null}
              {user.onec_partner_last_error ? (
                <p className="mt-1 text-xs text-red-600">{user.onec_partner_last_error}</p>
              ) : null}
            </div>
          </div>

          <div className="mt-4 space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
              Адреса доставки
            </h3>
            {user.delivery_addresses.length === 0 ? (
              <p className="text-sm text-zinc-500">Адреса ещё не добавлены.</p>
            ) : (
              <ul className="space-y-2 text-sm">
                {user.delivery_addresses.map(addr => (
                  <li key={addr.id} className="rounded-lg border border-zinc-200 p-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-zinc-900">{addr.title}</span>
                      {addr.is_default && (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-700">
                          Основной
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-zinc-600">
                      {addr.city}, {addr.street}, {addr.house}
                      {addr.apartment ? `, кв. ${addr.apartment}` : ''}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        <Card className="space-y-4 p-4">
          <h2 className="text-sm font-semibold text-zinc-900">Группы доступа ringoo_*</h2>
          <p className="text-xs text-zinc-500">
            Назначать группы может только суперпользователь. Без групп пункты меню админки
            скрыты. Кнопка «Назначить администратором» выдаёт staff и все операционные группы
            ниже (это не суперпользователь).
          </p>
          {isAdministrator ? (
            <p className="rounded-md bg-emerald-50 px-2 py-1 text-xs text-emerald-800">
              Сейчас: роль администратора (staff + все операционные группы).
            </p>
          ) : null}
          <ul className="space-y-2">
            {RINGOO_ADMIN_GROUPS.map(name => (
              <li key={name}>
                <label className="inline-flex items-center gap-2 text-sm text-zinc-700">
                  <input
                    type="checkbox"
                    checked={groups.includes(name)}
                    onChange={() => toggleGroup(name)}
                  />
                  <span className="font-mono text-xs">{name}</span>
                </label>
              </li>
            ))}
          </ul>
          <Button
            type="button"
            size="sm"
            disabled={!groupsDirty || updateMutation.isPending}
            onClick={() => {
              updateMutation.mutate(
                { groups },
                {
                  onSuccess: () => setDraftGroups(null),
                }
              );
            }}
          >
            Сохранить группы
          </Button>
          {updateMutation.isError ? (
            <p className="text-xs text-red-600">
              Не удалось сохранить группы (нужны права суперпользователя).
            </p>
          ) : null}
        </Card>

        <Card className="space-y-4 p-4">
          <h2 className="text-sm font-semibold text-zinc-900">Заказы</h2>
          <div className="text-sm">
            <span className="text-zinc-500">История заказов:</span>{' '}
            <Link
              href={`/admin/orders?search=${encodeURIComponent(user.phone)}`}
              className="text-[var(--color-brand)] hover:underline"
            >
              смотреть заказы пользователя
            </Link>
          </div>
        </Card>
      </div>
    </div>
  );
}
