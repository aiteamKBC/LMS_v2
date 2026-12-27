import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import CoachDirectoryPage from './page';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('@/api/coachBookingDirectory', async importOriginal => {
  const original = await importOriginal<typeof import('@/api/coachBookingDirectory')>();
  return { ...original, listCoaches: vi.fn().mockResolvedValue({ coaches: [
    { id: 1, version: 1, name: 'Example Coach', slug: 'example', links: original.emptyLinks() },
  ] }) };
});

afterEach(cleanup);

describe('Curriculum coach directory list', () => {
  it('links the row to the public page and keeps actions separate', async () => {
    render(<MemoryRouter><CoachDirectoryPage workspaceRole="curriculum" /></MemoryRouter>);
    await screen.findByRole('heading', { name: 'Example Coach' });
    expect(screen.getByRole('link', { name: 'Open booking page' })).toHaveAttribute('href', '/coach-booking/example');

    fireEvent.click(screen.getByRole('button', { name: 'List' }));
    const link = screen.getByRole('link', { name: 'Open booking page for Example Coach (opens in a new tab)' });
    expect(link).toHaveAttribute('href', '/coach-booking/example');
    expect(link).toHaveAttribute('target', '_blank');
    fireEvent.click(screen.getByRole('button', { name: 'More actions for Example Coach' }));
    const menu = screen.getByRole('group', { name: 'Actions for Example Coach' });
    expect(within(menu).getByRole('button', { name: 'Copy page link' })).toBeVisible();
    expect(within(menu).getByRole('button', { name: 'Remove' })).toBeVisible();
    fireEvent.click(within(menu).getByRole('button', { name: 'Edit' }));
    expect(screen.getByRole('form', { name: 'Coach editor' })).toBeVisible();
  });
});
