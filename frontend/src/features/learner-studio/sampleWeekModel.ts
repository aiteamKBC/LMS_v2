import sample from './sampleWeek.json';
import type { StudioDocument, StudioPoint, StudioWeek } from './studioModel';

const pointNames = ['From outputs to worthwhile change', 'Follow the investment promise', 'Put control into practice'];
type MediaItem = { activity: string; title: string; label: string; url: string };
const reference = sample as typeof sample & { media?: MediaItem[] };

/** Public reference content only. No learner identity, invented results or account state. */
export const sampleStudioWeek: StudioWeek = {
  title: reference.content.title,
  subtitle: 'The Transformation Studio · Foundations of Transformational Control',
  weekLabel: 'Week 1',
  intro: reference.content.intro,
  sourceUrl: reference.sourceUrl,
  introMedia: reference.media?.filter(item => item.activity === 'song' || item.activity === 'podcast'),
  points: pointNames.map((title, index): StudioPoint => {
    const id = `p${index + 1}` as keyof typeof reference.documents;
    return {
      id, title, subtitle: reference.content.sections.find(section => section.point === index + 1)?.standfirst || '',
      sections: reference.content.sections.filter(section => section.point === index + 1), activities: [],
      reading: reference.documents[id] as { core: StudioDocument; extended: StudioDocument },
      narration: reference.narration[id], media: reference.media?.filter(item => item.activity.startsWith(`${id}-`)),
    };
  }),
  ksbs: reference.content.ksbs,
};
