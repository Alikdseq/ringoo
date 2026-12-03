import { apiClient, type PaginatedResponse } from '@/lib/api/client';
import type { ContentTag } from '@/types';

export interface AdminArticleListItem {
  id: string;
  title: string;
  slug: string;
  category: string | null;
  is_published: boolean;
  published_at: string | null;
  created_at: string;
}

export interface AdminNewsListItem {
  id: string;
  title: string;
  slug: string;
  category: string | null;
  is_published: boolean;
  is_featured: boolean;
  published_at: string | null;
  created_at: string;
}

export interface AdminReviewListItem {
  id: string;
  product: string;
  product_title?: string;
  product_slug?: string;
  user: string | null;
  name: string;
  author_name?: string;
  /** Доступен только в admin_api (SEC-002). */
  email?: string | null;
  rating: number;
  comment: string;
  is_approved: boolean;
  is_verified_purchase: boolean;
  order_id?: string | null;
  order_number?: string | null;
  order_item?: string | null;
  created_at: string;
}

export interface AdminArticleParams {
  page?: number;
}

export interface AdminNewsParams {
  page?: number;
}

export interface AdminReviewParams {
  page?: number;
  is_approved?: string;
  rating?: number | string;
  search?: string;
  date_from?: string;
  date_to?: string;
  is_verified_purchase?: string;
}

export interface AdminArticlePayload {
  title: string;
  slug: string;
  content: string;
  excerpt?: string;
  category?: string | null;
  is_published?: boolean;
  published_at?: string | null;
  tags?: string[];
}

export interface AdminNewsPayload {
  title: string;
  slug: string;
  content: string;
  excerpt?: string;
  category?: string | null;
  is_published?: boolean;
  is_featured?: boolean;
  published_at?: string | null;
  tags?: string[];
}

export async function getAdminTags(): Promise<ContentTag[]> {
  const { data } = await apiClient.get<ContentTag[]>('/admin/content/tags/');
  return Array.isArray(data) ? data : [];
}

export async function getAdminArticles(
  params: AdminArticleParams = {}
): Promise<PaginatedResponse<AdminArticleListItem>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminArticleListItem>>(
    '/admin/content/articles/',
    { params }
  );
  return data;
}

function buildArticleFormData(payload: AdminArticlePayload, imageFile?: File | null): FormData {
  const formData = new FormData();
  formData.append('title', payload.title);
  formData.append('slug', payload.slug);
  formData.append('content', payload.content);
  if (payload.excerpt != null) {
    formData.append('excerpt', payload.excerpt);
  }
  if (payload.category != null) {
    formData.append('category', payload.category);
  }
  if (typeof payload.is_published === 'boolean') {
    formData.append('is_published', String(payload.is_published));
  }
  if (payload.published_at != null) {
    formData.append('published_at', payload.published_at);
  }
  if (payload.tags && payload.tags.length > 0) {
    for (const tagId of payload.tags) {
      formData.append('tags', tagId);
    }
  }
  if (imageFile) {
    formData.append('image', imageFile);
  }
  return formData;
}

function buildNewsFormData(payload: AdminNewsPayload, imageFile?: File | null): FormData {
  const formData = new FormData();
  formData.append('title', payload.title);
  formData.append('slug', payload.slug);
  formData.append('content', payload.content);
  if (payload.excerpt != null) {
    formData.append('excerpt', payload.excerpt);
  }
  if (payload.category != null) {
    formData.append('category', payload.category);
  }
  if (typeof payload.is_published === 'boolean') {
    formData.append('is_published', String(payload.is_published));
  }
  if (typeof payload.is_featured === 'boolean') {
    formData.append('is_featured', String(payload.is_featured));
  }
  if (payload.published_at != null) {
    formData.append('published_at', payload.published_at);
  }
  if (payload.tags && payload.tags.length > 0) {
    for (const tagId of payload.tags) {
      formData.append('tags', tagId);
    }
  }
  if (imageFile) {
    formData.append('image', imageFile);
  }
  return formData;
}

export async function getAdminNews(
  params: AdminNewsParams = {}
): Promise<PaginatedResponse<AdminNewsListItem>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminNewsListItem>>(
    '/admin/content/news/',
    { params }
  );
  return data;
}

