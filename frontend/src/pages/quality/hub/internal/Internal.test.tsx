import { describe, expect, it, vi, afterEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { learningFetch } from '@/lib/personalLearning';
import { filterRows, isInternal, periodParams, trend, pct, type Row } from './data';
import { Internal } from './Internal';

vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn() }));

function row(date:string):Row {
  return {date,group:'Survey',values:{total:4,red:2,tests:1,testRed:1},metrics:{}};
}

afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});

describe('Internal Quality',()=>{
  it('keeps the executive period and account shortcuts in the shared workspace',async()=>{
    vi.stubGlobal('scrollTo',vi.fn());
    const logout=vi.fn();
    vi.mocked(learningFetch).mockResolvedValueOnce(new Response(JSON.stringify({rows:[],asOf:'2026-01-02T15:00:00Z'})));
    render(<MemoryRouter initialEntries={['/workspace/quality-hub?mode=executive&page=emails']}>
      <Internal userName="Sample Admin" onLogout={logout}/>
    </MemoryRouter>);
    const modes=within(screen.getByRole('navigation',{name:'Quality workspace'}));
    expect(modes.getByRole('link',{name:'Executive'})).toHaveAttribute('aria-current','page');
    expect(modes.getByRole('link',{name:'Quality Manager'})).toHaveAttribute('href','/workspace/quality-hub?mode=manager');
    expect(modes.getByRole('link',{name:'Quality Team'})).toHaveAttribute('href','/workspace/quality-hub?mode=team');
    fireEvent.click(screen.getByRole('button',{name:'30 days'}));
    fireEvent.click(screen.getByRole('button',{name:'Collapse sidebar'}));
    expect(screen.getByRole('button',{name:'Expand sidebar'})).toHaveAttribute('aria-expanded','false');
    fireEvent.click(screen.getByRole('button',{name:'Open navigation'}));
    fireEvent.click(screen.getByRole('link',{name:'Feedback'}));
    expect(await screen.findByText('Negative feedback')).toBeVisible();
    expect(screen.getByRole('button',{name:'Open navigation'})).toHaveFocus();
    expect(screen.getByRole('button',{name:'30 days'})).toHaveAttribute('aria-pressed','true');
    expect(screen.getByRole('link',{name:'Quality & Impact'}).getAttribute('href')).toContain('from=');
    const dialog=screen.getByRole('dialog',{hidden:true}) as HTMLDialogElement;
    dialog.showModal=()=>dialog.setAttribute('open','');
    fireEvent.click(screen.getByRole('button',{name:'Account and workspaces'}));
    expect(within(dialog).getByRole('link',{name:'Classic reports'})).toHaveAttribute('href',expect.stringContaining('classic=1'));
    fireEvent.click(within(dialog).getByRole('button',{name:'Sign out'}));
    expect(logout).toHaveBeenCalledTimes(1);
    vi.mocked(learningFetch).mockClear();
  });

  it('links to the selected review type in the read-only Team workspace',async()=>{
    vi.stubGlobal('scrollTo',vi.fn());
    vi.mocked(learningFetch).mockRejectedValueOnce(new Error('offline')).mockRejectedValueOnce(new Error('offline'));
    render(<MemoryRouter initialEntries={['/workspace/quality-hub?mode=executive&page=sessions&kind=MCM']}><Internal userName="Test" onLogout={vi.fn()}/></MemoryRouter>);
    await screen.findByRole('alert');
    vi.mocked(learningFetch).mockClear();
    expect(screen.getByRole('link',{name:'View details'})).toHaveAttribute(
      'href','/workspace/quality-hub?mode=team&page=iqa&status=completed&meetings=any&kind=MCM');
    const dialog=screen.getByRole('dialog',{hidden:true}) as HTMLDialogElement;
    dialog.showModal=()=>dialog.setAttribute('open','');
    fireEvent.click(screen.getByRole('button',{name:'View evidence'}));
    expect(screen.getByRole('link',{name:/Open MCM reports in Quality Team/})).toHaveAttribute(
      'href','/workspace/quality-hub?mode=team&page=iqa&status=completed&meetings=any&kind=MCM');
  });
  it('leaves other modes, positive view and existing deep links alone',()=>{
    expect(isInternal(new URLSearchParams('mode=executive&page=teaching'))).toBe(true);
    for(const query of ['mode=manager','mode=team','mode=executive&focus=highlights','mode=executive&record=test',
      'mode=executive&page=coverage','mode=executive&tab=human','mode=executive&classic=1']) {
      expect(isInternal(new URLSearchParams(query))).toBe(false);
    }
  });

  it('includes both limits, removes test forms and retains the original counts',()=>{
    const p=periodParams(new URLSearchParams('period=month'),7,'2026-03-31');
    const rows=['2026-03-24','2026-03-25','2026-03-31','2026-04-01',''].map(row);
    const data={feedback:{rows,asOf:'2026-04-01'}};
    expect(filterRows(data,'feedback',p).map(r=>r.values)).toEqual([{total:3,red:1},{total:3,red:1}]);
    p.set('includeT','1');
    expect(filterRows(data,'feedback',p)[0].values.total).toBe(4);
    expect(filterRows(data,'feedback',periodParams(p,0))).toHaveLength(5);
  });

  it('leaves missing weeks empty and keeps zero separate from unavailable',()=>{
    const points=trend(['2026-03-29','2026-04-06'].map(row),true);
    expect(points.map(p=>p.value)).toEqual([50,null,50]);
    expect(pct(0,0)).toBe('—');
    expect(pct(0,5)).toBe('0%');
  });

  it('shows failed reads and recovers using only the internal endpoint',async()=>{
    vi.stubGlobal('scrollTo',vi.fn());
    const fetch=vi.mocked(learningFetch);
    fetch.mockResolvedValueOnce(new Response(null,{status:503})).mockResolvedValueOnce(
      new Response(JSON.stringify({rows:[],asOf:'2026-01-02T15:00:00Z'})));
    render(<MemoryRouter initialEntries={['/?mode=executive&page=feedback']}><Internal userName="Test" onLogout={vi.fn()}/></MemoryRouter>);
    expect(await screen.findByRole('alert')).toHaveTextContent('LMS Feedback unavailable');
    expect(screen.queryByText('Negative feedback')).toBeNull();
    fireEvent.click(screen.getByText('Refresh'));
    expect(await screen.findByText('Negative feedback')).toBeInTheDocument();
    expect(screen.getByText('No dated records to plot.')).toBeInTheDocument();
    expect(fetch.mock.calls.map(([url])=>url)).toEqual(Array(2).fill('/coach_api/qms/hub/feedback/?focus=internal'));
  });
});
