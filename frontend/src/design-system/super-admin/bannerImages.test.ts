import { describe, expect, it } from 'vitest';
import { adminBannerImage } from './bannerImages';

describe('Super Admin banner artwork', () => {
  it('selects people-free artwork and keeps detail pages in their section', () => {
    expect(adminBannerImage('/admin/users')).toContain('/permissions.png');
    expect(adminBannerImage('/admin/roles')).toContain('/permissions.png');
    expect(adminBannerImage('/admin/evidence/123')).toContain('/evidence.png');
    expect(adminBannerImage('/admin/audit-trail/people/example')).toContain('/audit-trail.png');
    expect(adminBannerImage('/workspace/admin/certificates')).toContain('/certificates.png');
    expect(adminBannerImage('/workspace/admin')).toContain('/documents.png');
  });

  it('does not assign a dashboard image to other routes', () => {
    expect(adminBannerImage('/workspace/admin/unknown')).toBeUndefined();
    expect(adminBannerImage('/admin/users-other')).toBeUndefined();
    expect(adminBannerImage('/workspace/learner')).toBeUndefined();
  });
});
