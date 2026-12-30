import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import QualityHub from './page';
import { useAuth } from '@/hooks/useAuth';
import { mayAccessRoute } from '@/lib/routeAccess';
import { HUB_PAGES } from './location';
import { rubrics } from './previewData';

vi.mock('@/hooks/useAuth', () => ({ useAuth: vi.fn() }));
function mockAccount(role = 'admin', access = 'super-admin') {
  vi.mocked(useAuth).mockReturnValue({ isInitialized: true, auth: { isAuthenticated: true, account: { role, access, displayName: 'Sample Admin' } } } as ReturnType<typeof useAuth>);
}
function open(query = '') { return render(<MemoryRouter initialEntries={[`/workspace/quality-hub?${query}`]}><QualityHub preview /></MemoryRouter>); }
beforeEach(() => {
  mockAccount();
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
});
describe('Quality Hub UI access', () => {
  it.each(['learner', 'employer', 'staff'] as const)('denies a direct link for %s', role => {
    mockAccount(role, ''); open('mode=executive');
    expect(screen.getByRole('heading', { name: 'Super admin access required' })).toBeInTheDocument();
    expect(mayAccessRoute('/workspace/quality-hub', { role })).toBe(false);
  });
  it('keeps restricted advanced admin accounts out', () => {
    mockAccount('admin', 'advanced-admin'); open();
    expect(screen.getByRole('heading', { name: 'Super admin access required' })).toBeInTheDocument();
  });
  it('waits for the authenticated identity before showing sample records', () => {
    vi.mocked(useAuth).mockReturnValue({ isInitialized: false, auth: {} } as ReturnType<typeof useAuth>);
    open(); expect(screen.getByRole('status')).toHaveTextContent('Checking workspace access');
    expect(screen.queryByRole('navigation', { name: 'Quality workspace' })).not.toBeInTheDocument();
  });
  it('provides all three modes to the super admin with an explicit preview notice', () => {
    open(); const nav = screen.getByRole('navigation', { name: 'Quality workspace' });
    expect(within(nav).getAllByRole('link')).toHaveLength(3);
    expect(screen.getByText('UI preview')).toBeInTheDocument();
    expect(mayAccessRoute('/workspace/quality-hub', { role: 'admin', access: 'super-admin' })).toBe(true);
  });
});
describe('Quality Hub sample workflows', () => {
  it.each(Object.entries(HUB_PAGES).flatMap(([mode, pages]) => pages.map(page => [mode, page.id])))('renders %s / %s', (mode, page) => {
    open(`mode=${mode}&page=${page}`);
    expect(screen.getByRole('navigation', { name: 'Quality Hub pages' }).querySelector('[aria-current="page"]')).toBeTruthy();
    expect(screen.getAllByRole('heading', { level: 1 }).length).toBeGreaterThan(0);
  });
  it.each(['mode=team&page=calls', 'mode=manager&page=reports&tab=calls'])('filters calls to an empty result and restores them without inventing records in %s', route => {
    open(route);
    fireEvent.change(screen.getByLabelText('Employee'), { target: { value: 'Alex Morgan' } });
    fireEvent.click(screen.getByRole('button', { name: 'More filters' }));
    fireEvent.change(screen.getByLabelText('Telephone line'), { target: { value: 'Line 02' } });
    expect(screen.getByRole('heading', { name: 'No matching records' })).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    expect(screen.queryByRole('heading', { name: 'No matching records' })).not.toBeInTheDocument();
    expect(screen.getByText('32 calls')).toBeInTheDocument();
  });
  it('opens the correct MCM form, preserves a draft across detail tabs, and keeps saving disabled', () => {
    open('mode=team&page=iqa&sub=reports&record=sample-session-2&detail=human-review');
    const form = screen.getByRole('region', { name: rubrics.MCM.title });
    expect(within(form).getAllByRole('combobox')).toHaveLength(15);
    const first = rubrics.MCM.criteria[0];
    fireEvent.change(screen.getByLabelText(`Evidence and judgement for ${first.label}`), { target: { value: 'Sample review draft' } });
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Record details' })).getByRole('link', { name: 'Summary' }));
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Record details' })).getByRole('link', { name: 'Human review' }));
    expect(screen.getByLabelText(`Evidence and judgement for ${first.label}`)).toHaveValue('Sample review draft');
    expect(screen.getByRole('button', { name: 'Save & sign off · not connected' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Close record' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Session type')).toBeInTheDocument();
  });
  it('renders all 18 PR criteria and protects a signed review', () => {
    open('mode=team&page=iqa&sub=reports&record=sample-session-1&detail=human-review');
    const form = screen.getByRole('region', { name: rubrics.PR.title });
    expect(within(form).getAllByRole('combobox')).toHaveLength(18);
    within(form).getAllByRole('combobox').forEach(input => expect(input).toBeDisabled());
    within(form).getAllByRole('textbox').forEach(input => expect(input).toHaveAttribute('readonly'));
  });
  it('shows the teaching observation criteria separately from PR and MCM', () => {
    open('mode=manager&page=teaching&record=sample-teaching-1&detail=teaching-assessment');
    expect(within(screen.getByRole('dialog')).getAllByRole('combobox')).toHaveLength(11);
  });
});
