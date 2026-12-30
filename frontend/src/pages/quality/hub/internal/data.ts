import { useEffect, useRef, useState } from 'react';
import { learningFetch } from '@/lib/personalLearning';
import { LEARNER_SOURCE_READ_TIMEOUT_MS } from '@/api/learnerRead';
import { inPeriod } from '../previewData';

const types:Record<string,string>={
  'Attendee feedback':'Event feedback','End module':'End-of-module feedback','Mid module':'Mid-module feedback',
  'Post lecture':'Lecture feedback','Post mcm review':'MCM review feedback','Post progress review':'Progress review (learner)',
  'Post progress review employer':'Progress review (employer)',
};
export const typeLabel=(key:string)=>types[key]??key;

export function isInternal(p:URLSearchParams) {
  return p.get('mode')==='executive' && p.get('focus')!=='highlights' && p.get('page')!=='coverage'
    && !['record','tab','classic','criterion','criteria','coach','list'].some(key=>p.has(key));
}

export const pages = ['overview','sessions','teaching','calls','emails','feedback','actions'] as const;
export type Page = typeof pages[number];
export const sources = ['sessions','history','teaching','calls','feedback','actions'] as const;
export type Source = typeof sources[number];
type Counts = Record<string, number>;
export type Row = {date: string; group: string; values: Counts; metrics: Counts};
export type Snapshot = {asOf: string; rows: Row[]};
export type Data = Partial<Record<Source, Snapshot | 'error'>>;
export const reads: Record<Page, Source[]> = {
  overview: ['sessions','history','teaching','calls','feedback'],
  sessions: ['sessions','history'], teaching: ['teaching','history'],
  calls: ['calls','actions'], feedback: ['feedback'], actions: ['actions'], emails: [],
};
export const ukDate = () => new Intl.DateTimeFormat('sv-SE',{ timeZone: 'Europe/London' }).format(new Date());
export const dateLabel = (d: string, month=false) => !d ? 'Date unavailable' :
  new Date(d + 'T12:00:00Z').toLocaleDateString('en-GB', {day:month ? undefined:'numeric', month:'short', year:'numeric',timeZone:'UTC'});
export const num = (n: number) => n.toLocaleString('en-GB');
export const pct = (n: number, total: number) => total ? Number((100*n/total).toFixed(1)) + '%' : '—';
export const count = (rows: Row[], key='total') => rows.reduce((n,r)=>n+(r.values[key] ?? 0),0);
export const dates = (rows: Row[], month=false) => {
  const days = rows.map(r=>r.date).filter(Boolean).sort();
  if (!days.length) return rows.length ? 'Dates unavailable' : 'No eligible records';
  const first=dateLabel(days[0],month), last=dateLabel(days.at(-1)!,month);
  return first === last ? first : first+' to '+last;
};

export function periodParams(params: URLSearchParams, days: number, today=ukDate()) {
  const next = new URLSearchParams(params);
  for(const key of ['from','to','period','days']) next.delete(key);
  if(days) {
    const start = new Date(today+'T12:00:00Z');
    start.setUTCDate(start.getUTCDate()-days+1);
    next.set('from',start.toISOString().slice(0,10));
    next.set('to',today);
    next.set('days',String(days));
  } else next.set('period','all');
  return next;
}

export function filterRows(data: Data, source: Source, p: URLSearchParams, group?: string) {
  const result=data[source];
  if(!result || result==='error') return [];
  const rows=result.rows.filter(r=>(!group || group===r.group) && (source==='actions'||inPeriod(r.date,p)));
  if(source!=='feedback'||p.get('includeT')==='1') return rows;
  return rows.map(r=>({...r,values:{total:r.values.total-r.values.tests,red:r.values.red-r.values.testRed}}))
    .filter(r=>r.values.total>0);
}

export function groupDates(rows: Row[], weekly=false) {
  const grouped = new Map<string, Row[]>();
  for(const r of rows) {
    if(!r.date) continue;
    const date=new Date(r.date+'T12:00:00Z');
    if(weekly) date.setUTCDate(date.getUTCDate()-(date.getUTCDay()+6)%7);
    else date.setUTCDate(1);
    const key=date.toISOString().slice(0,10);
    if(!grouped.has(key)) grouped.set(key,[]);
    grouped.get(key)!.push(r);
  }
  return grouped;
}

export function trend(rows: Row[], weekly: boolean) {
  const groups=groupDates(rows,weekly);
  const keys=[...groups.keys()].sort();
  const points: {label:string; value:number|null; total:number; red:number}[]=[];
  if(!keys.length) return points;
  const d=new Date(keys[0]+'T12:00:00Z');
  while(d.toISOString().slice(0,10)<=keys.at(-1)!) {
    const key=d.toISOString().slice(0,10), bucket=groups.get(key)??[];
    const total=count(bucket), red=count(bucket,'red');
    points.push({label:dateLabel(key,!weekly),value:total?100*red/total:null,total,red});
    if(weekly)d.setUTCDate(d.getUTCDate()+7);
    else d.setUTCMonth(d.getUTCMonth()+1);
  }
  return points;
}

export function useInternal(page: Page) {
  const loaded=useRef(new Set<Source>());
  const [data,setData]=useState<Data>({});
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    for(const source of reads[page]) {
      if(loaded.current.has(source)) continue;
      const save=(value: Snapshot|'error')=>{
        if(controller.signal.aborted) return;
        if(value!=='error') loaded.current.add(source);
        setData(prev=>({...prev,[source]:value}));
      };
      learningFetch('/coach_api/qms/hub/'+source+'/?focus=internal',{
        cache:'no-store',credentials:'include',headers:{'X-Requested-With':'XMLHttpRequest'},
        signal:AbortSignal.any([controller.signal,AbortSignal.timeout(LEARNER_SOURCE_READ_TIMEOUT_MS)]),
      }).then(async response=>{
        if(!response.ok) throw new Error('Source unavailable');
        const value: Snapshot=await response.json();
        if(!Array.isArray(value.rows)||!Number.isFinite(Date.parse(value.asOf))||
          value.rows.some(row=>typeof row.date!=='string'||typeof row.group!=='string'||!row.metrics||!row.values||
            (source==='feedback' && !['total','red','tests','testRed'].every(key=>Number.isSafeInteger(row.values[key])))||
            Object.values(row.metrics).some(n=>!Number.isSafeInteger(n)||n<0)||
            Object.values(row.values).some(n=>!Number.isSafeInteger(n)||n<0))) throw new Error('Invalid response');
        save(value);
      }).catch(()=>save('error'));
    }
    return ()=>controller.abort();
  },[page,revision]);
  return {data,busy:reads[page].some(k=>!data[k]),refresh:()=>{loaded.current.clear();setData({});setRevision(n=>n+1);}};
}
