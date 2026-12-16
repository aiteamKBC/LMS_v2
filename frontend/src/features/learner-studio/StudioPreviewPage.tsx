import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { LearnerStudioWeek } from './LearnerStudioWeek';
import { StudioReadingRoom, type StudioNote, type StudioReadingPreferences } from './StudioReadingRoom';
import { sampleStudioWeek } from './sampleWeekModel';
import { usePreviewClock } from './usePreviewClock';

export default function StudioPreviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const clock = usePreviewClock();
  const [notes, setNotes] = useState<StudioNote[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [reflection, setReflection] = useState('');
  const [preferences, setPreferences] = useState<StudioReadingPreferences>({
    fontSize: 20, font: 'sans', text: 'ink', background: 'paper', lineHeight: 1.8,
    letterSpacing: 0, focus: false, voice: '', speed: 1,
  });
  const query = new URLSearchParams(location.search);
  const pointId = query.get('point') || 'p1';
  const documentKind = query.get('document') || 'core';
  const point = sampleStudioWeek.points.find(item => item.id === pointId);
  const reading = location.pathname.endsWith('/read');
  const go = (path: string) => { clock.pause(); navigate(path); window.scrollTo?.(0, 0); };
  const openReading = (id: string, kind = 'core') => go(`/learner/studio-preview/read?point=${encodeURIComponent(id)}&document=${kind}`);
  if (reading && (!point?.reading || !['core', 'extended'].includes(documentKind))) return <main className="mx-auto max-w-3xl p-8"><h1>Reading unavailable</h1><p>This point or document is not part of the preview.</p><Link to="/learner/studio-preview">Return to Week 1</Link></main>;
  if (reading) return <StudioReadingRoom key={`${pointId}:${documentKind}`} point={point!} points={sampleStudioWeek.points}
    documentKind={documentKind as 'core' | 'extended'} preferences={preferences} onPreferences={setPreferences}
    notes={notes} onNotes={setNotes} drafts={drafts} onDraft={(id, text) => setDrafts(previous => ({ ...previous, [id]: text }))}
    onBack={() => go('/learner/studio-preview')} onPoint={id => openReading(id, documentKind)}
    onDocument={kind => openReading(pointId, kind)} clock={clock} />;
  return <LearnerStudioWeek week={sampleStudioWeek} onRead={item => openReading(item.id)}
    reflectionDraft={reflection} onReflectionChange={setReflection}
    previewSeconds={Object.values(clock.seconds).reduce((sum, value) => sum + value, 0)} />;
}
