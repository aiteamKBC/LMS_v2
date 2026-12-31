import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { ResponseContent } from './ResponseContent';
import { isResponseBlock } from './responseTypes';
afterEach(cleanup);

it('renders verified progress and preserves unavailable values rather than implying zero', () => {
  const { rerender } = render(<ResponseContent content="legacy" blocks={[{ kind: 'progress', title: 'Programme progress', completed: 3, total: 8, percent: 37.5 }]} />);
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '37.5');
  expect(screen.getByText('3 of 8 activities')).toBeInTheDocument();
  rerender(<ResponseContent content="legacy" blocks={[{ kind: 'progress', title: 'Programme progress', completed: null, total: null, percent: null }]} />);
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  expect(screen.getByText('Unavailable of Unavailable activities')).toBeInTheDocument();
});

it('renders Markdown as safe React text without creating model-authored navigation or fetching images', () => {
  const { container } = render(<ResponseContent content={'## Planning\n**Start clearly**\n1. Define the goal\n2. Check evidence\n\n| Option | Benefit |\n| --- | --- |\n| A | Focus |\n\n<img src="https://invalid.test/x" onerror="alert(1)">\n[link](javascript:alert(1))'} />);
  expect(screen.getByRole('heading', { name: 'Planning' })).toBeInTheDocument();
  expect(container.querySelector('strong')).toHaveTextContent('Start clearly');
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(screen.getByRole('table')).toHaveTextContent('Focus');
  expect(container.querySelector('img, script, a')).toBeNull();
});

it('keeps identical assignment titles separate by canonical ID and verified module context', () => {
  const { container } = render(<ResponseContent content="" blocks={[{ kind: 'items', variant: 'assignment', title: 'Monthly Submission', items: [
    { id: 'A1', title: 'Reflection', context: 'Planning', status: 'Draft saved' },
    { id: 'A2', title: 'Reflection', context: 'Marketing', status: 'Submitted for review' },
  ] }]} />);
  expect(screen.getAllByText('Reflection')).toHaveLength(2);
  expect(container.querySelector('[data-response-id="A2"]')).toHaveTextContent('Marketing');
});

it('does not put simple answers in extra cards', () => {
  const { container } = render(<ResponseContent content="You can ask about your selected week." />);
  expect(container.querySelector('section')).toBeNull();
});

it('rejects unsafe block shapes and does not accept strings or nonfinite values as verified statistics', () => {
  const progress = { kind: 'progress', title: 'Progress', completed: 1, total: 3, percent: 33 };
  expect(isResponseBlock(progress)).toBe(true);
  for (const payload of [{ ...progress, percent: '33' }, { ...progress, percent: Infinity }, { ...progress, url: '/admin' }, { kind: 'html', text: '<b>Hi</b>' }]) expect(isResponseBlock(payload)).toBe(false);
});
