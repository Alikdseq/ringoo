import { beforeEach, describe, expect, it, vi } from 'vitest';

const post = vi.fn();
const get = vi.fn();
const del = vi.fn();

vi.mock('@/lib/api/client', () => ({
  apiClient: {
    post: (...args: unknown[]) => post(...args),
    get: (...args: unknown[]) => get(...args),
    delete: (...args: unknown[]) => del(...args),
  },
}));

import {
  deleteAdminStoreImage,
  getAdminStoreImages,
  uploadAdminStoreImage,
} from './adminStores.service';

describe('adminStores.service images', () => {
  beforeEach(() => {
    post.mockReset();
    get.mockReset();
    del.mockReset();
  });

  it('getAdminStoreImages unwraps paginated payload', async () => {
    get.mockResolvedValue({
      data: {
        count: 1,
        next: null,
        previous: null,
        results: [{ id: 'img-1', store: 's1', image_url: '/m/1.jpg', alt_text: null, sort_order: 0, is_active: true }],
      },
    });
    const rows = await getAdminStoreImages('s1');
    expect(rows).toHaveLength(1);
    expect(rows[0]?.id).toBe('img-1');
  });

  it('getAdminStoreImages keeps plain array', async () => {
    get.mockResolvedValue({
      data: [{ id: 'img-2', store: 's1', image_url: '/m/2.jpg', alt_text: 'a', sort_order: 1, is_active: true }],
    });
    const rows = await getAdminStoreImages('s1');
    expect(rows).toHaveLength(1);
    expect(rows[0]?.id).toBe('img-2');
  });

  it('uploadAdminStoreImage posts FormData without forcing multipart Content-Type string', async () => {
    post.mockResolvedValue({
      data: {
        id: 'img-3',
        store: 's1',
        image_url: '/m/3.jpg',
        alt_text: null,
        sort_order: 0,
        is_active: true,
      },
    });
    const file = new File([new Uint8Array([1, 2, 3])], 'shop.jpg', { type: 'image/jpeg' });
    await uploadAdminStoreImage('s1', file);
    expect(post).toHaveBeenCalledTimes(1);
    const [url, body, config] = post.mock.calls[0]!;
    expect(url).toBe('/admin/stores/s1/images/');
    expect(body).toBeInstanceOf(FormData);
    expect(config?.headers?.['Content-Type']).toBe(false);
  });

  it('deleteAdminStoreImage uses store-scoped URL', async () => {
    del.mockResolvedValue({});
    await deleteAdminStoreImage('store-1', 'img-9');
    expect(del).toHaveBeenCalledWith('/admin/stores/store-1/images/img-9/');
  });
});
