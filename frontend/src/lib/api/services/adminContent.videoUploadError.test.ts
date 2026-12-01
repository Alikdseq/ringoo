import { describe, expect, it } from 'vitest';
import { getVideoReviewUploadErrorMessage } from './adminContent.service';

describe('getVideoReviewUploadErrorMessage', () => {
  it('maps timeout', () => {
    expect(getVideoReviewUploadErrorMessage({ code: 'ECONNABORTED', message: 'timeout' })).toMatch(
      /время ожидания/i
    );
  });

  it('maps network without response', () => {
    expect(getVideoReviewUploadErrorMessage({ message: 'Network Error' })).toMatch(/сетевая/i);
  });

  it('maps 401/403/413', () => {
    expect(getVideoReviewUploadErrorMessage({ response: { status: 401 } })).toMatch(/сессия/i);
    expect(getVideoReviewUploadErrorMessage({ response: { status: 403 } })).toMatch(/прав/i);
    expect(getVideoReviewUploadErrorMessage({ response: { status: 413 } })).toMatch(/большой/i);
  });

  it('maps backend validation messages', () => {
    expect(
      getVideoReviewUploadErrorMessage({
        response: {
          status: 400,
          data: { video: ['Допустимы только видеофайлы: .mp4, .webm, .mov.'] },
        },
      })
    ).toMatch(/видеофайл|\.mp4/i);
  });
});
