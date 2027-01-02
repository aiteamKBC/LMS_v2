import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, expect, it, vi} from 'vitest';
import {coachFetch} from '@/lib/coachFetch';
import {MeetingFeed, MeetingLink, type MeetingRow} from './MeetingFeed';
import {StreamLibrary} from './StreamLibrary';

vi.mock('@/lib/coachFetch',()=>({coachFetch:vi.fn()}));
const get=vi.mocked(coachFetch);
const base='/coach_api/qms/hub/meetings/feed/';
const coaching:MeetingRow={id:'a'.repeat(24),source:'coaching',title:'Coach A',category:'Monthly coaching',
 start:'2026-07-31T23:10:00Z',end:'2026-07-31T23:35:00Z',recording:true,transcript:false,captions:true,imported:2,library:'822010'};
const live:MeetingRow={...coaching,id:'b'.repeat(24),source:'live',category:'Session 4',title:'Test subject',recording:false,
 transcript:true,captions:false,imported:0,library:null};
const reply=(rows:MeetingRow[],status=200)=>Promise.resolve(new Response(JSON.stringify({asOf:coaching.start,rows}),{status}));
afterEach(()=>{cleanup();get.mockReset();window.history.replaceState(null,'','/');});

it('opens the meetings route without a Studio action, player or upload',async()=>{
 window.history.replaceState(null,'','/?meetings=1&from=2026-08-01&to=2026-08-15');
 get.mockImplementationOnce(()=>reply([coaching]));
 render(<StreamLibrary archive={<div/>}/>);
 expect(await screen.findByText('Coach A')).toBeTruthy();
 expect(screen.getByText('1 Aug 2026')).toBeTruthy();
 expect(screen.getByText('Library 822010 · 2 videos')).toBeTruthy();
 expect(screen.getByText('1 meeting')).toBeTruthy();
 expect(get).toHaveBeenCalledTimes(1);
 expect(get).toHaveBeenCalledWith(base+'?from=2026-08-01&to=2026-08-15',expect.objectContaining({method:'GET',cache:'no-store'}));
 expect(document.querySelector('iframe, video, audio')).toBeNull();
});
it('keeps only the date range when opening the overview shortcut',()=>{
 window.history.replaceState(null,'','/?from=2026-09-15&record=private&detail=other');
 render(<MeetingLink/>);
 const href=screen.getByRole('link').getAttribute('href');
 expect(href).toBe('?mode=executive&focus=highlights&page=centre-video-library&meetings=1&from=2026-09-15');
});
it('counts calls and filters transcripts, captions, missing recordings and libraries in memory',async()=>{
 get.mockImplementationOnce(()=>reply([coaching,live]));
 render(<MeetingFeed/>);
 expect(await screen.findByText('2 meetings')).toBeTruthy();
 fireEvent.change(screen.getByLabelText('Evidence filter'),{target:{value:'text'}});
 expect(screen.getByText('2 meetings')).toBeTruthy();
 fireEvent.change(screen.getByLabelText('Evidence filter'),{target:{value:'missing'}});
 expect(screen.getByText('Test subject')).toBeTruthy();
 expect(screen.queryByText('Coach A')).toBeNull();
 fireEvent.click(screen.getByText('Reset'));
 fireEvent.change(screen.getByLabelText('Search meetings'),{target:{value:'822010'}});
 expect(screen.getByText('Coach A')).toBeTruthy();
 expect(screen.queryByText('Test subject')).toBeNull();
 expect(get).toHaveBeenCalledTimes(1);
});
it('updates dates safely and cancels the previous request',async()=>{
 get.mockImplementationOnce(()=>new Promise(()=>{})).mockImplementationOnce(()=>reply([live]));
 render(<MeetingFeed/>);
 fireEvent.change(screen.getByLabelText('From'),{target:{value:'2026-08-01'}});
 expect(await screen.findByText('Test subject')).toBeTruthy();
 expect(get.mock.calls[0][1]?.signal?.aborted).toBe(true);
 fireEvent.change(screen.getByLabelText('To'),{target:{value:'2026-07-01'}});
 expect(screen.getByRole('alert').textContent).toContain('Select an end date');
 expect(get).toHaveBeenCalledTimes(2);
 expect(screen.queryByText('Test subject')).toBeNull();
});
it('hides old data on a revoked session and retries explicitly',async()=>{
 get.mockImplementationOnce(()=>reply([live])).mockImplementationOnce(()=>reply([],403)).mockImplementationOnce(()=>reply([]));
 render(<MeetingFeed/>);
 await screen.findByText('Test subject');
 fireEvent.click(screen.getByText('Refresh meetings'));
 expect((await screen.findByRole('alert')).textContent).toContain('Super admin');
 expect(screen.queryByText('Test subject')).toBeNull();
 fireEvent.click(screen.getByText('Retry'));
 expect(await screen.findByText('No meetings found for this period.')).toBeTruthy();
});
it('reports an oversized period separately from an empty result',async()=>{
 get.mockImplementationOnce(()=>reply([],422));render(<MeetingFeed/>);
 expect((await screen.findByRole('alert')).textContent).toContain('shorter date');
});
it('rejects malformed, duplicated and mismatched source data',async()=>{
 for(const rows of [[live,live],[{...coaching,library:'798153'}],[{...live,end:live.start}]]){
  get.mockImplementationOnce(()=>reply(rows));render(<MeetingFeed/>);
  expect((await screen.findByRole('alert')).textContent).toContain('unavailable');
  expect(screen.queryByRole('table')).toBeNull();cleanup();
 }
});
it('shows ten per page and returns to the first page on filtering',async()=>{
 get.mockImplementationOnce(()=>reply([...Array.from({length:10},(_,i)=>({...coaching,id:String(i).repeat(24)})),live]));
 render(<MeetingFeed/>);
 await screen.findByText('11 meetings');
 fireEvent.click(screen.getByRole('button',{name:'Next meetings'}));
 expect(screen.getByText('Test subject')).toBeTruthy();
 fireEvent.change(screen.getByLabelText('Meeting type'),{target:{value:'coaching'}});
 await waitFor(()=>expect(screen.getAllByText('Coach A')).toHaveLength(10));
 expect(screen.queryByText('Test subject')).toBeNull();
});
