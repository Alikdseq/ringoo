'use client';

import { useState, type FormEvent } from 'react';
import Link from 'next/link';
import { useQuery, useMutation } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import {
  getAdminArticles,
  getAdminNews,
  getAdminReviews,
  updateAdminReviewApproval,
  deleteAdminReview,
  getAdminManagerRatings,
  deleteAdminManagerRating,
  getAdminVideoReviews,
  createAdminVideoReview,
  updateAdminVideoReview,
  deleteAdminVideoReview,
  importAdminLegacyVideoReviews,
  getVideoReviewUploadErrorMessage,
  createAdminArticle,
  updateAdminArticle,
  getAdminArticle,
  deleteAdminArticle,
  createAdminNews,
  updateAdminNews,
  getAdminNewsItem,
  deleteAdminNews,
  type AdminArticleListItem,
  type AdminNewsListItem,
  type AdminReviewListItem,
  type AdminManagerRatingListItem,
  type AdminVideoReviewListItem,
  type AdminArticlePayload,
  type AdminNewsPayload,
} from '@/lib/api/services/adminContent.service';
import { getMediaUrl } from '@/lib/image-url';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Loading } from '@/components/ui/Loading';
import { formatRuDateTime } from '@/lib/format-date';

import {
  createAdminPageGallery,
  deleteAdminPageGallery,
  getAdminPageGallery,
  importAdminStaticPageGallery,
  type PageGalleryPlacement,
} from '@/lib/api/services/pageGallery.service';

type TabKey = 'articles' | 'news' | 'reviews' | 'video-reviews' | 'gallery';

export default function AdminContentPage() {
  const [tab, setTab] = useState<TabKey>('articles');

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="text-2xl font-semibold text-zinc-900">Контент</h1>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-zinc-200">
        <TabButton active={tab === 'articles'} onClick={() => setTab('articles')} label="Статьи" />
        <TabButton active={tab === 'news'} onClick={() => setTab('news')} label="Новости" />
        <TabButton active={tab === 'reviews'} onClick={() => setTab('reviews')} label="Отзывы" />
        <TabButton
          active={tab === 'video-reviews'}
          onClick={() => setTab('video-reviews')}
          label="Видеоотзывы"
        />
        <TabButton
          active={tab === 'gallery'}
          onClick={() => setTab('gallery')}
          label="Галереи страниц"
        />
      </div>

      {tab === 'articles' && <ArticlesTab />}
      {tab === 'news' && <NewsTab />}
      {tab === 'reviews' && <ReviewsTab />}
      {tab === 'video-reviews' && <VideoReviewsTab />}
      {tab === 'gallery' && <GalleryTab />}
    </div>
  );
}

interface TabButtonProps {
  active: boolean;
  label: string;
  onClick: () => void;
}

function TabButton({ active, label, onClick }: TabButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`border-b-2 px-3 py-2 text-sm font-medium ${
        active
          ? 'border-[var(--color-brand)] text-zinc-900'
          : 'border-transparent text-zinc-500 hover:text-zinc-800'
      }`}
    >
      {label}
    </button>
  );
}

