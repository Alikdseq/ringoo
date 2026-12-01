import { apiClient } from '@/lib/api/client';

export interface VideoReviewDto {
  id: string;
  title: string;
  author_name: string;
  city: string;
  quote: string;
  video_url: string | null;
  poster_url: string | null;
  sort_order: number;
}

export async function getVideoReviews(): Promise<VideoReviewDto[]> {
  const { data } = await apiClient.get<VideoReviewDto[]>('/content/video-reviews/');
  return Array.isArray(data) ? data : [];
}
