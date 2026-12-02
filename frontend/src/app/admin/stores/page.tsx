'use client';

import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Image from 'next/image';
import { RefreshCw } from 'lucide-react';
import {
  getAdminStores,
  createAdminStore,
  updateAdminStore,
  deleteAdminStore,
  getAdminStoreImages,
  uploadAdminStoreImage,
  deleteAdminStoreImage,
  type AdminStoreListItem,
  type AdminStorePayload,
} from '@/lib/api/services/adminStores.service';
import { getMediaUrl } from '@/lib/image-url';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Loading } from '@/components/ui/Loading';
import {
  WEEKDAY_KEYS,
  buildDailyWorkingHours,
  isDailySchedule,
  parseOpenClose,
  type WeekdayKey,
} from '@/lib/stores/workingHours';

const DAY_RU: Record<WeekdayKey, string> = {
  monday: 'Пн',
  tuesday: 'Вт',
  wednesday: 'Ср',
  thursday: 'Чт',
  friday: 'Пт',
  saturday: 'Сб',
  sunday: 'Вс',
};

type DayScheduleState = Record<WeekdayKey, { enabled: boolean; open: string; close: string }>;

function emptyDaySchedule(open = '10:00', close = '20:00'): DayScheduleState {
  return Object.fromEntries(
    WEEKDAY_KEYS.map(k => [k, { enabled: true, open, close }])
  ) as DayScheduleState;
}

function hoursFromUi(
  daily: boolean,
  open: string,
  close: string,
  days: DayScheduleState
): Record<string, string> {
  if (daily) return buildDailyWorkingHours(open || '10:00', close || '20:00');
  const out: Record<string, string> = {};
  for (const key of WEEKDAY_KEYS) {
    const d = days[key];
    if (!d.enabled) continue;
    out[key] = `${d.open || open || '10:00'}-${d.close || close || '20:00'}`;
  }
  return Object.keys(out).length > 0 ? out : buildDailyWorkingHours('10:00', '20:00');
}

