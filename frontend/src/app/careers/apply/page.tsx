import type { Metadata } from 'next';
import Link from 'next/link';
import { JobApplicationForm } from '@/components/features/careers/JobApplicationForm';
import { PageContainer } from '@/components/layout/PageContainer';

export const metadata: Metadata = {
  title: 'Анкета кандидата — Ringoo',
  description: 'Анкета кандидата на должность продавца-консультанта Ringoo',
  robots: { index: false, follow: false },
};

export default function CareerApplyPage() {
  return (
    <PageContainer className="py-8 sm:py-12">
      <div className="mx-auto max-w-3xl">
        <p className="text-sm text-foreground-muted">
          <Link href="/about" className="hover:underline">
            ← О нас
          </Link>
        </p>
        <h1 className="mt-3 text-3xl font-semibold tracking-tight text-foreground">
          Анкета кандидата
        </h1>
        <p className="mt-2 text-sm text-foreground-muted">
          Должность: продавец-консультант. Заполните все поля по возможности — обязательные отмечены
          звёздочкой.
        </p>
        <div className="mt-8 rounded-[28px] border border-border bg-white p-5 sm:p-8">
          <JobApplicationForm />
        </div>
      </div>
    </PageContainer>
  );
}
