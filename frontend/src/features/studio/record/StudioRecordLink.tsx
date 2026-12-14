import { Link } from 'react-router-dom';
import { studioBasePath } from '../learning/model';

export function StudioRecordLink() {
  return <Link className="inline-block rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-accent-surface)] px-4 py-2 text-sm font-semibold" to={`${studioBasePath()}/learning-record`}>View Learning Record</Link>;
}

