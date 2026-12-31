# Super Admin page guidance

Follow the repository-root `AGENTS.md`. For Super Admin visual work, consult
`frontend/src/design-system/super-admin/SUPER_ADMIN_DESIGN_SYSTEM.md` and reuse
the existing admin page and status components and semantic `--admin-*` tokens.
Several files in this directory also serve other workspaces: scope visual
changes to the Super Admin shell and preserve their other-role behaviour.
Presentation-only tasks must not change data contracts, permissions, handlers,
calculations or certificate output. Keep accessible controls and all existing
loading, empty and error states.
