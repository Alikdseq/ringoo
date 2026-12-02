'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/**
 * Блок 9.1: раздел «Цвета ↔ 1С» убран из админ-интерфейса.
 * Прямой URL закрываем редиректом; backend API / модель не удаляем (1С).
 */
export default function AdminColorMappingsRemovedPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace('/admin/products');
  }, [router]);

  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-6 text-sm text-zinc-600">
      Раздел «Цвета ↔ 1С» удалён из административной панели. Перенаправление в каталог…
    </div>
  );
}
