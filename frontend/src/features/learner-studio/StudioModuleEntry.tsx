import { useParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { PersonalLearningEntry } from '@/components/feature/PersonalLearningEntry';
import { STUDIO_PREVIEW_ENABLED } from './studioModel';

const noop = () => undefined;
/** A signed-in admin opens the real published module, with the existing preview policy. */
export default function StudioModuleEntry() {
  const { moduleId } = useParams<{ moduleId: string }>();
  const { auth } = useAuth();
  if (!STUDIO_PREVIEW_ENABLED || auth.account?.role !== 'admin' || !moduleId) return <main className="p-8"><h1>Studio module preview unavailable</h1><p>Open your assigned weekly plan, or use the existing curriculum preview with an authorised account.</p></main>;
  return <PersonalLearningEntry moduleId={moduleId} title="Studio module preview" unsaved={false} onClose={noop} />;
}
