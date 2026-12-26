import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { TutorCoverChoice } from '../moduleForm';

afterEach(cleanup);

it('keeps existing cover, allows replacement and locks the choice during the save', () => {
  const onChange = vi.fn();
  const { rerender } = render(<TutorCoverChoice previous="Example Tutor" keep disabled={false} onChange={onChange} />);
  const keep = screen.getByRole('checkbox', { name: /keep example tutor as cover/i });
  expect(keep).toBeChecked();
  fireEvent.click(keep);
  expect(onChange).toHaveBeenCalledWith(false);
  rerender(<TutorCoverChoice previous="Example Tutor" keep={false} disabled onChange={onChange} />);
  expect(keep).toBeDisabled();
  expect(keep).not.toBeChecked();
});

it.each(['', 'Unassigned'])('omits removal for an empty assignment "%s"', previous => {
  render(<TutorCoverChoice previous={previous} keep disabled={false} onChange={vi.fn()} />);
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.getByText(/no invitations will be sent/i)).toBeInTheDocument();
});
