'use client';

import { useMemo, useRef, useState } from 'react';
import Image from 'next/image';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, RefreshCw, Trash2 } from 'lucide-react';
import {
  buildManagerFormData,
  createAdminManager,
  deleteAdminManager,
  getAdminManagers,
  updateAdminManager,
  type AdminManagerForm,
  type AdminManagerListItem,
} from '@/lib/api/services/adminManagers.service';
import { getAdminStores } from '@/lib/api/services/adminStores.service';
import { resolvePublicMediaSrc, shouldUnoptimizeImage } from '@/lib/image-url';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { Loading } from '@/components/ui/Loading';
import { getFriendlyErrorMessage } from '@/lib/errors';

const emptyForm: AdminManagerForm = {
  name: '',
  slug: '',
  job_title: 'Консультант',
  bio: '',
  store: '',
  is_active: true,
  photo_alt: '',
  photo_2_alt: '',
};

const MAX_MANAGER_PHOTOS = 2;

export default function AdminManagersPage() {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<AdminManagerForm>(emptyForm);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingPhotos, setEditingPhotos] = useState<{
    photo: string | null;
    photo_2: string | null;
  }>({ photo: null, photo_2: null });
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [photo2File, setPhoto2File] = useState<File | null>(null);
  const [clearPhoto, setClearPhoto] = useState(false);
  const [clearPhoto2, setClearPhoto2] = useState(false);
  const [search, setSearch] = useState('');
  const [statusMessage, setStatusMessage] = useState<{ type: 'ok' | 'err'; text: string } | null>(
    null
  );
  const photoInputRef = useRef<HTMLInputElement>(null);

  const invalidatePublicManagers = () => {
    void queryClient.invalidateQueries({ queryKey: ['managers'] });
    void queryClient.invalidateQueries({ queryKey: ['manager'] });
    void queryClient.invalidateQueries({ queryKey: ['stores'] });
    void queryClient.invalidateQueries({ queryKey: ['store'] });
  };

  const applyManagerToForm = (m: AdminManagerListItem) => {
    setEditingId(m.id);
    setForm({
      name: m.name,
      slug: m.slug,
      job_title: m.job_title || '',
      bio: m.bio || '',
      store: m.store,
      is_active: m.is_active,
      photo_alt: m.photo_alt || '',
      photo_2_alt: m.photo_2_alt || '',
    });
    setEditingPhotos({ photo: m.photo, photo_2: m.photo_2 });
    setPhotoFile(null);
    setPhoto2File(null);
    setClearPhoto(false);
    setClearPhoto2(false);
  };

  const occupiedSlots = useMemo(() => {
    const slot1 =
      Boolean(photoFile) || (Boolean(editingPhotos.photo) && !clearPhoto);
    const slot2 =
      Boolean(photo2File) || (Boolean(editingPhotos.photo_2) && !clearPhoto2);
    return (slot1 ? 1 : 0) + (slot2 ? 1 : 0);
  }, [photoFile, photo2File, editingPhotos, clearPhoto, clearPhoto2]);

  const canAddMorePhotos = occupiedSlots < MAX_MANAGER_PHOTOS;

  const assignSelectedFiles = (files: FileList | null) => {
    if (!files?.length) return;
    const images = Array.from(files).filter(f => f.type.startsWith('image/'));
    if (!images.length) {
      setStatusMessage({ type: 'err', text: 'Выберите файлы изображений.' });
      return;
    }
    const nextPhoto = photoFile;
    const nextPhoto2 = photo2File;
    const has1 = Boolean(nextPhoto) || (Boolean(editingPhotos.photo) && !clearPhoto);
    const has2 = Boolean(nextPhoto2) || (Boolean(editingPhotos.photo_2) && !clearPhoto2);
    let i = 0;
    if (!has1 && images[i]) {
      setPhotoFile(images[i]!);
      setClearPhoto(false);
      i += 1;
    }
    if (!has2 && images[i]) {
      setPhoto2File(images[i]!);
      setClearPhoto2(false);
      i += 1;
    }
    if (i < images.length) {
      setStatusMessage({
        type: 'err',
        text: 'Можно загрузить не больше двух фотографий.',
      });
    }
    if (photoInputRef.current) photoInputRef.current.value = '';
  };

  const { data: storesData } = useQuery({
    queryKey: ['admin', 'stores', 'list'],
    queryFn: () => getAdminStores(),
  });
  const stores = storesData?.results ?? [];

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['admin', 'managers', search],
    queryFn: () => getAdminManagers({ search: search || undefined }),
  });

  const managers: AdminManagerListItem[] = data?.results ?? [];

  const resetForm = () => {
    setForm(emptyForm);
    setEditingId(null);
    setEditingPhotos({ photo: null, photo_2: null });
    setPhotoFile(null);
    setPhoto2File(null);
    setClearPhoto(false);
    setClearPhoto2(false);
  };

  const createMutation = useMutation({
    mutationFn: () =>
      createAdminManager(
        buildManagerFormData(form, {
          photo: photoFile,
          photo_2: photo2File,
          clear_photo: clearPhoto,
          clear_photo_2: clearPhoto2,
        })
      ),
    onSuccess: saved => {
      void refetch();
      invalidatePublicManagers();
      applyManagerToForm(saved);
      setStatusMessage({ type: 'ok', text: 'Менеджер создан. Данные сохранены.' });
    },
    onError: (error) => {
      setStatusMessage({
        type: 'err',
        text: `Не удалось сохранить. ${getFriendlyErrorMessage(error)}`,
      });
    },
  });

  const updateMutation = useMutation({
    mutationFn: (id: string) =>
      updateAdminManager(
        id,
        buildManagerFormData(form, {
          photo: photoFile,
          photo_2: photo2File,
          clear_photo: clearPhoto,
          clear_photo_2: clearPhoto2,
        })
      ),
    onSuccess: saved => {
      void refetch();
      invalidatePublicManagers();
      applyManagerToForm(saved);
      setStatusMessage({ type: 'ok', text: 'Изменения сохранены. ФИО и данные обновлены.' });
    },
    onError: (error) => {
      const raw = getFriendlyErrorMessage(error);
      const isTimeout =
        (error as { code?: string })?.code === 'ECONNABORTED' || /timeout/i.test(raw);
      setStatusMessage({
        type: 'err',
        text: isTimeout
          ? 'Не удалось сохранить: истекло время ожидания при загрузке фото. Проверьте сеть и повторите (лимит увеличен до 2 мин).'
          : `Не удалось сохранить изменения. ${raw}`,
      });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminManager(id),
    onSuccess: () => {
      void refetch();
      invalidatePublicManagers();
      resetForm();
      setStatusMessage({ type: 'ok', text: 'Менеджер удалён.' });
    },
    onError: () => {
      setStatusMessage({ type: 'err', text: 'Не удалось удалить менеджера.' });
    },
  });

  const startEdit = (m: AdminManagerListItem) => {
    setStatusMessage(null);
    applyManagerToForm(m);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.name.trim() || !form.store) return;
    if (editingId) {
      updateMutation.mutate(editingId);
    } else {
      createMutation.mutate();
    }
  };

  const isSaving = createMutation.isPending || updateMutation.isPending;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="text-2xl font-semibold text-zinc-900">Менеджеры</h1>
        <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
          <RefreshCw className={`mr-2 h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} />
          Обновить
        </Button>
      </div>

      <Card className="p-6">
        <h2 className="mb-4 text-lg font-semibold text-zinc-900">
          {editingId ? 'Редактировать менеджера' : 'Добавить менеджера'}
        </h2>
        {statusMessage && (
          <p
            className={`mb-4 text-sm ${
              statusMessage.type === 'ok' ? 'text-emerald-700' : 'text-red-600'
            }`}
            role="status"
          >
            {statusMessage.text}
          </p>
        )}
        <form onSubmit={handleSubmit} className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-sm text-zinc-600">ФИО *</label>
            <Input
              value={form.name}
              onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-sm text-zinc-600">Slug (пусто — автогенерация)</label>
            <Input
              value={form.slug ?? ''}
              onChange={e => setForm(f => ({ ...f, slug: e.target.value }))}
            />
          </div>
          <div>
            <label className="mb-1 block text-sm text-zinc-600">Должность</label>
            <Input
              value={form.job_title ?? ''}
              onChange={e => setForm(f => ({ ...f, job_title: e.target.value }))}
            />
          </div>
          <div>
            <label className="mb-1 block text-sm text-zinc-600">Магазин *</label>
            <select
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
              value={form.store}
              onChange={e => setForm(f => ({ ...f, store: e.target.value }))}
              required
            >
              <option value="">Выберите магазин</option>
              {stores.map(s => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.city})
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2 sm:col-span-2">
            <input
              id="manager-active"
              type="checkbox"
              checked={form.is_active ?? true}
              onChange={e => setForm(f => ({ ...f, is_active: e.target.checked }))}
            />
            <label htmlFor="manager-active" className="text-sm text-zinc-700">
              Активен (показывать на сайте)
            </label>
          </div>
          <div className="sm:col-span-2">
            <label className="mb-1 block text-sm text-zinc-600">О себе</label>
            <textarea
              className="min-h-[80px] w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
              value={form.bio ?? ''}
              onChange={e => setForm(f => ({ ...f, bio: e.target.value }))}
            />
          </div>
          <div className="sm:col-span-2">
            <label className="mb-2 block text-sm font-medium text-zinc-700">Фотографии</label>
            <p className="mb-3 text-xs text-zinc-500">
              До двух фотографий на менеджера. Можно выбрать один или сразу два файла.
            </p>
            <div className="mb-3 flex flex-wrap gap-3">
              {[
                {
                  key: '1' as const,
                  file: photoFile,
                  existing: clearPhoto ? null : editingPhotos.photo,
                  onClear: () => {
                    setPhotoFile(null);
                    if (editingPhotos.photo) setClearPhoto(true);
                  },
                },
                {
                  key: '2' as const,
                  file: photo2File,
                  existing: clearPhoto2 ? null : editingPhotos.photo_2,
                  onClear: () => {
                    setPhoto2File(null);
                    if (editingPhotos.photo_2) setClearPhoto2(true);
                  },
                },
              ].map(slot => {
                const preview = slot.file
                  ? URL.createObjectURL(slot.file)
                  : slot.existing
                    ? resolvePublicMediaSrc(slot.existing)
                    : null;
                if (!preview) return null;
                return (
                  <div
                    key={slot.key}
                    className="relative size-24 overflow-hidden rounded-xl border border-zinc-200 bg-zinc-50"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={preview} alt="" className="size-full object-cover" />
                    <button
                      type="button"
                      className="absolute right-1 top-1 rounded-full bg-white/90 p-1 text-red-600 shadow"
                      onClick={slot.onClear}
                      aria-label={`Удалить фото ${slot.key}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
            <input
              ref={photoInputRef}
              type="file"
              accept="image/*"
              multiple
              className="hidden"
              onChange={e => assignSelectedFiles(e.target.files)}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!canAddMorePhotos}
              onClick={() => photoInputRef.current?.click()}
            >
              <Plus className="mr-2 h-4 w-4" />
              Добавить фото
            </Button>
            {!canAddMorePhotos && (
              <p className="mt-2 text-xs text-zinc-500">Загружены обе фотографии.</p>
            )}
          </div>
          <div className="flex flex-wrap gap-2 sm:col-span-2">
            <Button type="submit" disabled={isSaving}>
              {editingId ? 'Сохранить' : 'Создать'}
            </Button>
            {editingId && (
              <Button type="button" variant="outline" onClick={resetForm}>
                Отмена
              </Button>
            )}
          </div>
        </form>
      </Card>

      <Card className="p-6">
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-lg font-semibold text-zinc-900">Список</h2>
          <Input
            placeholder="Поиск по имени"
            value={search}
            onChange={e => setSearch(e.target.value)}
            className="max-w-xs"
          />
        </div>
        {isLoading ? (
          <Loading />
        ) : isError ? (
          <p className="text-sm text-red-600">Не удалось загрузить менеджеров.</p>
        ) : managers.length === 0 ? (
          <p className="text-sm text-zinc-500">Менеджеров пока нет.</p>
        ) : (
          <ul className="divide-y divide-zinc-100">
            {managers.map(m => {
              const photoUrl = m.photo ? resolvePublicMediaSrc(m.photo) : null;
              return (
                <li key={m.id} className="flex flex-wrap items-center gap-4 py-4">
                  <div className="relative size-12 overflow-hidden rounded-full bg-zinc-100">
                    {photoUrl ? (
                      <Image
                        src={photoUrl}
                        alt=""
                        fill
                        className="object-cover"
                        sizes="48px"
                        unoptimized={shouldUnoptimizeImage(photoUrl)}
                      />
                    ) : (
                      <span className="flex size-full items-center justify-center text-sm font-semibold">
                        {m.name.slice(0, 1)}
                      </span>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="font-medium text-zinc-900">{m.name}</p>
                    <p className="text-sm text-zinc-500">
                      {m.store_name} · /staff/{m.slug}
                      {!m.is_active && ' · скрыт'}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => startEdit(m)}>
                      Изменить
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="text-red-600"
                      onClick={() => {
                        if (window.confirm(`Удалить ${m.name}?`)) deleteMutation.mutate(m.id);
                      }}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
