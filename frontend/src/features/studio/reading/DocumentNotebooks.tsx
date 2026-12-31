import { useEffect, useRef, useState, type RefObject } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import type { ReadingNoteAnchor } from '@/api/readingWorkspaces';
import { ReadingNotebookPanel } from './ReadingNotebookPanel';
import { useReadingNotebook } from './useReadingNotebook';
import { captureNoteSelection, useNoteHighlights } from './noteHighlights';
import type { ReadingRoomDraft } from './readingRoomMemory';

type Props = {
  kind: LearnerKind; learnerId: string; componentId: string; enabled: boolean;
  root: RefObject<HTMLElement | null>; documents: { url: string; title: string }[];
  weekName: string;
  memory?: ReadingRoomDraft;
};

function DocumentNotebook({ kind, learnerId, componentId, enabled, root, document, weekName, memory }: Omit<Props, 'documents'> & { document: Props['documents'][number] }) {
  const notebook = useReadingNotebook(kind, learnerId, componentId, enabled, document.url);
  const [passage, setPassage] = useState(memory?.passage ?? '');
  const [anchor, setAnchor] = useState<ReadingNoteAnchor | undefined>(memory?.passageAnchor);
  const selection = useRef({ passage, passageAnchor: anchor });
  selection.current = { passage, passageAnchor: anchor };
  useEffect(() => () => { if (memory) Object.assign(memory, selection.current); }, [memory]);
  useNoteHighlights(root, notebook.notes, enabled && ['ready', 'saved', 'saving', 'save-error'].includes(notebook.status), document.url);
  const select = () => {
    const selected = captureNoteSelection(root.current, document.url);
    if (selected) { setPassage(selected.passage); setAnchor(selected.anchor); }
  };
  return <ReadingNotebookPanel notebook={notebook} title={document.title} weekName={weekName} passage={passage} passageAnchor={anchor}
    onUseSelection={select} onClearPassage={() => { setPassage(''); setAnchor(undefined); }} memory={memory} />;
}

/** Keep each editor mounted: switching documents never transfers or drops a draft. */
export function DocumentNotebooks(props: Props) {
  const [selected, setSelected] = useState(props.documents[0]?.url);
  return <>
    <label className="mb-4 block text-sm font-semibold">Notebook document
      <select className="mt-2 w-full rounded border p-2" value={selected} onChange={event => setSelected(event.target.value)}>
        {props.documents.map((document, index) => <option key={document.url} value={document.url}>{index + 1}. {document.title}</option>)}
      </select>
    </label>
    {props.documents.map(document => {
      const memory = props.memory ? ((props.memory.documents ??= {})[document.url] ??= {}) : undefined;
      return <div key={document.url} hidden={selected !== document.url}>
        <DocumentNotebook {...props} document={document} memory={memory} />
      </div>;
    })}
  </>;
}
