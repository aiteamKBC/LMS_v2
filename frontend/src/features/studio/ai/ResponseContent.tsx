import { Fragment, type ReactNode } from 'react';
import { Award, CalendarDays, ClipboardList } from 'lucide-react';
import type { ResponseBlock } from './responseTypes';

// A deliberately small Markdown subset: React text nodes only, no raw HTML,
// images or model-authored links. Resource navigation uses validated sources.
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => part.startsWith('**') && part.endsWith('**')
    ? <strong key={i} className="font-semibold text-foreground">{part.slice(2, -2)}</strong>
    : part.startsWith('`') && part.endsWith('`') ? <code key={i} className="rounded bg-muted px-1 text-xs">{part.slice(1, -1)}</code> : part);
}
const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map(v => v.trim());
export function ResponseMarkdown({ text }: { text: string }) {
  const lines = text.split('\n'), nodes: ReactNode[] = [];
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (/^```/.test(line)) {
      const start = i++, code: string[] = [];
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      i++; nodes.push(<pre key={start} className="overflow-x-auto rounded-lg bg-muted p-3 text-xs"><code>{code.join('\n')}</code></pre>); continue;
    }
    if (line.includes('|') && /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i + 1] ?? '')) {
      const start = i, headings = cells(line), rows: string[][] = []; i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]));
      nodes.push(<div key={start} tabIndex={0} role="region" aria-label="Response table" className="max-w-full overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-left text-xs"><thead className="bg-muted"><tr>{headings.map((v, j) => <th key={j} scope="col" className="px-3 py-2 font-semibold">{inline(v)}</th>)}</tr></thead>
          <tbody>{rows.map((row, j) => <tr key={j} className="border-t border-border">{headings.map((_, k) => <td key={k} className="min-w-24 px-3 py-2 align-top">{inline(row[k] ?? '')}</td>)}</tr>)}</tbody></table></div>); continue;
    }
    const heading = line.match(/^#{1,6}\s+(.+)$/);
    if (heading) { nodes.push(<h3 key={i++} className="font-display text-lg font-semibold leading-snug text-foreground">{inline(heading[1])}</h3>); continue; }
    const list = line.match(/^\s*(?:([-*])|\d+[.)])\s+(.+)$/);
    if (list) {
      const start = i, ordered = !list[1], rows: string[] = [];
      const pattern = ordered ? /^\s*\d+[.)]\s+(.+)$/ : /^\s*[-*]\s+(.+)$/;
      while (i < lines.length) { const match = lines[i].match(pattern); if (!match) break; rows.push(match[1]); i++; }
      const Tag = ordered ? 'ol' : 'ul';
      nodes.push(<Tag key={start} className={`${ordered ? 'list-decimal' : 'list-disc'} space-y-1.5 pl-5`}>{rows.map((v, j) => <li key={j}>{inline(v)}</li>)}</Tag>); continue;
    }
    nodes.push(<p key={i++} className="whitespace-pre-wrap break-words leading-relaxed">{inline(line)}</p>);
  }
  return <div className="min-w-0 space-y-3">{nodes}</div>;
}
const value = (v: number | null) => v === null ? 'Unavailable' : new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 }).format(v);
function Progress({ block }: { block: Extract<ResponseBlock, { kind: 'progress' | 'certificate' }> }) {
  const valid = block.percent !== null && block.percent >= 0 && block.percent <= 100;
  return <div className="space-y-2">
    <div className="flex flex-wrap items-end justify-between gap-2"><span className="text-xs text-muted-foreground">{value(block.completed)} of {value(block.total)} {block.kind === 'progress' ? block.unit ?? 'activities' : 'required Point activities'}</span>
      <strong className="text-xl tabular-nums text-primary">{value(block.percent)}{block.percent !== null ? '%' : ''}</strong></div>
    {valid && <div role="progressbar" aria-label={block.title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={block.percent ?? undefined} className="h-2.5 overflow-hidden rounded-full bg-muted">
      <div className="h-full rounded-full bg-primary" style={{ width: `${block.percent}%` }} /></div>}
  </div>;
}
export function ResponseContent({ content, blocks }: { content: string; blocks?: ResponseBlock[] }) {
  if (!blocks?.length) return <ResponseMarkdown text={content} />;
  return <div className="min-w-0 space-y-4">{blocks.map((block, index) => {
    if (block.kind === 'markdown') return <ResponseMarkdown key={index} text={block.text} />;
    return <section key={index} aria-label={block.title} className="min-w-0 space-y-3">
      <h3 className="flex items-center gap-2 font-display text-lg font-semibold leading-snug text-foreground">
        {block.kind === 'certificate' ? <Award size={18} className="shrink-0 text-primary" /> : block.kind === 'items' && block.variant !== 'status'
          ? block.variant === 'meeting' ? <CalendarDays size={18} className="shrink-0 text-primary" /> : <ClipboardList size={18} className="shrink-0 text-primary" /> : null}{block.title}</h3>
      {block.kind === 'progress' && <Progress block={block} />}
      {block.kind === 'metrics' && <dl className="grid grid-cols-2 gap-2">{block.items.map((item, j) => <div key={j} className="min-w-0 rounded-xl border border-border bg-background p-3">
        <dt className="text-xs text-muted-foreground">{item.label}</dt><dd className="mt-1 break-words text-lg font-semibold tabular-nums text-primary">{value(item.value)}{item.value !== null && <span className="ml-1 text-xs font-normal text-muted-foreground">{item.unit}</span>}</dd></div>)}</dl>}
      {block.kind === 'items' && <ul className="space-y-2">{block.items.map(item => <li key={item.id} data-response-id={item.id} className="rounded-xl border border-border bg-background p-3">
        <p className="font-semibold leading-snug">{item.title}</p>{item.context && <p className="mt-1 text-xs text-muted-foreground">{item.context}</p>}
        {item.status && <span className="mt-2 inline-block rounded-full bg-muted px-2.5 py-1 text-xs font-medium text-primary">{item.status}</span>}
        {item.detail && <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{item.detail}</p>}
      </li>)}</ul>}
      {block.kind === 'certificate' && <div className="space-y-3 rounded-xl border border-border bg-background p-3"><p className="font-semibold text-primary">{block.status}</p><Progress block={block} />
        {!!block.missing.length && <><p className="text-xs font-semibold">Still required</p><ul className="list-disc space-y-1 pl-4 text-xs">{block.missing.map((v, j) => <li key={j}>{v}</li>)}</ul></>}
        <p className="text-xs text-muted-foreground">{block.issued ? 'A certificate is already issued for this week.' : 'No certificate has been issued by this assistant. Use the existing certificate control when you are ready.'}</p></div>}
      {block.kind === 'steps' && <ol className="space-y-3">{block.steps.map((step, j) => <li key={j} className="flex gap-3"><span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold text-primary">{j + 1}</span><span className="pt-0.5 text-sm leading-relaxed">{inline(step)}</span></li>)}</ol>}
      {'note' in block && block.note && <Fragment><p className="whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">{block.note}</p></Fragment>}
    </section>;
  })}</div>;
}
