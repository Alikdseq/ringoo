import { describe, it, expect, afterEach } from 'vitest';
import { encodeMediaPathSegments, getMediaUrl, resolvePublicMediaSrc } from './image-url';

describe('getMediaUrl', () => {
  const keys = [
    'NEXT_PUBLIC_API_URL',
    'NEXT_PUBLIC_API_V1_URL',
    'NEXT_PUBLIC_SITE_URL',
    'NEXT_PUBLIC_APP_URL',
    'RINGOO_NGROK_DEMO',
  ] as const;
  const originalEnv: Record<string, string | undefined> = {};

  afterEach(() => {
    for (const key of keys) {
      if (originalEnv[key] === undefined) {
        delete process.env[key];
      } else {
        process.env[key] = originalEnv[key];
      }
    }
  });

  function clearPublicEnv() {
    for (const key of keys) {
      originalEnv[key] = process.env[key];
      delete process.env[key];
    }
  }

  it('returns empty string for undefined', () => {
    clearPublicEnv();
    expect(getMediaUrl(undefined)).toBe('');
  });

  it('returns path as-is when it starts with http', () => {
    clearPublicEnv();
    expect(getMediaUrl('https://cdn.example.com/img.png')).toBe('https://cdn.example.com/img.png');
    expect(getMediaUrl('http://localhost/media/x.png')).toBe('http://localhost/media/x.png');
  });

  it('prepends base URL for path starting with /', () => {
    clearPublicEnv();
    process.env.NEXT_PUBLIC_API_URL = 'http://api.test';
    expect(getMediaUrl('/media/photo.jpg')).toBe('http://api.test/media/photo.jpg');
  });

  it('prepends base URL and / for path without leading slash', () => {
    clearPublicEnv();
    process.env.NEXT_PUBLIC_API_URL = 'http://api.test';
    expect(getMediaUrl('media/photo.jpg')).toBe('http://api.test/media/photo.jpg');
  });

  it('uses localhost:8000 when NEXT_PUBLIC_API_URL is not set', () => {
    clearPublicEnv();
    expect(getMediaUrl('/media/x.png')).toBe('http://localhost:8000/media/x.png');
  });

  it('keeps relative /media when site origin prefers same-origin media', () => {
    clearPublicEnv();
    process.env.NEXT_PUBLIC_SITE_URL = 'http://localhost:3000';
    process.env.NEXT_PUBLIC_API_URL = 'http://localhost:8000';
    expect(getMediaUrl('/media/x.png')).toBe('/media/x.png');
  });
});

describe('encodeMediaPathSegments', () => {
  it('encodes raw cyrillic filename once', () => {
    expect(encodeMediaPathSegments('/media/managers/2026/12/Багаев_Артур.jpeg')).toBe(
      '/media/managers/2026/12/%D0%91%D0%B0%D0%B3%D0%B0%D0%B5%D0%B2_%D0%90%D1%80%D1%82%D1%83%D1%80.jpeg'
    );
  });

  it('does not double-encode already encoded segments', () => {
    const once =
      '/media/managers/2026/12/%D0%91%D0%B0%D0%B3%D0%B0%D0%B5%D0%B2_%D0%90%D1%80%D1%82%D1%83%D1%80.jpeg';
    expect(encodeMediaPathSegments(once)).toBe(once);
    expect(encodeMediaPathSegments(once)).not.toContain('%25');
  });
});

describe('resolvePublicMediaSrc', () => {
  it('returns empty for blank', () => {
    expect(resolvePublicMediaSrc(null)).toBe('');
    expect(resolvePublicMediaSrc('')).toBe('');
  });
});
