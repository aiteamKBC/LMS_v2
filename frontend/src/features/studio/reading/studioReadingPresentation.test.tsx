import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { AccessibleReadingMaterial } from '@/pages/learner/video-watch/page';
import type { JourneyComponent } from '@/utils/learnerJourney';

const component: JourneyComponent = { componentId: 'SYNTHETIC', title: 'Reading', expectedOtjh: 0, type: 'reading', resourceUrl: '/document.png', contentHtml: '<p>Unique authored guidance.</p><a href="https://example.invalid/resource">Original resource</a>' };
afterEach(cleanup);
it('places the document first in Studio while retaining original guidance and links in a closed disclosure', () => {
  const view = render(<AccessibleReadingMaterial component={component} title="Reading" showToolbar={false} supplementaryText />);
  const details = view.container.querySelector('details')!;
  expect(details).not.toHaveAttribute('open');
  expect(details).toHaveTextContent('Unique authored guidance.');
  expect(details.querySelector('a')).toHaveAttribute('href', 'https://example.invalid/resource');
  expect(view.container.querySelector('img')!.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
it('keeps Tab View guidance visible without opting into Studio presentation', () => {
  render(<AccessibleReadingMaterial component={component} title="Reading" showToolbar={false} />);
  expect(screen.getByText('Unique authored guidance.')).toBeVisible();
  expect(screen.queryByText('Reading guide and original links')).toBeNull();
});
it('keeps text-only Section Guides visible in Studio', () => {
  render(<AccessibleReadingMaterial component={{ ...component, resourceUrl: undefined }} title="Guide" showToolbar={false} supplementaryText />);
  expect(screen.getByText('Unique authored guidance.')).toBeVisible();
});
