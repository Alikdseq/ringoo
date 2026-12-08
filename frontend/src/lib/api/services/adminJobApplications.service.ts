import { apiClient, type PaginatedResponse } from '@/lib/api/client';

export type JobApplicationStatus = 'new' | 'in_review' | 'hired' | 'rejected' | 'closed';

export interface AdminJobApplication {
  id: string;
  application_number: string;
  position: string;
  full_name: string;
  birth_date: string | null;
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
  status: JobApplicationStatus;
  status_display: string;
  created_at: string;
  updated_at: string;
}

export async function getAdminJobApplications(params?: {
  page?: number;
  status?: string;
  search?: string;
}): Promise<PaginatedResponse<AdminJobApplication>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminJobApplication>>(
    '/admin/crm/job-applications/',
    { params }
  );
  return data;
}

export async function getAdminJobApplication(id: string): Promise<AdminJobApplication> {
  const { data } = await apiClient.get<AdminJobApplication>(`/admin/crm/job-applications/${id}/`);
  return data;
}

export async function updateAdminJobApplicationStatus(
  id: string,
  status: string
): Promise<AdminJobApplication> {
  const { data } = await apiClient.patch<AdminJobApplication>(
    `/admin/crm/job-applications/${id}/patch/`,
    { status }
  );
  return data;
}

export async function downloadAdminJobApplicationPdf(id: string): Promise<Blob> {
  const { data } = await apiClient.get<Blob>(`/admin/crm/job-applications/${id}/download/`, {
    params: { file_format: 'pdf' },
    responseType: 'blob',
  });
  return data;
}

/** @deprecated используйте downloadAdminJobApplicationPdf */
export async function downloadAdminJobApplicationHtml(id: string): Promise<Blob> {
  return downloadAdminJobApplicationPdf(id);
}
