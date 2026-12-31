import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AdminPage } from './AdminPage';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }));
vi.mock('@/components/feature/WorkspaceHeroBanner', () => ({ WorkspaceHeroBanner: () => <header>Page heading</header> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { displayName: 'Example' } } }) }));

afterEach(cleanup);

it.each(['admin', 'curriculum', 'compliance'] as const)('scopes the fluid background to the admin workspace: %s', role => {
  const { container } = render(<AdminPage workspaceRole={role} title="Title" subtitle="Subtitle" icon="" heroTitle="Title" heroBlurb="Description"><button>Action</button></AdminPage>);
  expect(Boolean(container.querySelector('.super-admin-background-fluid canvas'))).toBe(role === 'admin');
  expect(screen.getByRole('button', { name: 'Action' })).toBeEnabled();
});