export async function createAdminArticle(
  payload: AdminArticlePayload,
  imageFile?: File | null
): Promise<AdminArticleListItem> {
  const formData = buildArticleFormData(payload, imageFile);
  const { data } = await apiClient.post<AdminArticleListItem>(
    '/admin/content/articles/create/',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  return data;
}

export interface AdminArticleDetail extends AdminArticlePayload {
  id: string;
  created_at?: string;
  updated_at?: string;
}

export interface AdminNewsDetail extends AdminNewsPayload {
  id: string;
  created_at?: string;
  updated_at?: string;
}

export async function getAdminArticle(id: string): Promise<AdminArticleDetail> {
  const { data } = await apiClient.get<AdminArticleDetail>(`/admin/content/articles/${id}/`);
  return data;
}

export async function getAdminNewsItem(id: string): Promise<AdminNewsDetail> {
  const { data } = await apiClient.get<AdminNewsDetail>(`/admin/content/news/${id}/`);
  return data;
}

export async function updateAdminArticle(
  id: string,
  payload: AdminArticlePayload,
  imageFile?: File | null
): Promise<AdminArticleListItem> {
  const formData = buildArticleFormData(payload, imageFile);
  const { data } = await apiClient.patch<AdminArticleListItem>(
    `/admin/content/articles/${id}/`,
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  return data;
}

export async function deleteAdminArticle(id: string): Promise<void> {
  await apiClient.delete(`/admin/content/articles/${id}/`);
}

export async function createAdminNews(
  payload: AdminNewsPayload,
  imageFile?: File | null
): Promise<AdminNewsListItem> {
  const formData = buildNewsFormData(payload, imageFile);
  const { data } = await apiClient.post<AdminNewsListItem>(
    '/admin/content/news/create/',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  return data;
}

export async function updateAdminNews(
  id: string,
  payload: AdminNewsPayload,
  imageFile?: File | null
): Promise<AdminNewsListItem> {
  const formData = buildNewsFormData(payload, imageFile);
  const { data } = await apiClient.patch<AdminNewsListItem>(
    `/admin/content/news/${id}/`,
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  return data;
}

export async function deleteAdminNews(id: string): Promise<void> {
  await apiClient.delete(`/admin/content/news/${id}/`);
}

export async function getAdminReviews(
  params: AdminReviewParams = {}
): Promise<PaginatedResponse<AdminReviewListItem>> {
  const query: Record<string, string | number | undefined> = {};
  if (params.page) {
    query.page = params.page;
  }
  if (params.is_approved) {
    query.is_approved = params.is_approved;
  }
  if (params.rating != null && params.rating !== '') {
    query.rating = params.rating;
  }
  if (params.search?.trim()) {
    query.search = params.search.trim();
  }
  if (params.date_from) {
    query.date_from = params.date_from;
  }
  if (params.date_to) {
    query.date_to = params.date_to;
  }
  if (params.is_verified_purchase) {
    query.is_verified_purchase = params.is_verified_purchase;
  }

  const { data } = await apiClient.get<PaginatedResponse<AdminReviewListItem>>(
    '/admin/content/reviews/',
    { params: query }
  );
  return data;
}

export async function updateAdminReviewApproval(
  id: string,
  isApproved: boolean
): Promise<AdminReviewListItem> {
  const { data } = await apiClient.patch<AdminReviewListItem>(
    `/admin/content/reviews/${id}/patch/`,
    { is_approved: isApproved }
  );
  return data;
}

export async function deleteAdminReview(id: string): Promise<void> {
  await apiClient.delete(`/admin/content/reviews/${id}/patch/`);
}

/** Отзывы о менеджерах (блок «О нас» / ratings-summary). */
export interface AdminManagerRatingListItem {
  id: string;
  order: string;
  order_number: string;
  manager: string | null;
  manager_name: string | null;
  store_name: string | null;
  author_name: string | null;
  rating: number;
  comment: string | null;
  created_at: string;
}

export async function getAdminManagerRatings(
  params: { page?: number } = {}
): Promise<PaginatedResponse<AdminManagerRatingListItem>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminManagerRatingListItem>>(
    '/admin/content/manager-ratings/',
    { params }
  );
  return data;
}

export async function deleteAdminManagerRating(id: string): Promise<void> {
  await apiClient.delete(`/admin/content/manager-ratings/${id}/`);
}

export interface AdminVideoReviewListItem {
  id: string;
  title: string;
  author_name: string;
  city: string;
  quote: string;
  video: string | null;
  poster: string | null;
  sort_order: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export async function getAdminVideoReviews(
  params: { page?: number } = {}
): Promise<PaginatedResponse<AdminVideoReviewListItem>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminVideoReviewListItem>>(
    '/admin/content/video-reviews/',
    { params }
  );
  return data;
}

/** Timeout только для multipart upload видео (глобальный apiClient = 10s слишком мал). */
const VIDEO_REVIEW_UPLOAD_TIMEOUT_MS = 120_000;

export async function createAdminVideoReview(
  formData: FormData
): Promise<AdminVideoReviewListItem> {
  const { data } = await apiClient.post<AdminVideoReviewListItem>(
    '/admin/content/video-reviews/create/',
    formData,
    // Сбрасываем default application/json; boundary выставит runtime для FormData.
    { headers: { 'Content-Type': false }, timeout: VIDEO_REVIEW_UPLOAD_TIMEOUT_MS }
  );
  return data;
}

export async function updateAdminVideoReview(
  id: string,
  formData: FormData
): Promise<AdminVideoReviewListItem> {
  const { data } = await apiClient.patch<AdminVideoReviewListItem>(
    `/admin/content/video-reviews/${id}/`,
    formData,
    { headers: { 'Content-Type': false }, timeout: VIDEO_REVIEW_UPLOAD_TIMEOUT_MS }
  );
  return data;
}

/** Понятное сообщение об ошибке загрузки видеоотзыва (без stack trace). */
export function getVideoReviewUploadErrorMessage(error: unknown): string {
  if (!error || typeof error !== 'object') {
    return 'Не удалось загрузить видеоотзыв. Попробуйте ещё раз.';
  }
  const err = error as {
    code?: string;
    message?: string;
    response?: { status?: number; data?: unknown };
  };
  const status = err.response?.status;
  const data = err.response?.data;

  if (err.code === 'ECONNABORTED' || /timeout/i.test(String(err.message ?? ''))) {
    return 'Превышено время ожидания загрузки. Проверьте соединение и размер файла (до 10 МБ).';
  }
  if (!err.response) {
    return 'Сетевая ошибка при загрузке. Проверьте соединение и повторите попытку.';
  }
  if (status === 401) {
    return 'Сессия истекла. Войдите в административную панель снова.';
  }
  if (status === 403) {
    return 'Недостаточно прав для загрузки видеоотзывов.';
  }
  if (status === 413) {
    return 'Файл слишком большой. Максимальный размер видео — 10 МБ.';
  }

  const collectMessages = (payload: unknown): string[] => {
    if (!payload) return [];
    if (typeof payload === 'string') return [payload];
    if (typeof payload !== 'object') return [];
    const obj = payload as Record<string, unknown>;
    if (typeof obj.detail === 'string') return [obj.detail];
    const out: string[] = [];
    for (const [key, val] of Object.entries(obj)) {
      if (Array.isArray(val)) {
        out.push(...val.map(v => `${key}: ${String(v)}`));
      } else if (typeof val === 'string') {
        out.push(key === 'detail' ? val : `${key}: ${val}`);
      }
    }
    return out;
  };

  const messages = collectMessages(data);
  const joined = messages.join(' ').toLowerCase();
  if (/размер|size|не должен превышать|too large|upload.*memory/i.test(joined)) {
    return messages[0] || 'Файл слишком большой. Максимальный размер видео — 10 МБ.';
  }
  if (/формат|расширен|\.mp4|\.webm|\.mov|допустим/i.test(joined)) {
    return messages[0] || 'Неподдерживаемый формат. Допустимы: .mp4, .webm, .mov.';
  }
  if (messages.length) {
    return messages.slice(0, 3).join(' ');
  }
  if (status && status >= 500) {
    return 'Внутренняя ошибка сервера при загрузке. Попробуйте позже.';
  }
  return 'Не удалось загрузить видеоотзыв. Проверьте файл и повторите попытку.';
}

export async function deleteAdminVideoReview(id: string): Promise<void> {
  await apiClient.delete(`/admin/content/video-reviews/${id}/`);
}

export async function importAdminLegacyVideoReviews(): Promise<{
  created: string[];
  skipped: string[];
  errors: string[];
}> {
  const { data } = await apiClient.post<{
    created: string[];
    skipped: string[];
    errors: string[];
  }>('/admin/content/video-reviews/import-legacy/');
  return data;
}