export default function AdminStoresPage() {
  const queryClient = useQueryClient();
  const formCardRef = useRef<HTMLDivElement | null>(null);
  const invalidatePublicStores = () => {
    void queryClient.invalidateQueries({ queryKey: ['stores'] });
    void queryClient.invalidateQueries({ queryKey: ['managers'] });
  };
  const emptyForm = (): AdminStorePayload => ({
    name: '',
    slug: '',
    address: '',
    city: '',
    phone: '',
    email: '',
    latitude: '',
    longitude: '',
    working_hours: buildDailyWorkingHours('10:00', '20:00'),
    is_active: true,
    onec_warehouse_id: '',
    onec_warehouse_name: '',
    is_warehouse: false,
  });
  const [form, setForm] = useState<AdminStorePayload>(emptyForm);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [scheduleDaily, setScheduleDaily] = useState(true);
  const [openTime, setOpenTime] = useState('10:00');
  const [closeTime, setCloseTime] = useState('20:00');
  const [daySchedule, setDaySchedule] = useState<DayScheduleState>(emptyDaySchedule());
  const [formError, setFormError] = useState('');
  const [slugTouched, setSlugTouched] = useState(false);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['admin', 'stores', 'list'],
    queryFn: () => getAdminStores(),
  });

  const createMutation = useMutation({
    mutationFn: (payload: AdminStorePayload) => createAdminStore(payload),
    onSuccess: () => {
      void refetch();
      invalidatePublicStores();
      setForm(emptyForm());
      setEditingId(null);
      setScheduleDaily(true);
      setOpenTime('10:00');
      setCloseTime('20:00');
      setDaySchedule(emptyDaySchedule());
      setSlugTouched(false);
      setFormError('');
    },
    onError: () => setFormError('Не удалось создать магазин. Проверьте поля и попробуйте снова.'),
  });

  const updateMutation = useMutation({
    mutationFn: (variables: { id: string; payload: Partial<AdminStorePayload> }) =>
      updateAdminStore(variables.id, variables.payload),
    onSuccess: () => {
      void refetch();
      invalidatePublicStores();
      setFormError('');
    },
    onError: () => setFormError('Не удалось сохранить изменения. Проверьте поля и попробуйте снова.'),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminStore(id),
    onSuccess: () => {
      void refetch();
      invalidatePublicStores();
      setEditingId(null);
      setForm(emptyForm());
    },
  });

  const { data: storeImages = [], refetch: refetchStoreImages } = useQuery({
    queryKey: ['admin', 'store-images', editingId],
    queryFn: () => getAdminStoreImages(editingId!),
    enabled: !!editingId,
  });

  const uploadImageMutation = useMutation({
    mutationFn: (file: File) => uploadAdminStoreImage(editingId!, file),
    onSuccess: () => void refetchStoreImages(),
  });

  const deleteImageMutation = useMutation({
    mutationFn: (id: string) => deleteAdminStoreImage(editingId!, id),
    onSuccess: () => void refetchStoreImages(),
  });

  const stores: AdminStoreListItem[] = data?.results ?? [];

  useEffect(() => {
    if (!editingId) return;
    formCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [editingId]);

  const applyWorkingHoursToUi = (wh: Record<string, string> | null | undefined) => {
    const hours = wh && Object.keys(wh).length > 0 ? wh : buildDailyWorkingHours('10:00', '20:00');
    const daily = isDailySchedule(hours);
    const { open, close } = parseOpenClose(hours);
    setScheduleDaily(daily);
    setOpenTime(open);
    setCloseTime(close);
    const next = emptyDaySchedule(open, close);
    for (const key of WEEKDAY_KEYS) {
      const raw = (hours[key] || '').trim();
      if (!raw) {
        next[key] = { enabled: false, open, close };
        continue;
      }
      const parsed = parseOpenClose({ [key]: raw });
      next[key] = { enabled: true, open: parsed.open, close: parsed.close };
    }
    setDaySchedule(next);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError('');
    if (!form.name.trim() || !form.address.trim() || !form.city.trim()) {
      setFormError('Заполните название, город и адрес.');
      return;
    }
    const working_hours = hoursFromUi(scheduleDaily, openTime, closeTime, daySchedule);
    const payload: AdminStorePayload = {
      ...form,
      // При создании пустой slug — backend сформирует из названия.
      slug: editingId ? form.slug : form.slug.trim() || '',
      phone: form.phone || null,
      email: form.email || null,
      latitude: form.latitude || null,
      longitude: form.longitude || null,
      working_hours,
      is_active: form.is_active ?? true,
      onec_warehouse_id: form.onec_warehouse_id?.trim() ? form.onec_warehouse_id.trim() : null,
      onec_warehouse_name: form.onec_warehouse_name?.trim()
        ? form.onec_warehouse_name.trim()
        : null,
      is_warehouse: form.is_warehouse ?? false,
    };
    if (editingId) {
      updateMutation.mutate({ id: editingId, payload });
    } else {
      createMutation.mutate(payload);
    }
  };

  const handleEdit = (store: AdminStoreListItem) => {
    setEditingId(store.id);
    setSlugTouched(true);
    setFormError('');
    setForm({
      name: store.name,
      slug: store.slug,
      address: store.address,
      city: store.city,
      phone: store.phone ?? '',
      email: store.email ?? '',
      latitude: store.latitude ?? '',
      longitude: store.longitude ?? '',
      working_hours: store.working_hours ?? {},
      is_active: store.is_active,
      onec_warehouse_id: store.onec_warehouse_id ?? '',
      onec_warehouse_name: store.onec_warehouse_name ?? '',
      is_warehouse: store.is_warehouse ?? false,
    });
    applyWorkingHoursToUi(store.working_hours);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="text-2xl font-semibold text-zinc-900">Магазины</h1>
        <div className="flex gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setEditingId(null);
              setForm(emptyForm());
              setScheduleDaily(true);
              setOpenTime('10:00');
              setCloseTime('20:00');
              setDaySchedule(emptyDaySchedule());
              setSlugTouched(false);
              setFormError('');
              formCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }}
          >
            Новый магазин
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Обновить
          </Button>
        </div>
      </div>

      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex min-h-[200px] items-center justify-center">
            <Loading />
          </div>
        ) : isError ? (
          <div className="p-4 text-sm text-red-600">Не удалось загрузить магазины.</div>
        ) : stores.length === 0 ? (
          <div className="p-4 text-sm text-zinc-500">Магазины ещё не созданы.</div>
        ) : (
          <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
            <table className="w-full min-w-[800px] text-sm">
              <thead>
                <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                  <th className="px-3 py-2 text-left">Название</th>
                  <th className="px-3 py-2 text-left">Город</th>
                  <th className="px-3 py-2 text-left">Адрес</th>
                  <th className="px-3 py-2 text-left">Телефон</th>
                  <th className="px-3 py-2 text-left">Активен</th>
                  <th className="px-3 py-2 text-left">1С склад</th>
                  <th className="px-3 py-2 text-left">Тип</th>
                  <th className="px-3 py-2 text-right">Действия</th>
                </tr>
              </thead>
              <tbody>
                {stores.map(store => (
                  <tr
                    key={store.id}
                    className="border-b border-zinc-100 last:border-0 hover:bg-zinc-50"
                  >
                    <td className="px-3 py-2 text-sm text-zinc-900">{store.name}</td>
                    <td className="px-3 py-2 text-xs text-zinc-600">{store.city}</td>
                    <td className="px-3 py-2 text-xs text-zinc-600">{store.address}</td>
                    <td className="px-3 py-2 text-xs text-zinc-600">{store.phone || '—'}</td>
                    <td className="px-3 py-2 text-xs">
                      {store.is_active ? (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                          Активен
                        </span>
                      ) : (
                        <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                          Выключен
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-zinc-600">
                      {store.onec_warehouse_id || '—'}
                    </td>
                    <td className="px-3 py-2 text-xs">
                      {store.is_warehouse ? (
                        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-800">
                          Склад
                        </span>
                      ) : (
                        <span className="text-zinc-500">Магазин</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right text-xs">
                      <button
                        type="button"
                        className="mr-2 text-[var(--color-brand)] hover:underline"
                        onClick={() => handleEdit(store)}
                      >
                        Редактировать
                      </button>
                      <button
                        type="button"
                        className="text-red-600 hover:underline"
                        onClick={() => {
                          if (
                            window.confirm(
                              'Удалить этот магазин? Убедитесь, что он не используется в активных заказах.'
                            )
                          ) {
                            deleteMutation.mutate(store.id);
                          }
                        }}
                        disabled={deleteMutation.isPending}
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div ref={formCardRef}>
      <Card className="space-y-3 p-4">
        <h2 className="text-sm font-semibold text-zinc-900">
          {editingId ? 'Карточка магазина' : 'Новый магазин'}
        </h2>
        {formError ? <p className="text-sm text-red-600">{formError}</p> : null}
        <form className="space-y-3" onSubmit={handleSubmit}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Название</label>
              <input
                type="text"
                value={form.name}
                onChange={e => {
                  const name = e.target.value;
                  setForm(prev => ({
                    ...prev,
                    name,
                    // Slug авто только при создании и если пользователь его не трогал.
                    slug: !editingId && !slugTouched ? '' : prev.slug,
                  }));
                }}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">
                Slug {editingId ? '(не меняйте без необходимости)' : '(пусто = из названия)'}
              </label>
              <input
                type="text"
                value={form.slug}
                onChange={e => {
                  setSlugTouched(true);
                  setForm({ ...form, slug: e.target.value });
                }}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                placeholder={editingId ? undefined : 'сформируется автоматически'}
                required={Boolean(editingId)}
                readOnly={Boolean(editingId)}
              />
            </div>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Город</label>
              <input
                type="text"
                value={form.city}
                onChange={e => setForm({ ...form, city: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Адрес</label>
              <input
                type="text"
                value={form.address}
                onChange={e => setForm({ ...form, address: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Телефон</label>
              <input
                type="text"
                value={form.phone ?? ''}
                onChange={e => setForm({ ...form, phone: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Email</label>
              <input
                type="email"
                value={form.email ?? ''}
                onChange={e => setForm({ ...form, email: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Широта</label>
              <input
                type="text"
                value={form.latitude ?? ''}
                onChange={e => setForm({ ...form, latitude: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Долгота</label>
              <input
                type="text"
                value={form.longitude ?? ''}
                onChange={e => setForm({ ...form, longitude: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
          </div>

          <div className="space-y-3 rounded-lg border border-zinc-200 p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
              График работы
            </p>
            <label className="inline-flex items-center gap-2 text-sm text-zinc-700">
              <input
                type="checkbox"
                checked={scheduleDaily}
                onChange={e => setScheduleDaily(e.target.checked)}
              />
              Ежедневно
            </label>
            {scheduleDaily ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-zinc-500">Время открытия</label>
                  <input
                    type="time"
                    value={openTime}
                    onChange={e => setOpenTime(e.target.value)}
                    className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                    required
                  />
                </div>
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-zinc-500">Время закрытия</label>
                  <input
                    type="time"
                    value={closeTime}
                    onChange={e => setCloseTime(e.target.value)}
                    className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                    required
                  />
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                {WEEKDAY_KEYS.map(day => (
                  <div
                    key={day}
                    className="grid grid-cols-[72px_1fr_1fr] items-center gap-2 sm:grid-cols-[80px_auto_1fr_1fr]"
                  >
                    <label className="inline-flex items-center gap-2 text-xs text-zinc-700">
                      <input
                        type="checkbox"
                        checked={daySchedule[day].enabled}
                        onChange={e =>
                          setDaySchedule(prev => ({
                            ...prev,
                            [day]: { ...prev[day], enabled: e.target.checked },
                          }))
                        }
                      />
                      {DAY_RU[day]}
                    </label>
                    <span className="hidden text-xs text-zinc-400 sm:inline">работает</span>
                    <input
                      type="time"
                      value={daySchedule[day].open}
                      disabled={!daySchedule[day].enabled}
                      onChange={e =>
                        setDaySchedule(prev => ({
                          ...prev,
                          [day]: { ...prev[day], open: e.target.value },
                        }))
                      }
                      className="rounded-lg border border-zinc-200 px-2 py-1.5 text-sm disabled:bg-zinc-50"
                    />
                    <input
                      type="time"
                      value={daySchedule[day].close}
                      disabled={!daySchedule[day].enabled}
                      onChange={e =>
                        setDaySchedule(prev => ({
                          ...prev,
                          [day]: { ...prev[day], close: e.target.value },
                        }))
                      }
                      className="rounded-lg border border-zinc-200 px-2 py-1.5 text-sm disabled:bg-zinc-50"
                    />
                  </div>
                ))}
              </div>
            )}
          </div>

          {editingId ? (
            <div className="space-y-2 rounded-lg border border-dashed border-zinc-200 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="block text-xs font-medium text-zinc-500">Фотографии магазина</label>
                <label className="inline-flex cursor-pointer items-center rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50">
                  Добавить фото
                  <input
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={e => {
                      const file = e.target.files?.[0];
                      if (file) uploadImageMutation.mutate(file);
                      e.target.value = '';
                    }}
                  />
                </label>
              </div>
              {uploadImageMutation.isError ? (
                <p className="text-xs text-red-600">Не удалось загрузить фото.</p>
              ) : null}
              {storeImages.length > 0 ? (
                <ul className="flex flex-wrap gap-3">
                  {storeImages.map(img => {
                    const src = img.image_url ? getMediaUrl(img.image_url) : null;
                    return (
                      <li
                        key={img.id}
                        className="relative h-24 w-32 overflow-hidden rounded-lg border border-zinc-200"
                      >
                        {src ? (
                          <Image
                            src={src}
                            alt={img.alt_text ?? ''}
                            fill
                            className="object-cover"
                            sizes="128px"
                            unoptimized={src.startsWith('http')}
                          />
                        ) : null}
                        <button
                          type="button"
                          className="absolute right-1 top-1 rounded bg-white/90 px-1.5 text-xs text-red-600"
                          onClick={() => {
                            if (window.confirm('Удалить это фото у выбранного магазина?')) {
                              deleteImageMutation.mutate(img.id);
                            }
                          }}
                        >
                          Удалить
                        </button>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="text-xs text-zinc-400">Нет загруженных фото.</p>
              )}
            </div>
          ) : null}

          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">ID склада в 1С</label>
              <input
                type="text"
                value={form.onec_warehouse_id ?? ''}
                onChange={e => setForm({ ...form, onec_warehouse_id: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 font-mono text-sm"
                placeholder="Товар.skladID"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Название склада в 1С</label>
              <input
                type="text"
                value={form.onec_warehouse_name ?? ''}
                onChange={e => setForm({ ...form, onec_warehouse_name: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-4">
              <label className="inline-flex items-center gap-2 text-xs font-medium text-zinc-600">
                <input
                  type="checkbox"
                  checked={form.is_active ?? false}
                  onChange={e => setForm({ ...form, is_active: e.target.checked })}
                />
                Магазин активен
              </label>
              <label className="inline-flex items-center gap-2 text-xs font-medium text-zinc-600">
                <input
                  type="checkbox"
                  checked={form.is_warehouse ?? false}
                  onChange={e => setForm({ ...form, is_warehouse: e.target.checked })}
                />
                Склад (метка для клиентов)
              </label>
            </div>
            <div className="flex gap-2">
              {editingId && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setEditingId(null);
                    setForm(emptyForm());
                    setScheduleDaily(true);
                    setOpenTime('10:00');
                    setCloseTime('20:00');
                    setDaySchedule(emptyDaySchedule());
                    setSlugTouched(false);
                    setFormError('');
                  }}
                >
                  Отмена
                </Button>
              )}
              <Button
                type="submit"
                size="sm"
                disabled={createMutation.isPending || updateMutation.isPending}
              >
                {editingId ? 'Сохранить' : 'Создать магазин'}
              </Button>
            </div>
          </div>
        </form>
      </Card>
      </div>
    </div>
  );
}
