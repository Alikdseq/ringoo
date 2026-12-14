import { apiClient, type PaginatedResponse } from '@/lib/api/client';
import type { DeliveryAddress, UserProfile } from '@/types';

export interface AdminUserListItem {
  id: string;
  phone: string;
  email: string | null;
  is_active: boolean;
  is_staff: boolean;
  onec_partner_id?: string | null;
  onec_partner_status?: string | null;
  onec_partner_synced_at?: string | null;
  created_at: string;
}

export interface AdminUserListParams {
  page?: number;
  search?: string;
}

export interface AdminUserDetail {
  id: string;
  phone: string;
  email: string | null;
  is_active: boolean;
  is_staff: boolean;
  is_superuser?: boolean;
  groups: string[];
  profile: UserProfile | null;
  delivery_addresses: DeliveryAddress[];
  onec_partner_id?: string | null;
  onec_partner_status?: string | null;
  onec_partner_synced_at?: string | null;
  onec_partner_last_error?: string | null;
  created_at: string;
}

export interface AdminUserUpdatePayload {
  is_active?: boolean;
  is_staff?: boolean;
  groups?: string[];
  /** Суперпользователь: staff + все RINGOO_ADMIN_GROUPS (не is_superuser). */
  grant_administrator_role?: boolean;
}

/** Операционные группы «роли администратора» (без ringoo_bonus). */
export const RINGOO_ADMIN_GROUPS = [
  'ringoo_orders',
  'ringoo_catalog',
  'ringoo_content',
  'ringoo_crm',
  'ringoo_reports',
  'ringoo_users',
  'ringoo_stores',
] as const;

export function hasAdministratorRole(user: {
  is_staff?: boolean;
  groups?: string[] | null;
}): boolean {
  if (!user.is_staff) return false;
  const groups = user.groups ?? [];
  return RINGOO_ADMIN_GROUPS.every(g => groups.includes(g));
}

export async function getAdminUsers(
  params: AdminUserListParams = {}
): Promise<PaginatedResponse<AdminUserListItem>> {
  const { data } = await apiClient.get<PaginatedResponse<AdminUserListItem>>('/admin/users/', {
    params,
  });
  return data;
}

export async function getAdminUser(id: string): Promise<AdminUserDetail> {
  const { data } = await apiClient.get<AdminUserDetail>(`/admin/users/${id}/`);
  return data;
}

export async function updateAdminUser(
  id: string,
  payload: AdminUserUpdatePayload
): Promise<AdminUserDetail> {
  const { data } = await apiClient.patch<AdminUserDetail>(`/admin/users/${id}/patch/`, payload);
  return data;
}
