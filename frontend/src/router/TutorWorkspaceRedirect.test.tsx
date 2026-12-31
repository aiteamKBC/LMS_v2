import { render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { TutorWorkspaceRedirect } from './TutorWorkspaceRedirect';

it('opens the external tutor dashboard without an intermediate page', () => {
  const redirect = vi.fn();
  const { container } = render(<TutorWorkspaceRedirect redirect={redirect} />);

  expect(redirect).toHaveBeenCalledWith('https://tutordashboard.kentbusinesscollege.net/');
  expect(container).toBeEmptyDOMElement();
});
