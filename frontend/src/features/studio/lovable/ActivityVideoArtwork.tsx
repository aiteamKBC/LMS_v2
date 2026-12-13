import { useState } from 'react';
import { parseVideoUrl } from '@/components/feature/VideoPlayer';
import { VideoThumb } from './Art';

/** Load an available provider thumbnail, never a video/player during card rendering. */
export function ActivityVideoArtwork({ id, source }: { id: string; source?: string | null }) {
  const video = source ? parseVideoUrl(source) : null;
  const [failedSource, setFailedSource] = useState('');
  const thumbnail = video?.youTubeId ? `https://i.ytimg.com/vi/${encodeURIComponent(video.youTubeId)}/hqdefault.jpg` : '';
  return <>
    <VideoThumb seed={id} className="absolute inset-0 h-full w-full transition duration-700 group-hover:scale-[1.05]" />
    {thumbnail && thumbnail !== failedSource && <img src={thumbnail} alt="" loading="lazy" decoding="async"
      className="absolute inset-0 h-full w-full object-cover transition duration-700 group-hover:scale-[1.05]"
      onError={() => setFailedSource(thumbnail)} />}
  </>;
}
