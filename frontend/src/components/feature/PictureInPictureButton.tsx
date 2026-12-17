import { useEffect, useState } from 'react';

export function PictureInPictureButton({ getVideo }: { getVideo: () => HTMLVideoElement | null }) {
  const [active, setActive] = useState(false);
  const [error, setError] = useState('');
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  useEffect(() => { setVideo(getVideo()); }, [getVideo]);
  useEffect(() => {
    if (!video) return;
    const enter = () => setActive(true);
    const leave = () => setActive(false);
    video.addEventListener('enterpictureinpicture', enter);
    video.addEventListener('leavepictureinpicture', leave);
    return () => {
      video.removeEventListener('enterpictureinpicture', enter);
      video.removeEventListener('leavepictureinpicture', leave);
    };
  }, [video]);
  if (!document.pictureInPictureEnabled || !video || typeof video.requestPictureInPicture !== 'function') return null;
  const toggle = async () => {
    setError('');
    try {
      if (document.pictureInPictureElement === video) await document.exitPictureInPicture();
      else await video.requestPictureInPicture();
    } catch {
      setError('Picture-in-Picture could not be opened. Try playing the video first.');
    }
  };
  return <div className="mt-2">
    <button type="button" aria-pressed={active} onClick={() => void toggle()} className="rounded-lg border border-primary-200 px-3 py-2 text-xs font-semibold text-primary-700 hover:bg-primary-50">
      {active ? 'Close Picture-in-Picture' : 'Picture-in-Picture'}
    </button>
    {error && <p role="alert" className="mt-2 text-sm text-rose-800">{error}</p>}
  </div>;
}
