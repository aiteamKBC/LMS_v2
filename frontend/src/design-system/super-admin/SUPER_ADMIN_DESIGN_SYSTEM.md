# Super Admin Classic design system

This is the visual layer for the Super Admin workspace. The approved reference
is the Classic illustrated-banner variant of the supplied
KBC design. The application remains the source of its routes, permissions,
data, loading states and actions.

## Scope and files

- `tokens.css` defines semantic `--admin-*` tokens on the Super Admin shell.
- `classic.css` applies Classic banners and reusable page treatments; the existing sidebar and header retain their workspace styles.
- `assets/` contains the supplied illustration, KBC logo asset, local DM Sans fonts
  and the font licence.
- `pages/admin/_shared/AdminPage.tsx` supplies the existing page frame, data
  panel, status badge, source note and pager. Reuse those components rather
  than adding a second set for the same behaviour.
- Page-specific styles remain with their page, for example the directory,
  permission matrix, certificate tabs and personal-learning CSS modules.

The scope selector requires both the admin shell appearance and its admin
sidebar. This avoids applying the new theme to another workspace that an
administrator happens to be viewing. Dark-theme colours retain existing
workspace behaviour; the Classic light colours are applied in light mode.

## Tokens and typography

Change the semantic values in `tokens.css`, not individual page colours. The
primary token is `--admin-primary`; its hover, pressed, soft and dark variants
have separate names. The palette also defines canvas and surface, text and
border, focus, success, warning, danger, info and chart colours. Use a text or
icon label as well as colour to communicate a status.

The supplied DM Sans regular and bold files are registered locally as
`KBC Admin DM Sans`. The scale includes page title `2rem`, value `1.875rem`,
section title `1.125rem`, body `1rem`, controls `0.875rem`, metadata
`0.8125rem` and small text `0.75rem`. Headings scale down for small screens.
Certificate artwork and export content retain their own typography.

Spacing tokens use a 4px grid from `--admin-space-1` through
`--admin-space-10`. The default card radius is `1rem`, control radius
`.625rem`, pill radius `999px`, and default control height `2.75rem`. The
page padding is responsive. `--admin-shadow`, `--admin-overlay-shadow`,
`--admin-focus` and `--admin-motion` supply elevation, focus and motion values.
The motion token becomes zero for people who request reduced motion; any
page-specific animation must also respect that preference.

## Building a page

1. Use the existing `AdminPage` for ordinary admin console pages, or the
   existing `WorkspaceShell` and `WorkspaceHeroBanner` where the page already
   has a specialised layout. Preserve its route and role configuration.
2. Use the existing `DataPanel`, `StatusBadge`, `SourceNote` and `Pager` where
   their semantics fit. Keep the existing page-specific forms, dialogs, tables
   and data consumers when they carry behaviour not supplied by those helpers.
3. For a new treatment, use a CSS module or a selector confined to the admin
   shell and consume the semantic `--admin-*` tokens. Shared components may be
   used by other roles: do not alter their other-workspace presentation.
4. Keep table overflow inside the table region, maintain visible keyboard
   focus and labels, and check desktop, tablet, mobile and zoomed layouts.
   Never hide controls or meaningful values to match a prototype.
5. Do not place demonstration data, prototype scripts or preview controls in
   the application. Do not change API contracts, identity, permissions,
   calculations or event handlers as part of a presentation-only task.

For example, a page-specific card can use:

```css
.card {
  padding: var(--admin-space-6);
  border: 1px solid var(--admin-border-light);
  border-radius: var(--admin-card-radius);
  background: var(--admin-surface);
  box-shadow: var(--admin-shadow);
}
```

Apply such rules only inside the Super Admin scope. In dark mode, preserve an
appropriate dark surface and readable contrast rather than applying the light
palette unconditionally. For additional pages or components, check the real
screen and its loading, empty, error and keyboard states before considering a
visual treatment complete.