function ArticlesTab() {
  const [page, setPage] = useState(1);
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const emptyArticle = (): AdminArticlePayload => ({
    title: '',
    slug: '',
    content: '',
    excerpt: '',
    category: '',
    is_published: false,
    published_at: '',
    tags: [],
  });
  const [form, setForm] = useState<AdminArticlePayload>(emptyArticle);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['admin', 'content', 'articles', { page }],
    queryFn: () => getAdminArticles({ page }),
  });

  const createMutation = useMutation({
    mutationFn: (variables: { payload: AdminArticlePayload; image: File | null }) =>
      createAdminArticle(variables.payload, variables.image),
    onSuccess: () => {
      void refetch();
      setForm(emptyArticle());
      setImageFile(null);
      setEditingId(null);
    },
  });

  const updateMutation = useMutation({
    mutationFn: (variables: {
      id: string;
      payload: AdminArticlePayload;
      image: File | null;
    }) => updateAdminArticle(variables.id, variables.payload, variables.image),
    onSuccess: () => {
      void refetch();
      setForm(emptyArticle());
      setImageFile(null);
      setEditingId(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminArticle(id),
    onSuccess: () => {
      void refetch();
    },
  });

  const articles: AdminArticleListItem[] = data?.results ?? [];
  const total = data?.count ?? 0;
  const pageSize = articles.length > 0 ? articles.length : 20;
  const totalPages = pageSize > 0 ? Math.ceil(total / pageSize) : 1;

  const handleEdit = async (id: string) => {
    const detail = await getAdminArticle(id);
    setEditingId(id);
    setForm({
      title: detail.title,
      slug: detail.slug,
      content: detail.content,
      excerpt: detail.excerpt ?? '',
      category: detail.category ?? '',
      is_published: detail.is_published ?? false,
      published_at: detail.published_at ?? '',
      tags: detail.tags ?? [],
    });
    setImageFile(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.title.trim() || !form.slug.trim() || !form.content.trim()) return;
    if (editingId) {
      updateMutation.mutate({ id: editingId, payload: form, image: imageFile });
    } else {
      createMutation.mutate({ payload: form, image: imageFile });
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-zinc-900">Статьи</h2>
        <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
          <RefreshCw className="mr-2 h-4 w-4" />
          Обновить
        </Button>
      </div>

      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex min-h-[200px] items-center justify-center">
            <Loading />
          </div>
        ) : isError ? (
          <div className="p-4 text-sm text-red-600">Не удалось загрузить статьи.</div>
        ) : articles.length === 0 ? (
          <div className="p-4 text-sm text-zinc-500">Статьи ещё не созданы.</div>
        ) : (
          <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
            <table className="w-full min-w-[700px] text-sm">
              <thead>
                <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                  <th className="px-3 py-2 text-left">Заголовок</th>
                  <th className="px-3 py-2 text-left">Slug</th>
                  <th className="px-3 py-2 text-left">Категория</th>
                  <th className="px-3 py-2 text-left">Опубликована</th>
                  <th className="px-3 py-2 text-left">Дата публикации</th>
                  <th className="px-3 py-2 text-left">Создана</th>
                  <th className="px-3 py-2 text-right">Действия</th>
                </tr>
              </thead>
              <tbody>
                {articles.map(article => {
                  const publishedAt = article.published_at;
                  const createdAt = article.created_at;
                  return (
                    <tr key={article.id} className="border-b border-zinc-100 last:border-0">
                      <td className="px-3 py-2 text-sm text-zinc-900">{article.title}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{article.slug}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{article.category || '—'}</td>
                      <td className="px-3 py-2 text-xs">
                        {article.is_published ? (
                          <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                            Да
                          </span>
                        ) : (
                          <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                            Нет
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(publishedAt)}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(createdAt)}
                      </td>
                      <td className="px-3 py-2 text-right text-xs">
                        <button
                          type="button"
                          className="mr-2 text-[var(--color-brand)] hover:underline"
                          onClick={() => void handleEdit(article.id)}
                        >
                          Редактировать
                        </button>
                        <button
                          type="button"
                          className="text-red-600 hover:underline"
                          onClick={() => deleteMutation.mutate(article.id)}
                          disabled={deleteMutation.isPending}
                        >
                          Удалить
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-sm text-zinc-600">
          <div>
            Страница {page} из {totalPages}
          </div>
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page <= 1}
              onClick={() => setPage(p => Math.max(1, p - 1))}
            >
              Назад
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page >= totalPages}
              onClick={() => setPage(p => Math.min(totalPages, p + 1))}
            >
              Вперёд
            </Button>
          </div>
        </div>
      )}

      <Card className="space-y-3 p-4">
        <h3 className="text-sm font-semibold text-zinc-900">
          {editingId ? 'Редактирование статьи' : 'Новая статья'}
        </h3>
        <form className="space-y-3" onSubmit={handleSubmit}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Заголовок</label>
              <input
                type="text"
                value={form.title}
                onChange={e => setForm({ ...form, title: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Slug</label>
              <input
                type="text"
                value={form.slug}
                onChange={e => setForm({ ...form, slug: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Краткое описание</label>
            <textarea
              value={form.excerpt ?? ''}
              onChange={e => setForm({ ...form, excerpt: e.target.value })}
              className="min-h-[60px] w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
            />
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Контент (HTML/текст)</label>
            <textarea
              value={form.content}
              onChange={e => setForm({ ...form, content: e.target.value })}
              className="min-h-[120px] w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              required
            />
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Категория</label>
              <input
                type="text"
                value={form.category ?? ''}
                onChange={e => setForm({ ...form, category: e.target.value || '' })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                placeholder="news, guide, review..."
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Дата публикации</label>
              <input
                type="datetime-local"
                value={form.published_at ?? ''}
                onChange={e => setForm({ ...form, published_at: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex items-end gap-4">
              <label className="inline-flex items-center gap-2 text-xs font-medium text-zinc-600">
                <input
                  type="checkbox"
                  checked={form.is_published ?? false}
                  onChange={e => setForm({ ...form, is_published: e.target.checked })}
                />
                Опубликована
              </label>
            </div>
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Изображение</label>
            <input
              type="file"
              accept="image/*"
              onChange={e => {
                const file = e.target.files?.[0] ?? null;
                setImageFile(file);
              }}
              className="block text-sm"
            />
          </div>
          <div className="flex justify-end gap-2">
            {editingId ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  setEditingId(null);
                  setForm(emptyArticle());
                  setImageFile(null);
                }}
              >
                Отмена
              </Button>
            ) : null}
            <Button
              type="submit"
              size="sm"
              disabled={createMutation.isPending || updateMutation.isPending}
            >
              {editingId ? 'Сохранить' : 'Создать статью'}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}

function NewsTab() {
  const [page, setPage] = useState(1);
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const emptyNews = (): AdminNewsPayload => ({
    title: '',
    slug: '',
    content: '',
    excerpt: '',
    category: '',
    is_published: false,
    is_featured: false,
    published_at: '',
    tags: [],
  });
  const [form, setForm] = useState<AdminNewsPayload>(emptyNews);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['admin', 'content', 'news', { page }],
    queryFn: () => getAdminNews({ page }),
  });

  const createMutation = useMutation({
    mutationFn: (variables: { payload: AdminNewsPayload; image: File | null }) =>
      createAdminNews(variables.payload, variables.image),
    onSuccess: () => {
      void refetch();
      setForm(emptyNews());
      setImageFile(null);
      setEditingId(null);
    },
  });

  const updateMutation = useMutation({
    mutationFn: (variables: {
      id: string;
      payload: AdminNewsPayload;
      image: File | null;
    }) => updateAdminNews(variables.id, variables.payload, variables.image),
    onSuccess: () => {
      void refetch();
      setForm(emptyNews());
      setImageFile(null);
      setEditingId(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminNews(id),
    onSuccess: () => {
      void refetch();
    },
  });

  const items: AdminNewsListItem[] = data?.results ?? [];
  const total = data?.count ?? 0;
  const pageSize = items.length > 0 ? items.length : 20;
  const totalPages = pageSize > 0 ? Math.ceil(total / pageSize) : 1;

  const handleEdit = async (id: string) => {
    const detail = await getAdminNewsItem(id);
    setEditingId(id);
    setForm({
      title: detail.title,
      slug: detail.slug,
      content: detail.content,
      excerpt: detail.excerpt ?? '',
      category: detail.category ?? '',
      is_published: detail.is_published ?? false,
      is_featured: detail.is_featured ?? false,
      published_at: detail.published_at ?? '',
      tags: detail.tags ?? [],
    });
    setImageFile(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.title.trim() || !form.slug.trim() || !form.content.trim()) return;
    if (editingId) {
      updateMutation.mutate({ id: editingId, payload: form, image: imageFile });
    } else {
      createMutation.mutate({ payload: form, image: imageFile });
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-zinc-900">Новости</h2>
        <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
          <RefreshCw className="mr-2 h-4 w-4" />
          Обновить
        </Button>
      </div>

      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex min-h-[200px] items-center justify-center">
            <Loading />
          </div>
        ) : isError ? (
          <div className="p-4 text-sm text-red-600">Не удалось загрузить новости.</div>
        ) : items.length === 0 ? (
          <div className="p-4 text-sm text-zinc-500">Новости ещё не созданы.</div>
        ) : (
          <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
            <table className="w-full min-w-[700px] text-sm">
              <thead>
                <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                  <th className="px-3 py-2 text-left">Заголовок</th>
                  <th className="px-3 py-2 text-left">Slug</th>
                  <th className="px-3 py-2 text-left">Категория</th>
                  <th className="px-3 py-2 text-left">Опубликована</th>
                  <th className="px-3 py-2 text-left">Витрина</th>
                  <th className="px-3 py-2 text-left">Дата публикации</th>
                  <th className="px-3 py-2 text-left">Создана</th>
                  <th className="px-3 py-2 text-right">Действия</th>
                </tr>
              </thead>
              <tbody>
                {items.map(item => {
                  return (
                    <tr key={item.id} className="border-b border-zinc-100 last:border-0">
                      <td className="px-3 py-2 text-sm text-zinc-900">{item.title}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{item.slug}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{item.category || '—'}</td>
                      <td className="px-3 py-2 text-xs">
                        {item.is_published ? (
                          <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                            Да
                          </span>
                        ) : (
                          <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                            Нет
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-xs">
                        {item.is_featured ? (
                          <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-700">
                            На главной
                          </span>
                        ) : (
                          <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                            —
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(item.published_at)}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(item.created_at)}
                      </td>
                      <td className="px-3 py-2 text-right text-xs">
                        <button
                          type="button"
                          className="mr-2 text-[var(--color-brand)] hover:underline"
                          onClick={() => void handleEdit(item.id)}
                        >
                          Редактировать
                        </button>
                        <button
                          type="button"
                          className="text-red-600 hover:underline"
                          onClick={() => deleteMutation.mutate(item.id)}
                          disabled={deleteMutation.isPending}
                        >
                          Удалить
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-sm text-zinc-600">
          <div>
            Страница {page} из {totalPages}
          </div>
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page <= 1}
              onClick={() => setPage(p => Math.max(1, p - 1))}
            >
              Назад
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page >= totalPages}
              onClick={() => setPage(p => Math.min(totalPages, p + 1))}
            >
              Вперёд
            </Button>
          </div>
        </div>
      )}

      <Card className="space-y-3 p-4">
        <h3 className="text-sm font-semibold text-zinc-900">
          {editingId ? 'Редактирование новости' : 'Новая новость'}
        </h3>
        <form className="space-y-3" onSubmit={handleSubmit}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Заголовок</label>
              <input
                type="text"
                value={form.title}
                onChange={e => setForm({ ...form, title: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Slug</label>
              <input
                type="text"
                value={form.slug}
                onChange={e => setForm({ ...form, slug: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                required
              />
            </div>
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Краткое описание</label>
            <textarea
              value={form.excerpt ?? ''}
              onChange={e => setForm({ ...form, excerpt: e.target.value })}
              className="min-h-[60px] w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
            />
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Контент</label>
            <textarea
              value={form.content}
              onChange={e => setForm({ ...form, content: e.target.value })}
              className="min-h-[120px] w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              required
            />
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Категория</label>
              <input
                type="text"
                value={form.category ?? ''}
                onChange={e => setForm({ ...form, category: e.target.value || '' })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                placeholder="news, guide, review..."
              />
            </div>
            <div className="space-y-1">
              <label className="block text-xs font-medium text-zinc-500">Дата публикации</label>
              <input
                type="datetime-local"
                value={form.published_at ?? ''}
                onChange={e => setForm({ ...form, published_at: e.target.value })}
                className="w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex items-end gap-4">
              <label className="inline-flex items-center gap-2 text-xs font-medium text-zinc-600">
                <input
                  type="checkbox"
                  checked={form.is_published ?? false}
                  onChange={e => setForm({ ...form, is_published: e.target.checked })}
                />
                Опубликована
              </label>
              <label className="inline-flex items-center gap-2 text-xs font-medium text-zinc-600">
                <input
                  type="checkbox"
                  checked={form.is_featured ?? false}
                  onChange={e => setForm({ ...form, is_featured: e.target.checked })}
                />
                На главной
              </label>
            </div>
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-medium text-zinc-500">Изображение</label>
            <input
              type="file"
              accept="image/*"
              onChange={e => {
                const file = e.target.files?.[0] ?? null;
                setImageFile(file);
              }}
              className="block text-sm"
            />
          </div>
          <div className="flex justify-end gap-2">
            {editingId ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  setEditingId(null);
                  setForm(emptyNews());
                  setImageFile(null);
                }}
              >
                Отмена
              </Button>
            ) : null}
            <Button
              type="submit"
              size="sm"
              disabled={createMutation.isPending || updateMutation.isPending}
            >
              {editingId ? 'Сохранить' : 'Создать новость'}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}

function ReviewsTab() {
  const [managerPage, setManagerPage] = useState(1);
  const [productPage, setProductPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<'all' | 'approved' | 'pending'>('all');
  const [ratingFilter, setRatingFilter] = useState<'all' | '1' | '2' | '3' | '4' | '5'>('all');
  const [search, setSearch] = useState('');
  const [searchInput, setSearchInput] = useState('');

  const {
    data: managerData,
    isLoading: managerLoading,
    isError: managerError,
    refetch: refetchManagers,
  } = useQuery({
    queryKey: ['admin', 'content', 'manager-ratings', { page: managerPage }],
    queryFn: () => getAdminManagerRatings({ page: managerPage }),
  });

  const {
    data: productData,
    isLoading: productLoading,
    isError: productError,
    refetch: refetchProducts,
  } = useQuery({
    queryKey: [
      'admin',
      'content',
      'reviews',
      { page: productPage, statusFilter, ratingFilter, search },
    ],
    queryFn: () =>
      getAdminReviews({
        page: productPage,
        is_approved:
          statusFilter === 'all' ? undefined : statusFilter === 'approved' ? 'true' : 'false',
        rating: ratingFilter === 'all' ? undefined : ratingFilter,
        search: search || undefined,
      }),
  });

  const deleteManagerMutation = useMutation({
    mutationFn: (id: string) => deleteAdminManagerRating(id),
    onSuccess: () => {
      void refetchManagers();
    },
  });

  const approveMutation = useMutation({
    mutationFn: (review: AdminReviewListItem) =>
      updateAdminReviewApproval(review.id, !review.is_approved),
    onSuccess: () => {
      void refetchProducts();
    },
  });

  const deleteProductMutation = useMutation({
    mutationFn: (id: string) => deleteAdminReview(id),
    onSuccess: () => {
      void refetchProducts();
    },
  });

  const managerItems: AdminManagerRatingListItem[] = managerData?.results ?? [];
  const managerTotal = managerData?.count ?? 0;
  const managerPageSize = managerItems.length > 0 ? managerItems.length : 20;
  const managerTotalPages = managerPageSize > 0 ? Math.ceil(managerTotal / managerPageSize) : 1;

  const productItems: AdminReviewListItem[] = productData?.results ?? [];
  const productTotal = productData?.count ?? 0;
  const productPageSize = productItems.length > 0 ? productItems.length : 20;
  const productTotalPages = productPageSize > 0 ? Math.ceil(productTotal / productPageSize) : 1;

  return (
    <div className="space-y-8">
      <div className="space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold text-zinc-900">Отзывы о менеджерах</h2>
            <p className="text-xs text-zinc-500">
              Публикуются на странице «О нас». Удаление убирает отзыв с витрины.
            </p>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={() => refetchManagers()}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Обновить
          </Button>
        </div>

        <Card className="overflow-hidden">
          {managerLoading ? (
            <div className="flex min-h-[160px] items-center justify-center">
              <Loading />
            </div>
          ) : managerError ? (
            <div className="p-4 text-sm text-red-600">Не удалось загрузить отзывы о менеджерах.</div>
          ) : managerItems.length === 0 ? (
            <div className="p-4 text-sm text-zinc-500">Отзывов о менеджерах пока нет.</div>
          ) : (
            <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
              <table className="w-full min-w-[900px] text-sm">
                <thead>
                  <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                    <th className="px-3 py-2 text-left">Автор</th>
                    <th className="px-3 py-2 text-left">Менеджер</th>
                    <th className="px-3 py-2 text-left">Магазин</th>
                    <th className="px-3 py-2 text-left">Заказ</th>
                    <th className="px-3 py-2 text-left">Оценка</th>
                    <th className="px-3 py-2 text-left">Текст</th>
                    <th className="px-3 py-2 text-left">Дата</th>
                    <th className="px-3 py-2 text-right">Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {managerItems.map(row => (
                    <tr key={row.id} className="border-b border-zinc-100 last:border-0">
                      <td className="px-3 py-2 text-sm text-zinc-900">
                        {row.author_name || 'Покупатель'}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-700">{row.manager_name || '—'}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{row.store_name || '—'}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{row.order_number}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{row.rating}</td>
                      <td className="max-w-[280px] px-3 py-2 text-xs text-zinc-700">
                        {row.comment?.trim() || '—'}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(row.created_at)}
                      </td>
                      <td className="px-3 py-2 text-right text-xs">
                        <button
                          type="button"
                          className="text-red-600 hover:underline"
                          disabled={deleteManagerMutation.isPending}
                          onClick={() => {
                            if (window.confirm('Удалить этот отзыв о менеджере?')) {
                              deleteManagerMutation.mutate(row.id);
                            }
                          }}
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

        {managerTotalPages > 1 && (
          <div className="flex items-center justify-between text-sm text-zinc-600">
            <div>
              Страница {managerPage} из {managerTotalPages}
            </div>
            <div className="flex gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={managerPage <= 1}
                onClick={() => setManagerPage(p => Math.max(1, p - 1))}
              >
                Назад
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={managerPage >= managerTotalPages}
                onClick={() => setManagerPage(p => Math.min(managerTotalPages, p + 1))}
              >
                Вперёд
              </Button>
            </div>
          </div>
        )}
      </div>

      <div className="space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold text-zinc-900">Оценки товаров</h2>
            <p className="text-xs text-zinc-500">
              Оценки из завершённых заказов. Удаление пересчитывает рейтинг на витрине.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              value={searchInput}
              onChange={e => setSearchInput(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Enter') {
                  setProductPage(1);
                  setSearch(searchInput.trim());
                }
              }}
              placeholder="Товар, пользователь, заказ"
              className="min-w-[180px] rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm"
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                setProductPage(1);
                setSearch(searchInput.trim());
              }}
            >
              Найти
            </Button>
            <select
              value={ratingFilter}
              onChange={e => {
                setProductPage(1);
                setRatingFilter(e.target.value as typeof ratingFilter);
              }}
              className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm"
            >
              <option value="all">Все оценки</option>
              <option value="5">5 ★</option>
              <option value="4">4 ★</option>
              <option value="3">3 ★</option>
              <option value="2">2 ★</option>
              <option value="1">1 ★</option>
            </select>
            <select
              value={statusFilter}
              onChange={e => {
                setProductPage(1);
                setStatusFilter(e.target.value as 'all' | 'approved' | 'pending');
              }}
              className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm"
            >
              <option value="all">Все статусы</option>
              <option value="approved">Опубликованные</option>
              <option value="pending">Скрытые</option>
            </select>
            <Button type="button" variant="outline" size="sm" onClick={() => refetchProducts()}>
              <RefreshCw className="mr-2 h-4 w-4" />
              Обновить
            </Button>
          </div>
        </div>

        <Card className="overflow-hidden">
          {productLoading ? (
            <div className="flex min-h-[160px] items-center justify-center">
              <Loading />
            </div>
          ) : productError ? (
            <div className="p-4 text-sm text-red-600">Не удалось загрузить оценки товаров.</div>
          ) : productItems.length === 0 ? (
            <div className="p-4 text-sm text-zinc-500">Оценки по текущему фильтру не найдены.</div>
          ) : (
            <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
              <table className="w-full min-w-[980px] text-sm">
                <thead>
                  <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                    <th className="px-3 py-2 text-left">Товар</th>
                    <th className="px-3 py-2 text-left">Автор</th>
                    <th className="px-3 py-2 text-left">Оценка</th>
                    <th className="px-3 py-2 text-left">Комментарий</th>
                    <th className="px-3 py-2 text-left">Заказ</th>
                    <th className="px-3 py-2 text-left">Покупка</th>
                    <th className="px-3 py-2 text-left">Дата</th>
                    <th className="px-3 py-2 text-right">Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {productItems.map(review => {
                    const created = formatRuDateTime(review.created_at);
                    const author = review.author_name || review.name || '—';
                    return (
                      <tr key={review.id} className="border-b border-zinc-100 last:border-0">
                        <td className="px-3 py-2 text-sm text-zinc-900">
                          {review.product_slug ? (
                            <Link
                              href={`/products/${review.product_slug}`}
                              className="text-[var(--color-brand)] hover:underline"
                              target="_blank"
                            >
                              {review.product_title || review.product}
                            </Link>
                          ) : (
                            review.product_title || review.product
                          )}
                        </td>
                        <td className="px-3 py-2 text-xs text-zinc-700">{author}</td>
                        <td className="px-3 py-2 text-xs text-zinc-600">{review.rating} ★</td>
                        <td className="max-w-[260px] px-3 py-2 text-xs text-zinc-700">
                          {review.comment?.trim() || '—'}
                        </td>
                        <td className="px-3 py-2 text-xs text-zinc-600">
                          {review.order_id ? (
                            <Link
                              href={`/admin/orders?search=${encodeURIComponent(review.order_number || review.order_id)}`}
                              className="hover:underline"
                            >
                              {review.order_number || review.order_id.slice(0, 8)}
                            </Link>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="px-3 py-2 text-xs">
                          {review.is_verified_purchase ? (
                            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                              Да
                            </span>
                          ) : (
                            <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                              Нет
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-xs text-zinc-600">{created}</td>
                        <td className="space-x-3 px-3 py-2 text-right text-xs">
                          {!review.is_approved ? (
                            <button
                              type="button"
                              className="text-[var(--color-brand)] hover:underline"
                              onClick={() => approveMutation.mutate(review)}
                              disabled={approveMutation.isPending}
                            >
                              Опубликовать
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="text-red-600 hover:underline"
                            disabled={deleteProductMutation.isPending}
                            onClick={() => {
                              if (
                                window.confirm(
                                  'Удалить эту оценку товара? Рейтинг на витрине будет пересчитан.'
                                )
                              ) {
                                deleteProductMutation.mutate(review.id);
                              }
                            }}
                          >
                            Удалить
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {productTotalPages > 1 && (
          <div className="flex items-center justify-between text-sm text-zinc-600">
            <div>
              Страница {productPage} из {productTotalPages}
            </div>
            <div className="flex gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={productPage <= 1}
                onClick={() => setProductPage(p => Math.max(1, p - 1))}
              >
                Назад
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={productPage >= productTotalPages}
                onClick={() => setProductPage(p => Math.min(productTotalPages, p + 1))}
              >
                Вперёд
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function VideoReviewsTab() {
  const [page, setPage] = useState(1);
  const [showForm, setShowForm] = useState(false);
  const [videoFile, setVideoFile] = useState<File | null>(null);
  const [posterFile, setPosterFile] = useState<File | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [importMessage, setImportMessage] = useState<string | null>(null);
  const [form, setForm] = useState({
    title: '',
    author_name: '',
    city: '',
    quote: '',
    sort_order: 0,
    is_active: true,
  });

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['admin', 'content', 'video-reviews', { page }],
    queryFn: () => getAdminVideoReviews({ page }),
  });

  const createMutation = useMutation({
    mutationFn: (fd: FormData) => createAdminVideoReview(fd),
    onSuccess: () => {
      setForm({ title: '', author_name: '', city: '', quote: '', sort_order: 0, is_active: true });
      setVideoFile(null);
      setPosterFile(null);
      setFormError(null);
      setShowForm(false);
      void refetch();
    },
    onError: error => {
      // Диагностика в консоль для поддержки; пользователю — понятный текст.
      console.error('[admin video-review upload]', error);
      setFormError(getVideoReviewUploadErrorMessage(error));
    },
  });

  const importMutation = useMutation({
    mutationFn: () => importAdminLegacyVideoReviews(),
    onSuccess: result => {
      setImportMessage(
        `Импорт: добавлено ${result.created.length}, пропущено ${result.skipped.length}` +
          (result.errors.length ? `, ошибок ${result.errors.length}` : '')
      );
      void refetch();
    },
    onError: () => setImportMessage('Не удалось импортировать видео с сайта.'),
  });

  const patchMutation = useMutation({
    mutationFn: ({ id, fd }: { id: string; fd: FormData }) => updateAdminVideoReview(id, fd),
    onSuccess: () => {
      void refetch();
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminVideoReview(id),
    onSuccess: () => {
      void refetch();
    },
  });

  const items: AdminVideoReviewListItem[] = data?.results ?? [];
  const total = data?.count ?? 0;
  const pageSize = items.length > 0 ? items.length : 20;
  const totalPages = pageSize > 0 ? Math.ceil(total / pageSize) : 1;

  const handleCreate = (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (createMutation.isPending) return;
    if (!form.author_name.trim()) {
      setFormError('Укажите имя автора.');
      return;
    }
    if (!videoFile) {
      setFormError('Выберите видеофайл (.mp4, .webm, .mov, до 10 МБ).');
      return;
    }
    const maxBytes = 10 * 1024 * 1024;
    if (videoFile.size > maxBytes) {
      setFormError('Файл слишком большой. Максимальный размер видео — 10 МБ.');
      return;
    }
    const lower = videoFile.name.toLowerCase();
    if (!lower.endsWith('.mp4') && !lower.endsWith('.webm') && !lower.endsWith('.mov')) {
      setFormError('Неподдерживаемый формат. Допустимы: .mp4, .webm, .mov.');
      return;
    }
    const fd = new FormData();
    fd.append('title', form.title);
    fd.append('author_name', form.author_name.trim());
    fd.append('city', form.city);
    fd.append('quote', form.quote);
    fd.append('sort_order', String(form.sort_order || 0));
    fd.append('is_active', String(form.is_active));
    fd.append('video', videoFile);
    if (posterFile) fd.append('poster', posterFile);
    createMutation.mutate(fd);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-sm font-semibold text-zinc-900">Видеоотзывы</h2>
          <p className="text-xs text-zinc-500">
            Блок на главной. Неактивные записи остаются здесь, но скрыты на сайте.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            onClick={() => {
              setShowForm(v => !v);
              setFormError(null);
            }}
          >
            {showForm ? 'Скрыть форму' : 'Добавить видеоотзыв'}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={importMutation.isPending}
            onClick={() => importMutation.mutate()}
          >
            {importMutation.isPending ? 'Импорт…' : 'Импорт с сайта'}
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Обновить
          </Button>
        </div>
      </div>

      {importMessage ? <p className="text-xs text-zinc-600">{importMessage}</p> : null}

      {showForm ? (
        <Card className="space-y-3 p-4">
          <h3 className="text-sm font-medium text-zinc-900">Добавить видеоотзыв</h3>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={handleCreate}>
            <label className="text-xs text-zinc-600">
              Автор *
              <input
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                value={form.author_name}
                onChange={e => setForm(f => ({ ...f, author_name: e.target.value }))}
                required
              />
            </label>
            <label className="text-xs text-zinc-600">
              Заголовок
              <input
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                value={form.title}
                onChange={e => setForm(f => ({ ...f, title: e.target.value }))}
              />
            </label>
            <label className="text-xs text-zinc-600">
              Город
              <input
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                value={form.city}
                onChange={e => setForm(f => ({ ...f, city: e.target.value }))}
              />
            </label>
            <label className="text-xs text-zinc-600">
              Порядок
              <input
                type="number"
                min={0}
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                value={form.sort_order}
                onChange={e => setForm(f => ({ ...f, sort_order: Number(e.target.value) || 0 }))}
              />
            </label>
            <label className="text-xs text-zinc-600 sm:col-span-2">
              Короткий текст
              <input
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm"
                value={form.quote}
                onChange={e => setForm(f => ({ ...f, quote: e.target.value }))}
              />
            </label>
            <label className="text-xs text-zinc-600">
              Видеофайл * (.mp4 / .webm / .mov, до 10 МБ)
              <input
                type="file"
                accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov"
                className="mt-1 block w-full text-sm"
                onChange={e => setVideoFile(e.target.files?.[0] ?? null)}
                required
              />
            </label>
            <label className="text-xs text-zinc-600">
              Обложка (poster)
              <input
                type="file"
                accept="image/*"
                className="mt-1 block w-full text-sm"
                onChange={e => setPosterFile(e.target.files?.[0] ?? null)}
              />
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-700 sm:col-span-2">
              <input
                type="checkbox"
                checked={form.is_active}
                onChange={e => setForm(f => ({ ...f, is_active: e.target.checked }))}
              />
              Опубликовать на главной
            </label>
            {formError ? <p className="text-xs text-red-600 sm:col-span-2">{formError}</p> : null}
            <div className="sm:col-span-2">
              <Button type="submit" size="sm" disabled={createMutation.isPending}>
                {createMutation.isPending ? 'Загрузка…' : 'Добавить'}
              </Button>
            </div>
          </form>
        </Card>
      ) : null}

      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex min-h-[160px] items-center justify-center">
            <Loading />
          </div>
        ) : isError ? (
          <div className="p-4 text-sm text-red-600">Не удалось загрузить видеоотзывы.</div>
        ) : items.length === 0 ? (
          <div className="p-4 text-sm text-zinc-500">Видеоотзывов пока нет.</div>
        ) : (
          <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
            <table className="w-full min-w-[960px] text-sm">
              <thead>
                <tr className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase text-zinc-500">
                  <th className="px-3 py-2 text-left">Превью</th>
                  <th className="px-3 py-2 text-left">Автор</th>
                  <th className="px-3 py-2 text-left">Заголовок</th>
                  <th className="px-3 py-2 text-left">Порядок</th>
                  <th className="px-3 py-2 text-left">Публикация</th>
                  <th className="px-3 py-2 text-left">Дата</th>
                  <th className="px-3 py-2 text-right">Действия</th>
                </tr>
              </thead>
              <tbody>
                {items.map(row => {
                  const posterUrl = row.poster ? getMediaUrl(row.poster) : null;
                  const videoUrl = row.video ? getMediaUrl(row.video) : null;
                  return (
                    <tr key={row.id} className="border-b border-zinc-100 last:border-0">
                      <td className="px-3 py-2">
                        {posterUrl ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img
                            src={posterUrl}
                            alt=""
                            className="h-14 w-10 rounded object-cover bg-zinc-100"
                          />
                        ) : videoUrl ? (
                          <video
                            src={videoUrl}
                            className="h-14 w-10 rounded object-cover bg-zinc-900"
                            muted
                            preload="metadata"
                          />
                        ) : (
                          <span className="text-xs text-zinc-400">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-sm text-zinc-900">{row.author_name}</td>
                      <td className="px-3 py-2 text-xs text-zinc-700">{row.title || '—'}</td>
                      <td className="px-3 py-2 text-xs text-zinc-600">{row.sort_order}</td>
                      <td className="px-3 py-2 text-xs">
                        {row.is_active ? (
                          <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                            На сайте
                          </span>
                        ) : (
                          <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-zinc-500">
                            Скрыт
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-xs text-zinc-600">
                        {formatRuDateTime(row.created_at)}
                      </td>
                      <td className="space-x-3 px-3 py-2 text-right text-xs">
                        {videoUrl ? (
                          <a
                            href={videoUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-[var(--color-brand)] hover:underline"
                          >
                            Смотреть
                          </a>
                        ) : null}
                        <button
                          type="button"
                          className="text-[var(--color-brand)] hover:underline"
                          disabled={patchMutation.isPending}
                          onClick={() => {
                            const fd = new FormData();
                            fd.append('is_active', String(!row.is_active));
                            patchMutation.mutate({ id: row.id, fd });
                          }}
                        >
                          {row.is_active ? 'Снять с публикации' : 'Опубликовать'}
                        </button>
                        <button
                          type="button"
                          className="text-red-600 hover:underline"
                          disabled={deleteMutation.isPending}
                          onClick={() => {
                            if (window.confirm('Удалить видеоотзыв и файл из хранилища?')) {
                              deleteMutation.mutate(row.id);
                            }
                          }}
                        >
                          Удалить
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-sm text-zinc-600">
          <div>
            Страница {page} из {totalPages}
          </div>
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page <= 1}
              onClick={() => setPage(p => Math.max(1, p - 1))}
            >
              Назад
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={page >= totalPages}
              onClick={() => setPage(p => Math.min(totalPages, p + 1))}
            >
              Вперёд
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function GalleryTab() {
  const [placement, setPlacement] = useState<PageGalleryPlacement>('stores_hero');
  const [file, setFile] = useState<File | null>(null);
  const [altText, setAltText] = useState('');
  const [sortOrder, setSortOrder] = useState(0);
  const [importMessage, setImportMessage] = useState<string | null>(null);

  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ['admin', 'page-gallery', placement],
    queryFn: () => getAdminPageGallery(placement),
  });

  const items = data?.results ?? [];

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error('Выберите файл');
      const fd = new FormData();
      fd.append('placement', placement);
      fd.append('image', file);
      fd.append('alt_text', altText);
      fd.append('sort_order', String(sortOrder));
      fd.append('is_active', 'true');
      return createAdminPageGallery(fd);
    },
    onSuccess: () => {
      void refetch();
      setFile(null);
      setAltText('');
      setSortOrder(0);
    },
  });

  const importMutation = useMutation({
    mutationFn: () => importAdminStaticPageGallery(),
    onSuccess: result => {
      setImportMessage(
        `Импорт magazins: добавлено ${result.created.length}, пропущено ${result.skipped.length}` +
          (result.errors.length ? `, ошибок ${result.errors.length}` : '')
      );
      setPlacement('stores_hero');
      void refetch();
    },
    onError: () => setImportMessage('Не удалось импортировать фото с сайта.'),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteAdminPageGallery(id),
    onSuccess: () => void refetch(),
  });

  return (
    <div className="space-y-6">
      <Card className="p-6">
        <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-lg font-semibold text-zinc-900">Добавить фото</h2>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={importMutation.isPending}
            onClick={() => importMutation.mutate()}
          >
            {importMutation.isPending ? 'Импорт…' : 'Импорт фото с сайта'}
          </Button>
        </div>
        {importMessage ? <p className="mb-3 text-xs text-zinc-600">{importMessage}</p> : null}
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-sm text-zinc-600">Страница</label>
            <select
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
              value={placement}
              onChange={e => setPlacement(e.target.value as PageGalleryPlacement)}
            >
              <option value="stores_hero">Магазины — hero</option>
              <option value="about_hero">О нас — hero</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-sm text-zinc-600">Порядок</label>
            <input
              type="number"
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
              value={sortOrder}
              onChange={e => setSortOrder(Number(e.target.value))}
            />
          </div>
          <div className="sm:col-span-2">
            <label className="mb-1 block text-sm text-zinc-600">Alt-текст</label>
            <input
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
              value={altText}
              onChange={e => setAltText(e.target.value)}
            />
          </div>
          <div className="sm:col-span-2">
            <label className="mb-1 block text-sm text-zinc-600">Изображение *</label>
            <input
              type="file"
              accept="image/*"
              onChange={e => setFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <Button
            type="button"
            disabled={!file || createMutation.isPending}
            onClick={() => createMutation.mutate()}
          >
            Загрузить
          </Button>
        </div>
      </Card>

      <Card className="p-6">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-zinc-900">Загруженные ({placement})</h2>
          <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
            <RefreshCw className={`h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} />
          </Button>
        </div>
        {isLoading ? (
          <Loading />
        ) : items.length === 0 ? (
          <p className="text-sm text-zinc-500">
            Нет изображений для этой страницы. Для «Магазины» нажмите «Импорт фото с сайта», если
            файлы уже лежат в public/magazins.
          </p>
        ) : (
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {items.map(item => {
              const src = getMediaUrl(item.image) || item.image;
              return (
                <li key={item.id} className="rounded-xl border border-zinc-200 p-3">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={src}
                    alt={item.alt_text}
                    className="mb-2 aspect-[4/3] w-full rounded-lg object-cover"
                  />
                  <p className="text-xs text-zinc-500">
                    {placement === 'stores_hero' ? 'Магазины' : 'О нас'} · порядок {item.sort_order}
                  </p>
                  {item.alt_text ? (
                    <p className="mt-1 truncate text-xs text-zinc-400" title={item.alt_text}>
                      {item.alt_text}
                    </p>
                  ) : null}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="mt-2 text-red-600"
                    onClick={() => {
                      if (window.confirm('Удалить изображение?')) deleteMutation.mutate(item.id);
                    }}
                  >
                    Удалить
                  </Button>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
