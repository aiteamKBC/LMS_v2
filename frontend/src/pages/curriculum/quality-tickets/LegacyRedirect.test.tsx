import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { expect, it } from 'vitest';
import LegacyQualityTicketsRedirect from './LegacyRedirect';

function Destination() {
  const location = useLocation();
  return <p role="status">{location.pathname}{location.search}</p>;
}

it.each([
  ['/curriculum/quality/tickets?form=Progress+Review', '/curriculum/quality-demo?form=Progress+Review&view=tickets'],
  ['/curriculum/quality/tickets?review=review-1', '/curriculum/quality-demo?review=review-1&view=tickets'],
])('redirects old Quality ticket links and preserves selection', async (from, destination) => {
  render(<MemoryRouter initialEntries={[from]}><Routes>
    <Route path="/curriculum/quality/tickets" element={<LegacyQualityTicketsRedirect />} />
    <Route path="/curriculum/quality-demo" element={<Destination />} />
  </Routes></MemoryRouter>);

  expect(await screen.findByRole('status')).toHaveTextContent(destination);
});
