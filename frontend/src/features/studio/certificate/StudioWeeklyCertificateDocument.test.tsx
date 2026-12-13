import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { StudioWeeklyCertificateDocument } from './StudioWeeklyCertificateDocument';
import { studioWeeklyCertificateDesign } from './studioWeeklyCertificateDesign';
import { weeklyCertificateTitle } from './weeklyCertificateModel';

afterEach(cleanup);
it.each([
  ['Risk Management · Week 13 — Week 11 | Monitoring risk', 'Week 11 | Monitoring risk'],
  ['Risk Management · Week 13 — Monitoring risk', 'Week 13 — Monitoring risk'],
  ['Week 11 | Monitoring risk', 'Week 11 | Monitoring risk'],
])('preserves the authored title without a duplicate schedule label: %s', (value, expected) => {
  expect(weeklyCertificateTitle(value)).toBe(expected);
});
it('renders canonical fields with the extracted artwork and the reference page ratio', async () => {
  const page = render(<StudioWeeklyCertificateDocument title="Existing title" bodyText="Existing body" learnerName="Synthetic Learner"
    programmeName="Risk · Week 13 — Week 11 | Monitoring risk" progressLabel="100%" awardedOn="December 13, 2026" certificateNumber="CANONICAL-EXAMPLE-42" />);
  const svg = screen.getByRole('img', { name: 'Certificate of Completion: Synthetic Learner, Week 11 | Monitoring risk' });
  await waitFor(() => expect(svg).toHaveAttribute('data-certificate-ready', 'true'));
  expect(svg).toHaveAttribute('viewBox', '0 0 2694 1908');
  expect(svg).toHaveStyle({ aspectRatio: '1123 / 794' });
  expect(svg.querySelector('image')).toHaveAttribute('href', '/assets/certificates/studio-weekly-reference.png');
  expect(svg).toHaveTextContent('Synthetic Learner');
  expect(svg).toHaveTextContent('December 13, 2026');
  expect(svg).toHaveTextContent('CANONICAL-EXAMPLE-42');
  expect(page.container.querySelector('[data-certificate-watermark]')).toBeNull();
  expect(studioWeeklyCertificateDesign.formatDate('2026-12-13T12:00:00Z')).toBe('December 13, 2026');
  expect(studioWeeklyCertificateDesign.formatDate(null)).toBe('Not recorded');
});
it('marks a local sample inside the exported document without creating award metadata', async () => {
  render(<StudioWeeklyCertificateDocument title="" bodyText="" learnerName="Sample Learner" programmeName="Week 11 | Risk"
    progressLabel="" awardedOn="Not issued" certificateNumber="NOT ISSUED" sample />);
  await waitFor(() => expect(screen.getByRole('img')).toHaveAttribute('data-certificate-ready', 'true'));
  expect(screen.getByText('SAMPLE — NOT VALID')).toBeVisible();
  expect(screen.getByText('Not issued')).toBeVisible();
  expect(screen.getByText('NOT ISSUED')).toBeVisible();
});
