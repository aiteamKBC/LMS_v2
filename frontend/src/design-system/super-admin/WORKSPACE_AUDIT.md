# Super Admin workspace inventory

This inventory records where the current application obtains each screen and
its data. The supplied Classic preview was inspected as a visual reference;
its sample records, preview actions and JavaScript are not application data.
The existing route guards, server permission checks and page-specific action
conditions remain authoritative. The inventory is not a security audit.

| Page and route | Application entry and data | Existing actions and presentation notes |
| --- | --- | --- |
| Dashboard `/workspace/admin` | `pages/workspace/admin/page.tsx`; `api/platformAdmin` overview, audit and system reads | Metric and role links, alert disclosure/dismiss/restore, event disclosure and invitation resend. Uses `WorkspaceShell`, `WorkspaceHeroBanner`, `admin-workspace.css` and the Classic layer. |
| Coach directory `/admin/coach_directory` | `pages/admin/coach-directory/page.tsx`; `api/coachBookingDirectory` | Search, public links, copy, add, edit and remove. The page component and base CSS are also used by enrolment and curriculum; Classic additions are scoped to the admin shell. |
| Accounts `/admin/users` | `pages/admin/users/page.tsx`; `api/platformAdmin`, `api/staffUsers`, `api/curriculum` | Filters, paging, account actions, record details and access panels. Uses `AdminPage`, `DataPanel`, `Pager` and `StatusBadge`. |
| Roles `/admin/roles` | `pages/admin/roles/page.tsx`; `api/platformAdmin.fetchRoles` | Read-only role cards, permission lists and links to accounts. |
| Permissions `/admin/permissions` | `pages/admin/permissions/page.tsx`; `api/platformAdmin.fetchRoles`; `permissions.module.css` | Read-only matrix with horizontally scrollable region and sticky first column. No permission editor. |
| Access logs `/admin/access-logs` | `pages/admin/access-logs/page.tsx`; `api/platformAdmin.fetchAuditLog` | Search, event/outcome/date filters, paging, event details and eligible invitation resend. |
| Audit trail `/admin/audit-trail` | `pages/admin/audit-trail/page.tsx`; shared `features/audit-trail/AuditTrailView`, curriculum activity and audit clients | Workspace, change and people views, filters and detail navigation. Shared with other workspaces. |
| Documents `/admin/documents` | `pages/admin/documents/page.tsx`; `api/platformAdmin.fetchAdminDocuments` | Search, type/signature filters, paging and existing document links. |
| Evidence `/admin/evidence` | `pages/admin/evidence/page.tsx`; `api/adminEvidence` | Search and filters, learner details, selection, document preview and report forms. Existing readiness and selection rules remain in the application. |
| Certificates `/workspace/admin/certificates` | `pages/admin/certificates/page.tsx`, `IssuedCertificates.tsx`; `api/platformAdmin`; `certificateTabs.module.css` | Builder and issued tabs, existing preview, save/publish and issued-record actions. `CertificateDocument` and export output are not restyled by the Classic page layer. `/admin/certificates` redirects here. |
| Email delivery `/admin/notifications` | `pages/admin/notifications/page.tsx`; `api/platformAdmin.fetchEmailLog` | Filters, paging and eligible acknowledgement/resend actions. |
| Announcements `/admin/announcements` | `pages/admin/announcements/page.tsx`; `api/platformAdmin` | Existing form, colour/date controls, preview, save/edit and confirmation flows. |
| System status `/admin/system` | `pages/admin/system/page.tsx`; overview and system reads | Displays configuration status and volumes; it is not a live service health check. |
| Platform report `/admin/platform-report` | `pages/admin/platform-report/page.tsx`; overview and drill reads | Existing sections, drill-down and CSV export. |
| My Courses `/my-courses` | `pages/personal-learning/page.tsx`; `lib/personalLearning`; `courses.module.css` | Personal learning progress and navigation. Classic additions are scoped to the admin shell; progress and enrolment logic are unchanged by the visual layer. |

Additional existing routes include the audit-person detail, evidence-learner
detail and the admin employer overview. The preview does not define every
detail state, so existing controls and content must remain available. External
tools and cross-workspace destinations retain their existing routes.

## Shared presentation and review boundaries

Most ordinary admin pages use `AdminPage` and `WorkspaceHeroBanner`. Their
tables and filters retain their original markup and data sources; the Classic
layer adds scoped surfaces, control sizing and table rhythm. The dashboard,
directory, role cards, permissions matrix, certificate tabs and personal
learning also have targeted visual rules. Modals, populated tables, file
actions and narrower viewports require their own functional and visual checks;
an empty mock response or a successful build is not evidence that every state
matches the reference or that every action works.
