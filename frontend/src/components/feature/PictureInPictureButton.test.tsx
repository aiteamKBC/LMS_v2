import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PictureInPictureButton } from './PictureInPictureButton';

afterEach(() => { delete (document as Document & { pictureInPictureEnabled?: boolean }).pictureInPictureEnabled; vi.unstubAllGlobals(); });

describe('PictureInPictureButton', () => {
  it('opens the existing video and reflects browser PiP events', async () => {
    const video = document.createElement('video');
    const request = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(document, 'pictureInPictureEnabled', { configurable: true, value: true });
    Object.defineProperty(video, 'requestPictureInPicture', { value: request });
    render(<PictureInPictureButton getVideo={() => video} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Picture-in-Picture' }));
    expect(request).toHaveBeenCalledOnce();
    fireEvent(video, new Event('enterpictureinpicture'));
    expect(screen.getByRole('button', { name: 'Close Picture-in-Picture' }).getAttribute('aria-pressed')).toBe('true');
    fireEvent(video, new Event('leavepictureinpicture'));
    expect(screen.getByRole('button', { name: 'Picture-in-Picture' }).getAttribute('aria-pressed')).toBe('false');
  });

  it('shows a useful error if the browser rejects the request', async () => {
    const video = document.createElement('video');
    Object.defineProperty(document, 'pictureInPictureEnabled', { configurable: true, value: true });
    Object.defineProperty(video, 'requestPictureInPicture', { value: vi.fn().mockRejectedValue(new Error('not ready')) });
    render(<PictureInPictureButton getVideo={() => video} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Picture-in-Picture' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('could not be opened'));
  });

  it('does not offer PiP when the browser does not support it', () => {
    Object.defineProperty(document, 'pictureInPictureEnabled', { configurable: true, value: false });
    const video = document.createElement('video');
    render(<PictureInPictureButton getVideo={() => video} />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});
