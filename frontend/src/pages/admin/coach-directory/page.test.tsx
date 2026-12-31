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
    { id: 2, version: 1, name: 'Another Coach', slug: 'another', links: original.emptyLinks() },
  ] }) };
});

afterEach(cleanup);

describe('Super Admin coach directory', () => {
  it('staggers the cards in order and keeps search and booking links available', async () => {
    const { container } = render(<MemoryRouter><CoachDirectoryPage /></MemoryRouter>);
    const fluid = container.querySelector('.super-admin-background-fluid');
    expect(fluid?.querySelector('canvas')).toBeInTheDocument();
    expect(fluid).toContainElement(screen.getByRole('main'));
    const first = (await screen.findByRole('heading', { name: 'Example Coach' })).closest('article');
    const second = screen.getByRole('heading', { name: 'Another Coach' }).closest('article');
    expect(first).toHaveStyle({ animationDelay: '0ms' });
    expect(second).toHaveStyle({ animationDelay: '45ms' });
    fireEvent.change(screen.getByRole('textbox', { name: 'Search coaches' }), { target: { value: 'Another' } });
    expect(screen.queryByRole('heading', { name: 'Example Coach' })).not.toBeInTheDocument();
    expect(within(second!).getByRole('link', { name: 'Open booking page' })).toHaveAttribute('href', '/coach-booking/another');
  });
});

describe('Super Admin curriculum layout', () => {
  it('keeps the Add coach action available', async () => {
    render(<MemoryRouter><CoachDirectoryPage /></MemoryRouter>);
    await screen.findByRole('heading', { name: 'Example Coach' });
    fireEvent.click(screen.getByRole('button', { name: 'Add coach' }));
    expect(screen.getByRole('form', { name: 'Coach editor' })).toBeVisible();
  });

  it('starts with cards and offers the same list actions as Curriculum', async () => {
    render(<MemoryRouter><CoachDirectoryPage /></MemoryRouter>);
    await screen.findByRole('heading', { name: 'Example Coach' });
    expect(screen.getByRole('button', { name: 'Cards' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'List' }));
    expect(screen.getByRole('link', { name: 'Open booking page for Example Coach (opens in a new tab)' })).toHaveAttribute('href', '/coach-booking/example');
    fireEvent.click(screen.getByRole('button', { name: 'More actions for Example Coach' }));
    const menu = screen.getByRole('group', { name: 'Actions for Example Coach' });
    expect(within(menu).getByRole('button', { name: 'Copy page link' })).toBeVisible();
    expect(within(menu).getByRole('button', { name: 'Remove' })).toBeVisible();
    fireEvent.click(within(menu).getByRole('button', { name: 'Edit' }));
    expect(screen.getByRole('form', { name: 'Coach editor' })).toBeVisible();
  });
});

describe('Curriculum coach directory list', () => {
  it('links the row to the public page and keeps actions separate', async () => {
    const { container } = render(<MemoryRouter><CoachDirectoryPage workspaceRole="curriculum" /></MemoryRouter>);
    expect(container.querySelector('.super-admin-background-fluid canvas')).not.toBeInTheDocument();
    await screen.findByRole('heading', { name: 'Example Coach' });
    expect(within(screen.getByRole('heading', { name: 'Example Coach' }).closest('article')!).getByRole('link', { name: 'Open booking page' })).toHaveAttribute('href', '/coach-booking/example');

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
