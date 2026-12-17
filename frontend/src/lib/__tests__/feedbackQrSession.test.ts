import { afterEach, expect, it, vi } from 'vitest';
import { flushActivity, recordPageView, resetActivity } from '@/lib/activityTrail';
import { installSessionExpiryHandler, resetSessionExpiryNotice } from '@/lib/sessionExpiry';

afterEach(() => {
  resetActivity();
  resetSessionExpiryNotice();
});

it('keeps public feedback QR opens out of authenticated audit requests', () => {
  const fetch = vi.spyOn(window, 'fetch').mockResolvedValue(new Response(null, { status: 204 }));
  try {
    recordPageView('/feedback/assigned/end_module');
    recordPageView('/feedback/assigned/post_progress_review_employer/?source=qr');
    flushActivity();
    expect(fetch).not.toHaveBeenCalled();

    recordPageView('/feedback/assigned/end_module/open');
    flushActivity();
    expect(fetch).toHaveBeenCalledOnce();
  } finally {
    fetch.mockRestore();
  }
});

it.each(['/engagement_api/feedback/public-qr/', '/engagement_api/feedback/public-qr/csrf/'])(
  'does not treat a refusal from %s as an expired LMS session',
  async (path) => {
    const unauthorized = new Response(null, { status: 401 });
    const fetch = vi.spyOn(window, 'fetch').mockResolvedValue(unauthorized);
    const onExpired = vi.fn();
    const uninstall = installSessionExpiryHandler(onExpired);
    try {
      expect(await window.fetch(path)).toBe(unauthorized);
      expect(onExpired).not.toHaveBeenCalled();

      await window.fetch('/curriculum_api/activity/record/');
      expect(onExpired).toHaveBeenCalledOnce();
    } finally {
      uninstall();
      fetch.mockRestore();
    }
  },
);
