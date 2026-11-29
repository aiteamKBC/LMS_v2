import { useEffect, useState } from 'react';
import { CoverImageControl, EntityDrawer, FormField, TextAreaControl, TextControl } from '../shared/entities/ui';

/**
 * "+ Free course" in Module Builder: the same drawer as on main.
 *
 * Module saves refuse a free course on this architecture
 * (learning_storage.creation_unavailable_response), and a free course must have
 * at least one active week with a component (free_course_authoring
 * "active_week_empty"), so it cannot be saved empty as main does. This drawer
 * collects the course details and hands them to the components editor, which
 * saves the course once content is added.
 *
 * Notes become the course description. Weeks opens that many empty weeks in
 * the builder. main's Colour field is left out: curriculum.free_courses has no
 * column to keep it in.
 */
export interface FreeCourseDetails {
  courseName: string;
  description: string;
  isForSale: boolean;
  price: string;
  coverImageUrl: string;
  /** How many empty weeks the builder opens with. */
  weeks: number;
}

const PRICE_PATTERN = /^[0-9]+(?:\.[0-9]{1,2})?$/;
// The create request is capped at 2 MiB; the cover travels inside it as base64.
const MAX_COVER_LENGTH = 1_900_000;

export function FreeCourseCreateDrawer({ open, onClose, onContinue }: {
  open: boolean;
  onClose: () => void;
  onContinue: (details: FreeCourseDetails) => void;
}) {
  const [name, setName] = useState('');
  const [isForSale, setIsForSale] = useState(false);
  const [price, setPrice] = useState('');
  const [notes, setNotes] = useState('');
  const [weeks, setWeeks] = useState('1');
  const [coverImage, setCoverImage] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setName(''); setIsForSale(false); setPrice(''); setWeeks('1'); setNotes(''); setCoverImage(''); setError(null);
  }, [open]);

  const dirty = Boolean(name.trim() || isForSale || notes.trim() || coverImage || weeks !== '1');

  const submit = () => {
    const courseName = name.trim();
    if (!courseName) { setError('Enter a course name.'); return; }
    const weekCount = Number(weeks);
    if (!Number.isInteger(weekCount) || weekCount < 1 || weekCount > 100) { setError('Enter between 1 and 100 weeks.'); return; }
    if (isForSale && (!PRICE_PATTERN.test(price.trim()) || Number(price) <= 0 || Number(price) > 99999999.99)) {
      setError('Enter a GBP price between £0.01 and £99,999,999.99, with at most two decimal places.');
      return;
    }
    if (coverImage.length > MAX_COVER_LENGTH) { setError('Choose a cover image under 1 MB so the course can be saved.'); return; }
    setError(null);
    onContinue({ courseName, description: notes.trim(), isForSale, price: price.trim(), coverImageUrl: coverImage, weeks: weekCount });
  };

  return (
    <EntityDrawer
      open={open}
      title="Free course"
      subtitle="Independent self-study content. Assign it directly to commercial or apprenticeship learners; hours follow the normal module rules."
      onClose={onClose}
      onSubmit={submit}
      submitLabel="Continue to components"
      width="w-[760px]"
      error={error}
      dirty={dirty}
    >
      <FormField label="Course name" required>
        <TextControl value={name} onChange={setName} placeholder="e.g. Data Modelling" />
      </FormField>
      <fieldset className="space-y-3 rounded-xl border border-primary-100 bg-primary-50/40 p-4">
        <legend className="px-1 text-sm font-semibold text-foreground-900">Course pricing</legend>
        <label className="flex cursor-pointer items-center gap-3 text-sm font-medium text-foreground-900">
          <input type="checkbox" checked={isForSale} onChange={event => setIsForSale(event.target.checked)}
            className="h-4 w-4 rounded border-primary-300 accent-primary-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500" />
          Available for sale
        </label>
        {isForSale ? <FormField label="Price (GBP)" required hint="Enter the course price in pounds sterling (£).">
          <TextControl value={price} inputMode="decimal" placeholder="e.g. 49.99" onChange={setPrice} />
        </FormField> : <p className="text-xs text-foreground-600">This course has no sale price.</p>}
      </fieldset>
      <FormField label="Weeks" required hint="How many authored weeks the free course contains. They open empty in the builder; add their components there, then create the course.">
        <TextControl type="number" min={1} max={100} value={weeks} onChange={setWeeks} />
      </FormField>
      <FormField label="Notes" hint="Shown as the course description.">
        <TextAreaControl value={notes} onChange={setNotes} placeholder="Optional delivery notes" />
      </FormField>
      <FormField label="Cover image" hint="Shown in Module Builder and on learners' subject cards. Upload or change it here, then save the course.">
        <CoverImageControl value={coverImage} onChange={setCoverImage} onError={setError} alt={`${name || 'Free course'} cover`} />
      </FormField>
    </EntityDrawer>
  );
}
