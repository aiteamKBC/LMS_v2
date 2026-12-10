import { useEffect, useRef, useState } from 'react';

type Option = { id: number; title: string };

export function SharedQuizPicker({ onSelect, onClose }: {
  onSelect: (id: number) => Promise<void>; onClose: () => void;
}) {
  const [options, setOptions] = useState<Option[]>([]);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/quiz_api/quizzes/?view=picker', { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error('Could not load quizzes. Close and try again.');
        const data = await response.json() as { results: Option[] };
        setOptions(data.results);
      })
      .catch(failure => { if (!controller.signal.aborted) setError(String(failure.message)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, []);
  return <dialog ref={dialog} aria-labelledby="shared-quiz-title" onCancel={event => { event.preventDefault(); if (!saving) onClose(); }} className="m-auto w-full max-w-lg rounded-xl bg-background backdrop:bg-black/40">
    <form className="w-full max-w-lg space-y-4 rounded-xl bg-background p-6" onSubmit={async event => {
      event.preventDefault();
      if (!selected || saving) return;
      setSaving(true); setError('');
      try { await onSelect(Number(selected)); onClose(); }
      catch (failure) { setError(failure instanceof Error ? failure.message : 'Could not link this quiz.'); }
      finally { setSaving(false); }
    }}>
      <h2 id="shared-quiz-title" className="text-lg font-bold">Link an existing quiz</h2>
      <p className="text-sm">The same questions and settings will be used in both courses. Editing this quiz changes future attempts everywhere it is linked. Saved results stay unchanged.</p>
      <label className="block">Search quizzes<input autoFocus className="block w-full rounded border p-2" value={search} onChange={event => setSearch(event.target.value)} /></label>
      <label className="block">Quiz<select className="block w-full rounded border p-2" value={selected} disabled={loading || saving} onChange={event => setSelected(event.target.value)}>
        <option value="">{loading ? 'Loading quizzes…' : 'Select a quiz'}</option>
        {options.filter(option => option.title.toLowerCase().includes(search.toLowerCase()) || String(option.id) === selected).map(option => <option key={option.id} value={option.id}>{option.title}</option>)}
      </select></label>
      {error && <p role="alert">{error}</p>}
      <div className="flex gap-3"><button type="submit" disabled={!selected || saving}>Link quiz</button><button type="button" disabled={saving} onClick={onClose}>Cancel</button></div>
    </form>
  </dialog>;
}
