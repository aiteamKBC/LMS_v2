// Decorative images belong to the Super Admin workspace, not the underlying
// pages when those pages are shared with other roles.
const banners: ReadonlyArray<readonly [string, string]> = [
  ['/workspace/admin/certificates', 'certificates'],
  ['/workspace/admin/employers', 'employers'],
  ['/admin/coach_directory', 'coach-directory'],
  ['/admin/platform-report', 'platform-report'],
  ['/admin/access-logs', 'access-logs'],
  ['/admin/audit-trail', 'audit-trail'],
  ['/admin/announcements', 'announcements'],
  ['/admin/notifications', 'notifications'],
  ['/admin/permissions', 'permissions'],
  ['/admin/documents', 'documents'],
  ['/admin/evidence', 'evidence'],
  ['/admin/system', 'system'],
  ['/admin/users', 'permissions'],
  ['/admin/roles', 'permissions'],
];

export function adminBannerImage(pathname: string): string | undefined {
  if (pathname === '/workspace/admin' || pathname === '/workspace/admin/') {
    return 'url("/assets/admin-banners/documents.png")';
  }
  const match = banners.find(([path]) => pathname === path || pathname.startsWith(`${path}/`));
  return match ? `url("/assets/admin-banners/${match[1]}.png")` : undefined;
}
