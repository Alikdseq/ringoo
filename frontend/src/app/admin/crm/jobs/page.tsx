'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import {
  getAdminJobApplications,
  type JobApplicationStatus,
} from '@/lib/api/services/adminJobApplications.service';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { Loading } from '@/components/ui/Loading';
import { formatRuDateTime } from '@/lib/format-date';

export default function AdminJobApplicationsPage() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<'' | JobApplicationStatus>('');
  const [search, setSearch] = useState('');

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['admin', 'crm', 'jobs', { page, status, search }],
    queryFn: () =>
      getAdminJobApplications({
        page,
        status: status || undefined,
        search: search || undefined,
      }),
  });

  const items = data?.results ?? [];
  const total = data?.count ?? 0;
  const pageSize = items.length > 0 ? items.length : 20;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-zinc-900">Заявки на работу</h1>
          <p className="mt-1 text-sm text-zinc-500">
            <Link href="/admin/crm" className="hover:underline">
              ← Все заявки
            </Link>
          </p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
          <RefreshCw className={`mr-2 h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} />
          Обновить
        </Button>
      </div>

      <Card className="grid gap-3 p-4 sm:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-zinc-500">Статус</label>
          <select
            value={status}
            onChange={e => {
              setStatus(e.target.value as '' | JobApplicationStatus);
              setPage(1);
            }}
            className="w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm"
          >
            <option value="">Все</option>
            <option value="new">Новые</option>
            <option value="in_review">На рассмотрении</option>
            <option value="hired">Принят</option>
            <option value="rejected">Отказ</option>
            <option value="closed">Закрытые</option>
          </select>
        </div>
        <div className="sm:col-span-2">
          <label className="mb-1 block text-xs font-medium text-zinc-500">Поиск</label>
          <Input
            value={search}
            onChange={e => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="ФИО, телефон, номер заявки"
          />
        </div>
      </Card>

      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex min-h-[200px] items-center justify-center">
            <Loading />
          </div>
        ) : isError ? (
          <p className="p-4 text-sm text-red-600">Не удалось загрузить заявки.</p>
        ) : items.length === 0 ? (
          <p className="p-4 text-sm text-zinc-500">Заявок пока нет.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-left text-sm">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                <tr>
                  <th className="px-4 py-3">Номер</th>
                  <th className="px-4 py-3">Кандидат</th>
                  <th className="px-4 py-3">Телефон</th>
                  <th className="px-4 py-3">Статус</th>
                  <th className="px-4 py-3">Дата</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {items.map(item => (
                  <tr key={item.id} className="hover:bg-zinc-50">
                    <td className="px-4 py-3">
                      <Link
                        href={`/admin/crm/jobs/${item.id}`}
                        className="font-medium text-zinc-900 hover:underline"
                      >
                        {item.application_number}
                      </Link>
                    </td>
                    <td className="px-4 py-3">{item.full_name}</td>
                    <td className="px-4 py-3">{item.phone}</td>
                    <td className="px-4 py-3">{item.status_display}</td>
                    <td className="px-4 py-3 text-zinc-500">{formatRuDateTime(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-sm">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page <= 1}
            onClick={() => setPage(p => Math.max(1, p - 1))}
          >
            Назад
          </Button>
          <span className="text-zinc-500">
            Стр. {page} из {totalPages}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page >= totalPages}
            onClick={() => setPage(p => p + 1)}
          >
            Вперёд
          </Button>
        </div>
      )}
    </div>
  );
}
