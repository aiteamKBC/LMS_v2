import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { overviewGuideContent, pointResourceTitle } from './presentation';
import { PointActivityCard } from './PointActivityCard';
import type { PointActivity } from './workspace';

const item = (type: string, title = `${type} · Authored topic`): PointActivity => ({ id: 'A1', title, type, isQuiz: type === 'quiz', status: 'not-started', expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true });
afterEach(cleanup);
describe('Point presentation without canonical changes', () => {
  it('removes only exact duplicate authorised video links and preserves unique resources and prose', () => {
    const source = '<p>Unique guidance.</p><ul><li><a href="https://example.invalid/video">Video</a></li><li><a href="/book.pdf">Book</a></li></ul><p>Remember <a href="https://example.invalid/video">this video</a> before your quiz.</p><a href="https://example.invalid/video?other=1">Different resource</a>';
    const result = overviewGuideContent(source, ['https://example.invalid/video']);
    expect(result).not.toContain('href="https://example.invalid/video"');
    expect(result).toContain('href="/book.pdf"'); expect(result).toContain('Unique guidance.');
    expect(result).toContain('Remember this video before your quiz.');
    expect(result).toContain('video?other=1'); expect(source).toContain('href="https://example.invalid/video"');
  });
  it('retains an unauthorised or unavailable duplicate rather than hiding its only access', () => {
    expect(overviewGuideContent('<a href="/video">Unique access</a>', [])).toContain('href="/video"');
  });
  it('shortens display labels without changing stored titles', () => {
    const resource = item('podcast', 'Podcast · Narrated Section of the Book - Decision-focused reviews - Evidence cadence');
    expect(pointResourceTitle(resource, 'Decision-focused reviews')).toBe('Evidence cadence');
    expect(resource.title).toContain('Narrated Section of the Book');
    expect(pointResourceTitle(item('reading', 'Reading · Decision-focused reviews - PRAM reading'), 'Decision-focused reviews')).toBe('PRAM reading');
    expect(pointResourceTitle(item('video', 'Video · Riskier choices'), 'Risk')).toBe('Riskier choices');
    expect(pointResourceTitle(item('quiz', 'Quiz - Decision-focused reviews'))).toBe('Decision-focused reviews');
    expect(pointResourceTitle(item('quiz', 'Quiz · Quiz - Decision-focused reviews'))).toBe('Decision-focused reviews');
    expect(pointResourceTitle(item('video', 'Video-based learning'))).toBe('Video-based learning');
  });
  it.each([['video', 'Watch Video'], ['podcast', 'Listen'], ['quiz', 'Start Quiz'], ['reflection', 'Start Reflection']])('renders the %s action with the same component route', (type, action) => {
    render(<MemoryRouter><PointActivityCard activity={item(type)} topic="" href="/point?tab=activities&resource=A1" /></MemoryRouter>);
    expect(screen.getByRole('link', { name: action })).toHaveAttribute('href', '/point?tab=activities&resource=A1');
    expect(screen.getByRole('heading')).toHaveTextContent('Authored topic');
  });
  it('uses a calm placeholder when the canonical projection supplies no thumbnail', () => {
    const view = render(<MemoryRouter><PointActivityCard activity={item('video')} topic="" href="/point" /></MemoryRouter>);
    expect(view.container.querySelector('img')).toBeNull();
    expect(screen.getByRole('link', { name: 'Watch Video' })).toBeVisible();
  });
  it('keeps keyboard focus on the native action when progress refreshes', () => {
    const view = render(<MemoryRouter><PointActivityCard activity={item('podcast')} topic="" href="/point" /></MemoryRouter>);
    const action = screen.getByRole('link', { name: 'Listen' });
    action.focus();
    view.rerender(<MemoryRouter><PointActivityCard activity={{ ...item('podcast'), status: 'in-progress' }} topic="" href="/point" /></MemoryRouter>);
    expect(screen.getByRole('link', { name: 'Listen' })).toBe(action);
    expect(action).toHaveFocus();
  });
});
