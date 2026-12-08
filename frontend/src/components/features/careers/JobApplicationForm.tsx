'use client';

import { useRef, useState } from 'react';
import Link from 'next/link';
import { useMutation } from '@tanstack/react-query';
import { createJobApplication } from '@/lib/api/services/jobApplications.service';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { getFriendlyErrorMessage } from '@/lib/errors';

function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `job-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

type FormState = {
  full_name: string;
  birth_date: string;
  phone: string;
  email: string;
  address: string;
  education: string;
  last_job: string;
  sales_experience: string;
  pc_skills: string;
  desired_schedule: string;
  desired_salary: string;
  ready_shift_weekends: string;
  available_from: string;
  vacancy_source: string;
  accuracy_confirmed: boolean;
  consent_personal_data: boolean;
};

const initial: FormState = {
  full_name: '',
  birth_date: '',
  phone: '',
  email: '',
  address: '',
  education: '',
  last_job: '',
  sales_experience: '',
  pc_skills: '',
  desired_schedule: '',
  desired_salary: '',
  ready_shift_weekends: '',
  available_from: '',
  vacancy_source: '',
  accuracy_confirmed: false,
  consent_personal_data: false,
};

function Field({
  label,
  required,
  children,
}: {
  label: string;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-medium text-foreground">
        {label}
        {required ? <span className="text-red-600"> *</span> : null}
      </span>
      {children}
    </label>
  );
}

export function JobApplicationForm() {
  const [form, setForm] = useState<FormState>(initial);
  const [submittedNumber, setSubmittedNumber] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Один ключ на попытку отправки текущей формы; после успеха — новый для новой анкеты.
  const idempotencyKeyRef = useRef<string>(newIdempotencyKey());

  const mutation = useMutation({
    mutationFn: () =>
      createJobApplication(
        {
          ...form,
          birth_date: form.birth_date || null,
          accuracy_confirmed: form.accuracy_confirmed,
          consent_personal_data: form.consent_personal_data,
        },
        idempotencyKeyRef.current
      ),
    onSuccess: data => {
      setSubmittedNumber(data.application_number);
      setError(null);
      setForm(initial);
      idempotencyKeyRef.current = newIdempotencyKey();
    },
    onError: err => {
      setError(getFriendlyErrorMessage(err));
    },
  });

  if (submittedNumber) {
    return (
      <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-6 text-emerald-900">
        <h2 className="text-lg font-semibold">Анкета отправлена</h2>
        <p className="mt-2 text-sm">
          Номер заявки: <strong>{submittedNumber}</strong>. Мы свяжемся с вами, если появится
          подходящая позиция.
        </p>
      </div>
    );
  }

  return (
    <form
      className="space-y-5"
      onSubmit={e => {
        e.preventDefault();
        if (mutation.isPending) return;
        setError(null);
        mutation.mutate();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="ФИО полностью" required>
          <Input
            value={form.full_name}
            onChange={e => setForm(f => ({ ...f, full_name: e.target.value }))}
            required
          />
        </Field>
        <Field label="Дата рождения">
          <Input
            type="date"
            value={form.birth_date}
            onChange={e => setForm(f => ({ ...f, birth_date: e.target.value }))}
          />
        </Field>
        <Field label="Телефон" required>
          <Input
            value={form.phone}
            onChange={e => setForm(f => ({ ...f, phone: e.target.value }))}
            placeholder="+7…"
            required
          />
        </Field>
        <Field label="E-mail">
          <Input
            type="email"
            value={form.email}
            onChange={e => setForm(f => ({ ...f, email: e.target.value }))}
          />
        </Field>
      </div>

      <Field label="Адрес проживания">
        <Input
          value={form.address}
          onChange={e => setForm(f => ({ ...f, address: e.target.value }))}
        />
      </Field>

      <Field label="Образование (учебное заведение, год окончания)">
        <textarea
          className="min-h-[80px] w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
          value={form.education}
          onChange={e => setForm(f => ({ ...f, education: e.target.value }))}
        />
      </Field>

      <Field label="Последнее место работы (организация, должность, период)">
        <textarea
          className="min-h-[80px] w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
          value={form.last_job}
          onChange={e => setForm(f => ({ ...f, last_job: e.target.value }))}
        />
      </Field>

      <Field label="Опыт в продажах / сотовой связи">
        <textarea
          className="min-h-[80px] w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
          value={form.sales_experience}
          onChange={e => setForm(f => ({ ...f, sales_experience: e.target.value }))}
        />
      </Field>

      <Field label="Владение ПК, кассовыми программами, CRM">
        <textarea
          className="min-h-[80px] w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
          value={form.pc_skills}
          onChange={e => setForm(f => ({ ...f, pc_skills: e.target.value }))}
        />
      </Field>

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Желаемый график работы">
          <Input
            value={form.desired_schedule}
            onChange={e => setForm(f => ({ ...f, desired_schedule: e.target.value }))}
          />
        </Field>
        <Field label="Желаемый уровень дохода">
          <Input
            value={form.desired_salary}
            onChange={e => setForm(f => ({ ...f, desired_salary: e.target.value }))}
          />
        </Field>
        <Field label="Готовность к сменному графику и работе в выходные">
          <Input
            value={form.ready_shift_weekends}
            onChange={e => setForm(f => ({ ...f, ready_shift_weekends: e.target.value }))}
            placeholder="Да / Нет / комментарий"
          />
        </Field>
        <Field label="Возможная дата выхода на работу">
          <Input
            value={form.available_from}
            onChange={e => setForm(f => ({ ...f, available_from: e.target.value }))}
          />
        </Field>
      </div>

      <Field label="Откуда узнали о вакансии">
        <Input
          value={form.vacancy_source}
          onChange={e => setForm(f => ({ ...f, vacancy_source: e.target.value }))}
        />
      </Field>

      <label className="flex items-start gap-2 text-sm text-foreground">
        <input
          type="checkbox"
          className="mt-1"
          checked={form.accuracy_confirmed}
          onChange={e => setForm(f => ({ ...f, accuracy_confirmed: e.target.checked }))}
          required
        />
        <span>
          Достоверность указанных сведений подтверждаю
          <span className="text-red-600"> *</span>
        </span>
      </label>

      <label className="flex items-start gap-2 text-sm text-foreground">
        <input
          type="checkbox"
          className="mt-1"
          checked={form.consent_personal_data}
          onChange={e => setForm(f => ({ ...f, consent_personal_data: e.target.checked }))}
          required
        />
        <span>
          Согласен(на) на обработку персональных данных в соответствии с{' '}
          <Link href="/docs/privacy" className="underline" target="_blank">
            Политикой конфиденциальности
          </Link>
          <span className="text-red-600"> *</span>
        </span>
      </label>

      {error ? <p className="text-sm text-red-600">{error}</p> : null}

      <Button type="submit" disabled={mutation.isPending} className="w-full sm:w-auto">
        {mutation.isPending ? 'Отправка…' : 'Отправить анкету'}
      </Button>
    </form>
  );
}
