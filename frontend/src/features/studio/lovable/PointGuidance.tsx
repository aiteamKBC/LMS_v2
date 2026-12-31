import type { Point } from './model';
import { StudioGuidance } from './StudioGuidance';

export function PointGuidance({ point }: { point: Point }) {
  return <StudioGuidance ids={(point.group.guidance ?? []).map(guide => guide.id)} title={point.title} />;
}