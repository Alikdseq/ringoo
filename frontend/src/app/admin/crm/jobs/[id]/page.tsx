'use client';

import { useParams } from 'next/navigation';
import Link from 'next/link';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Printer } from 'lucide-react';
import {
  downloadAdminJobApplicationPdf,
  getAdminJobApplication,
  updateAdminJobApplicationStatus,
} from '@/lib/api/services/adminJobApplications.service';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Loading } from '@/components/ui/Loading';
import { formatRuDateTime } from '@/lib/format-date';
import { getFriendlyErrorMessage } from '@/lib/errors';

const FIELDS: Array<{ label: string; key: string }> = [
  { label: 'Должность', key: 'position' },
  { label: 'ФИО полностью', key: 'full_name' },
  { label: 'Дата рождения', key: 'birth_date' },
  { label: 'Телефон', key: 'phone' },
  { label: 'E-mail', key: 'email' },
  { label: 'Адрес проживания', key: 'address' },
  { label: 'Образование', key: 'education' },
  { label: 'Последнее место работы', key: 'last_job' },
  { label: 'Опыт в продажах / сотовой связи', key: 'sales_experience' },
  { label: 'Владение ПК, кассовыми программами, CRM', key: 'pc_skills' },
  { label: 'Желаемый график работы', key: 'desired_schedule' },
  { label: 'Желаемый уровень дохода', key: 'desired_salary' },
  { label: 'Готовность к сменному графику и работе в выходные', key: 'ready_shift_weekends' },
  { label: 'Возможная дата выхода на работу', key: 'available_from' },
  { label: 'Откуда узнали о вакансии', key: 'vacancy_source' },
];

export default function AdminJobApplicationDetailPage() {
  const params = useParams();
  const id = String(params?.id ?? '');
  const queryClient = useQueryClient();

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['admin', 'crm', 'jobs', id],
    queryFn: () => getAdminJobApplication(id),
    enabled: Boolean(id),
  });

  const statusMutation = useMutation({
    mutationFn: (status: string) => updateAdminJobApplicationStatus(id, status),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['admin', 'crm', 'jobs', id] });
      void queryClient.invalidateQueries({ queryKey: ['admin', 'crm', 'jobs'] });
    },
  });

  const downloadMutation = useMutation({
    mutationFn: async () => {
      const blob = await downloadAdminJobApplicationPdf(id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `anketa-${data?.application_number ?? id}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    },
  });

  if (isLoading) {
    return (
      <div className="flex min-h-[40vh] items-center justify-center">
        <Loading />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="space-y-3">
        <Link href="/admin/crm/jobs" className="text-sm text-zinc-500 hover:underline">
          ← К списку
        </Link>
        <p className="text-sm text-red-600">{getFriendlyErrorMessage(error)}</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="print:hidden flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <Link href="/admin/crm/jobs" className="text-sm text-zinc-500 hover:underline">
            ← Заявки на работу
          </Link>
          <h1 className="mt-2 text-2xl font-semibold text-zinc-900">Анкета кандидата</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {data.application_number} · {formatRuDateTime(data.created_at)}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => downloadMutation.mutate()}
            disabled={downloadMutation.isPending}
          >
            <Download className="mr-2 h-4 w-4" />
            Скачать анкету
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => window.print()}>
            <Printer className="mr-2 h-4 w-4" />
            Распечатать
          </Button>
        </div>
      </div>

      <Card className="print:hidden space-y-2 p-4">
        <label className="text-xs font-medium text-zinc-500">Статус заявки</label>
        <select
          value={data.status}
          disabled={statusMutation.isPending}
          onChange={e => statusMutation.mutate(e.target.value)}
          className="w-full max-w-xs rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm"
        >
          <option value="new">Новая</option>
          <option value="in_review">На рассмотрении</option>
          <option value="hired">Принят</option>
          <option value="rejected">Отказ</option>
          <option value="closed">Закрыта</option>
        </select>
      </Card>

      <Card className="overflow-hidden p-0 print:border-0 print:shadow-none">
        <div className="hidden print:block p-4">
          <h1 className="text-xl font-semibold">Анкета кандидата</h1>
          <p className="text-sm">
            {data.application_number} · {formatRuDateTime(data.created_at)}
          </p>
        </div>
        <dl className="divide-y divide-zinc-100">
          {FIELDS.map(field => {
            const raw = data[field.key as keyof typeof data];
            const value = raw == null || raw === '' ? '—' : String(raw);
            return (
              <div key={field.key} className="grid gap-1 px-4 py-3 sm:grid-cols-[14rem_1fr]">
                <dt className="text-sm font-medium text-zinc-600">{field.label}</dt>
                <dd className="whitespace-pre-wrap text-sm text-zinc-900">{value}</dd>
              </div>
            );
          })}
          <div className="grid gap-1 px-4 py-3 sm:grid-cols-[14rem_1fr]">
            <dt className="text-sm font-medium text-zinc-600">
              Достоверность сведений подтверждена
            </dt>
            <dd className="text-sm text-zinc-900">{data.accuracy_confirmed ? 'Да' : 'Нет'}</dd>
          </div>
        </dl>
      </Card>
    </div>
  );
}
