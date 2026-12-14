import { useId } from 'react';
import {
  DEFAULT_READING_PREFERENCES,
  type ReadingColourMode,
  type ReadingFont,
  type ReadingPreferences,
} from '@/pages/learner/video-watch/readingAccessibility';
import { DYSLEXIA_FRIENDLY_PREFERENCES } from './useStudioReadingPreferences';
import styles from './studioReading.module.css';

const TYPEFACES: { value: ReadingFont; label: string }[] = [
  { value: 'default', label: 'Standard' },
  { value: 'sans', label: 'Clear sans serif' },
  { value: 'dyslexia', label: 'Dyslexia-friendly' },
];
const PAGE_COLOURS: { value: ReadingColourMode; label: string }[] = [
  { value: 'paper', label: 'White' },
  { value: 'cream', label: 'Soft cream' },
  { value: 'monochrome', label: 'Monochrome' },
  { value: 'dark', label: 'Dark' },
];
const LINE_SPACING = [
  { value: 1.5, label: 'Compact' },
  { value: 1.7, label: 'Standard' },
  { value: 2, label: 'Open' },
  { value: 2.3, label: 'Extra open' },
];
const LETTER_SPACING = [
  { value: 0, label: 'Standard' },
  { value: 0.02, label: 'Wide' },
  { value: 0.05, label: 'Extra wide' },
];

export function ReadingSettingsPanel({ preferences, onChange, persisted, saveError }: {
  preferences: ReadingPreferences;
  onChange: (next: ReadingPreferences) => void;
  persisted: boolean;
  saveError: string;
}) {
  const id = useId();
  const set = <K extends keyof ReadingPreferences>(key: K, value: ReadingPreferences[K]) => onChange({ ...preferences, [key]: value });
  return (
    <div className={styles.settings}>
      <p className={styles.panelLead}>Make reading comfortable. Text, spacing and focus apply to this reading only.</p>
      <label className={styles.field} htmlFor={`${id}-size`}>
        <span>Text size <span className={styles.fieldValue}>{preferences.fontSize} px</span></span>
        <input id={`${id}-size`} type="range" min={12} max={28} step={1} value={preferences.fontSize}
          onChange={event => set('fontSize', Number(event.target.value))} />
      </label>
      <div className={styles.fieldGrid}>
        <label className={styles.field}>
          <span>Typeface</span>
          <select value={preferences.font} onChange={event => set('font', event.target.value as ReadingFont)}>
            {TYPEFACES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>Page colour</span>
          <select value={preferences.colourMode} onChange={event => set('colourMode', event.target.value as ReadingColourMode)}>
            {PAGE_COLOURS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>Line spacing</span>
          <select value={String(preferences.lineHeight)} onChange={event => set('lineHeight', Number(event.target.value))}>
            {!LINE_SPACING.some(option => option.value === preferences.lineHeight) && (
              <option value={String(preferences.lineHeight)}>Custom ({preferences.lineHeight})</option>
            )}
            {LINE_SPACING.map(option => <option key={option.value} value={String(option.value)}>{option.label}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>Letter spacing</span>
          <select value={String(preferences.letterSpacing)} onChange={event => set('letterSpacing', Number(event.target.value))}>
            {!LETTER_SPACING.some(option => option.value === preferences.letterSpacing) && (
              <option value={String(preferences.letterSpacing)}>Custom ({preferences.letterSpacing})</option>
            )}
            {LETTER_SPACING.map(option => <option key={option.value} value={String(option.value)}>{option.label}</option>)}
          </select>
        </label>
      </div>
      <label className={styles.check}>
        <input type="checkbox" checked={preferences.ruler} onChange={event => set('ruler', event.target.checked)} />
        Reading ruler: focus on the current paragraph
      </label>
      <p className={styles.panelHint}>Move over a paragraph, or focus the reading and use the arrow keys. For PDFs, choose Text reading view; Original PDF keeps its line ruler.</p>
      <div className={styles.settingsActions}>
        <button type="button" className={styles.outlineButton} onClick={() => onChange({ ...preferences, ...DYSLEXIA_FRIENDLY_PREFERENCES })}>
          Try dyslexia-friendly spacing
        </button>
        <button type="button" className={styles.textButton}
          onClick={() => onChange({ ...DEFAULT_READING_PREFERENCES, highlightColour: preferences.highlightColour })}>
          Reset display
        </button>
      </div>
      <p className={styles.panelHint} role={saveError ? 'alert' : undefined}>
        {saveError || (persisted
          ? 'Kept on this device and shared with Tab View for this reading.'
          : 'Preview only: these settings are not saved for the learner.')}
      </p>
    </div>
  );
}
