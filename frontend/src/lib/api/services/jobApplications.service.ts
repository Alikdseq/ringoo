import { apiClient } from '@/lib/api/client';

export interface JobApplicationPayload {
  full_name: string;
  birth_date?: string | null;
  phone: string;
  email?: string;
  address?: string;
  education?: string;
  last_job?: string;
  sales_experience?: string;
  pc_skills?: string;
  desired_schedule?: string;
  desired_salary?: string;
  ready_shift_weekends?: string;
  available_from?: string;
  vacancy_source?: string;
  accuracy_confirmed: boolean;
  consent_personal_data: boolean;
}

export interface JobApplicationCreateResponse {
  id: string;
  application_number: string;
  created_at: string;
}

export async function createJobApplication(
  payload: JobApplicationPayload,
  idempotencyKey?: string
): Promise<JobApplicationCreateResponse> {
  const { data } = await apiClient.post<JobApplicationCreateResponse>(
    '/crm/job-applications/',
    payload,
    {
      headers: idempotencyKey ? { 'X-Idempotency-Key': idempotencyKey } : undefined,
    }
  );
  return data;
}
