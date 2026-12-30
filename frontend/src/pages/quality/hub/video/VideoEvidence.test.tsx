import { StrictMode } from 'react';
import { render,screen,fireEvent,waitFor,cleanup } from '@testing-library/react';
import { afterEach,describe,expect,it,vi } from 'vitest';
import { coachFetch } from '@/lib/coachFetch';
import { VideoEvidence } from './VideoEvidence';

vi.mock('@/lib/coachFetch',()=>({coachFetch:vi.fn()}));
const fetcher=vi.mocked(coachFetch);
const row={kind:'live',key:'key',title:'Synthetic workshop',date:'2026-12-28',state:'matched',progress:''};
const detail={...row,version:'revision',parts:[{offset:0,duration:50000}],cues:[
  {index:1,start:3000,end:4000,speaker:'Tutor',text:'Excellent work'}],suggestions:[],canCut:true,
  positiveMoments:[{first:1,last:1,start:3000,end:4000,kind:'explicit_praise',local:false}]};
const response=(data:unknown,status=200)=>Promise.resolve(new Response(JSON.stringify(data),{status}));
afterEach(()=>{cleanup();vi.restoreAllMocks();fetcher.mockReset()});
describe('Private video evidence',()=>{
  it('starts preparation for completed reports without opening a quote or saving to Azure',async()=>{
    const start=vi.fn();
    fetcher.mockImplementation(async (url,init)=>{
      if(String(url).includes('/overview/'))return response({autoClips:true,start:'2026-12-23',
        end:'2026-12-26',unlinked:0,pairs:0,groups:[]});
      if(String(url).includes('/watch-moments/')){
        start(init?.method,init?.body);
        return response({watching:true});
      }
      return response({error:'development_store_disabled'},503);
    });
    render(<StrictMode><VideoEvidence entry="videos"/></StrictMode>);
    expect(await screen.findByText(/prepared automatically after analysis/)).toBeVisible();
    expect(start).toHaveBeenCalledExactlyOnceWith('POST','{}');
    expect(fetcher.mock.calls.some(([url])=>/excerpt|save-moment/.test(String(url)))).toBe(false);
  });
  it.each([false,true])('plays only a bounded MP4 and releases it on close (save on play %s)',async saveOnPlay=>{
    const moment={kind:'positive_practice',categories:['reasonable_adjustments'],quoteKey:'clip',
      start:31000,end:33250,speaker:'Tutor',quote:'I gave you extra time.'};
    const saved='/coach_api/qms/hub/video/saved-moment/?key=pr&quote=clip&clip=hash';
    const media=vi.fn(()=>new Response('clip',{headers:{'Content-Type':'video/mp4',
      ...(saveOnPlay?{'X-Moment-Link':saved}:{})}}));
    fetcher.mockImplementation(async (url,init)=>{
      const path=String(url);
      if(path.includes('/overview/'))return response({start:'2026-12-23',end:'2026-12-26',unlinked:0,pairs:0,
        groups:[{kind:'progress_review',planned:1,earlier:0,held:1,reports:1,paired:1,matched_reports:1}]});
      if(path.includes('/reports/'))return response({rows:[{key:'pr',kind:'PR',learner:'Example',coach:'Tutor',
        planned:'2026-12-24',actual:'2026-12-23',count:1}]});
      if(path.includes('/moment-counts/'))return response({counts:{pr:1},clips:{pr:[moment]}});
      if(path.includes('/excerpt/?key=pr&quote=clip'))return response({version:'bound',start:31000,end:33250,clipOnly:true,saveOnPlay});
      if(path.endsWith('/'+(saveOnPlay?'save-moment':'excerpt-media')+'/?key=pr&quote=clip&version=bound')){
        expect(init?.method).toBe(saveOnPlay?'POST':'GET');
        return media();
      }
      return response({error:'development_store_disabled'},503);
    });
    const create=vi.spyOn(URL,'createObjectURL').mockReturnValue('blob:short');
    const revoke=vi.spyOn(URL,'revokeObjectURL').mockImplementation(()=>{});
    const play=vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
    render(<StrictMode><VideoEvidence entry="videos"/></StrictMode>);
    fireEvent.click(await screen.findByText('View saved reports (1)'));
    fireEvent.click(await screen.findByText(moment.quote));
    const player=await screen.findByLabelText('Positive moment clip') as HTMLVideoElement;
    expect(player.src).toBe('blob:short');
    if(saveOnPlay)expect(screen.getByRole('link',{name:/Open saved clip/})).toHaveAttribute('href',saved);
    else expect(screen.getByText(/saving is off/)).toBeVisible();
    expect(media).toHaveBeenCalledOnce();
    expect(create).toHaveBeenCalledOnce();
    Object.defineProperty(player,'duration',{value:2.25});
    fireEvent.loadedMetadata(player);
    expect(player.currentTime).toBe(0);
    expect(play).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByText('Close video'));
    expect(revoke).toHaveBeenCalledWith('blob:short');
    fireEvent.click(screen.getByText(moment.quote));
    const wrong=await screen.findByLabelText('Positive moment clip');
    Object.defineProperty(wrong,'duration',{value:3600});
    fireEvent.loadedMetadata(wrong);
    expect(screen.getByText(/Clip duration does not match/)).toBeVisible();
    expect(play).toHaveBeenCalledOnce();
    expect(screen.queryByLabelText('Quote preview')).toBeNull();
  });
  it('filters distinct timed moments across reports and inside the original assessment',async()=>{
    const saved={key:'pr',kind:'PR',learner:'Example',coach:'Tutor',planned:'2026-12-24',actual:'2026-12-23',count:1};
    const support={kind:'positive_practice',start:1000,end:2700,quoteKey:'help',speaker:'Tutor',
      categories:['inclusiveness','reasonable_adjustments'],quote:'I gave you extra time so you could participate.'};
    const praise={...support,kind:'explicit_praise',quoteKey:'praise',categories:['excellence'],quote:'Excellent work.'};
    fetcher.mockImplementation(async url=>{
      const path=String(url);
      if(path.includes('/overview/'))return response({start:'2026-12-23',end:'2026-12-26',unlinked:0,pairs:0,
        groups:[{kind:'progress_review',planned:2,earlier:0,held:2,reports:2,paired:2,matched_reports:2}]});
      if(path.includes('/reports/'))return response({rows:[saved,{...saved,key:'mcm',kind:'MCM'}]});
      if(path.includes('/moment-counts/') && path.includes('clips=1'))return response({counts:{pr:1,mcm:1},clips:{pr:[support],mcm:[praise]}});
      if(path.includes('/moments/?key=pr'))return response({key:'pr',state:'ready',items:[support]});
      if(path.includes('/report/?key=pr'))return response({...saved,criteria:[],actions:[],strengths:[]});
      if(path.includes('/excerpt/?key=pr&quote=help'))return response({error:'inaccessible'},403);
      return response({error:'development_store_disabled'},503);
    });
    render(<VideoEvidence entry="videos"/>);
    fireEvent.click(await screen.findByText('View saved reports (2)'));
    expect(await screen.findByRole('button',{name:'All clips 2'})).toHaveAttribute('aria-pressed','true');
    const button=(name:string)=>screen.getByRole('button',{name});
    fireEvent.click(button('Inclusiveness 1'));
    expect(screen.queryByText(praise.quote)).toBeNull();
    fireEvent.click(button('Reasonable adjustments 1'));
    fireEvent.click(screen.getByText(support.quote));
    expect(await screen.findByText(/You do not have playback access/)).toBeVisible();
    fireEvent.click(button('Open original report'));
    expect(await screen.findByRole('button',{name:'All clips 1'})).toHaveAttribute('aria-pressed','true');
    fireEvent.click(button('Safeguarding 0'));
    expect(screen.queryByText(support.quote)).toBeNull();
    fireEvent.click(button('Inclusiveness 1'));
    expect(screen.getByText(support.quote)).toBeVisible();
    fireEvent.click(button('Close report'));
    expect(button('Reasonable adjustments 1')).toHaveAttribute('aria-pressed','true');
    fireEvent.change(screen.getByRole('searchbox',{name:'Search saved reports'}),{target:{value:'MCM'}});
    fireEvent.click(button('All clips 1'));
    expect(screen.getByText(praise.quote)).toBeVisible();
    expect(screen.queryByText(support.quote)).toBeNull();
  });
  it('opens New Era with held and unlinked populations separate from private records',async()=>{
    fetcher.mockImplementation(async url=>String(url).includes('/overview/')?
      response({start:'2026-12-14',end:'2026-12-26',unlinked:8,pairs:2,
        learners:12,matchedLearners:6,
        groups:[{kind:'progress_review',planned:15,earlier:4,held:15,reports:5,paired:1,
          matched:7,unmatched:8,transcripts:6,matched_reports:5}]}):
      response({error:'inaccessible'},403));
    render(<VideoEvidence entry="videos"/>);
    expect((await screen.findByText('Progress reviews (PR)')).closest('article')?.textContent).toContain('15 held');
    expect(screen.queryByText(/started earlier/)).toBeNull();
    expect(screen.getByText('7 matches for 6 learners')).toBeVisible();
    expect(screen.getByText('7 matched')).toBeVisible();
    expect(screen.getByText(/Matched sessions/)).toHaveTextContent('6 transcripts · 5 completed AI reports');
    expect(screen.getByText(/Held in this period/)).toHaveTextContent('1 transcript and recording match');
    expect(screen.getByText(/2 with a matching transcript/)).toBeVisible();
    expect(screen.getByText('PR & MCM')).toHaveAttribute('aria-pressed','true');
    expect(screen.getByText('From 14 Dec 2026 · UK dates')).toBeVisible();
    expect(await screen.findByRole('alert')).toHaveTextContent('Inaccessible');
  });
  it('opens a saved current report independently of media and never requests analysis',async()=>{
    const saved={kind:'PR',key:'abc',learner:'Example student',coach:'Example coach',rating:'Green',
      score:'4',count:1,planned:'2026-12-16',actual:'2026-12-24'};
    fetcher.mockImplementation(async url=>{
      const path=String(url);
      if(path.includes('/overview/'))return response({start:'2026-12-23',end:'2026-12-26',unlinked:0,pairs:0,
        groups:[{kind:'progress_review',planned:1,earlier:1,held:0,reports:0,paired:0,matched_reports:1}]});
      if(path.includes('/reports/'))return response({rows:[saved,{...saved,key:'xyz',learner:'Second example'}]});
      if(path.includes('/moment-counts/'))return response({counts:{abc:1,xyz:null}});
      if(path.includes('/moments/?key=abc'))return response({key:'abc',state:'ready',items:[
        {kind:'explicit_praise',start:3500,end:5500,quote:'Excellent work on the plan.',speaker:'Test coach',quoteKey:'moment'}]});
      if(path.includes('/excerpt/?key=abc&quote=moment'))return response({version:'verified',start:3500,end:5500});
      if(path.includes('/excerpt/?key=abc&quote=criterion'))return response({error:'inaccessible'},403);
      if(path.includes('/report/?key=abc'))return response({...saved,summary:'Stored summary',strengths:[],actions:[],
        criteria:[{name:'Original criterion',score:'4',rating:'Green',evidence:['Saved excerpt'],quoteKeys:['criterion']}]});
      return response({error:'development_store_disabled'},503);
    });
    render(<VideoEvidence entry="videos"/>);
    fireEvent.click(await screen.findByText('View saved reports (1)'));
    expect(await screen.findByText('Transcript unverified')).toBeVisible();
    fireEvent.click(screen.getByText('With positive moments (1)'));
    expect(screen.queryByText('Transcript unverified')).toBeNull();
    expect(screen.getByText('Held 24 Dec 2026')).toBeVisible();
    fireEvent.click(screen.getByText('Open report'));
    expect(await screen.findByText('Saved excerpt')).toBeVisible();
    expect(await screen.findByText('Positive moments (1)')).toBeVisible();
    expect(screen.getByText('00:00:03.500 – 00:00:05.500')).toBeVisible();
    expect(screen.getByText('Excellent work on the plan.')).toBeVisible();
    const play=vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
    const pause=vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{});
    expect(screen.queryByLabelText('Quote preview')).toBeNull();
    fireEvent.click(screen.getByText('Excellent work on the plan.'));
    const player=await screen.findByLabelText('Quote preview') as HTMLVideoElement;
    Object.defineProperties(player,{duration:{value:30},paused:{value:false}});
    fireEvent.loadedMetadata(player);
    expect(player.currentTime).toBe(3.5);
    expect(play).toHaveBeenCalled();
    fireEvent.waiting(player);
    expect(screen.getByText('Buffering recording…')).toBeVisible();
    fireEvent.playing(player);
    expect(screen.getByText('Playing quote')).toBeVisible();
    player.currentTime=5.6;
    fireEvent.timeUpdate(player);
    expect(pause).toHaveBeenCalled();
    expect(player.currentTime).toBe(5.5);
    expect(screen.getByText('Quote complete')).toBeVisible();
    fireEvent.click(screen.getByText('Saved excerpt'));
    expect(await screen.findByText(/You do not have playback access/)).toBeVisible();
    expect(screen.queryByText('Retry playback')).toBeNull();
    expect(screen.getByText(/The clip library and editing tools require/)).toBeVisible();
    expect(screen.queryByLabelText('Quote preview')).toBeNull();
    expect(screen.getByText('1. Original criterion')).toBeVisible();
    fireEvent.change(screen.getByRole('searchbox',{name:'Search saved reports'}),{target:{value:'MCM'}});
    expect(screen.queryByText('Saved excerpt')).toBeNull();
    expect(screen.queryByText('Excellent work on the plan.')).toBeNull();
    expect(fetcher.mock.calls.every(([,options])=>!options?.method || options.method==='GET')).toBe(true);
  });
  it('seeks, clamps context and requires explicit confirmation of the version',async()=>{
    vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
    vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{});
    fetcher.mockImplementation(async (url,opts)=>{
      if(opts?.method==='POST')return response({state:'queued'});
      if(String(url).includes('detail/'))return response(detail);
      return response({rows:[row],total:1,states:['matched']});
    });
    render(<VideoEvidence entry="videos"/>);
    fireEvent.click(screen.getByText('Live Teaching'));
    fireEvent.click(await screen.findByText('Open'));
    fireEvent.click(await screen.findByText(/Explicit praise/));
    expect(screen.getByText('Queue clip').hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByText('Start'));
    fireEvent.click(screen.getByText('End'));
    expect(screen.getByText('00:00:00.000 – 00:00:34.000')).toBeTruthy();
    expect(screen.getByText('Queue clip').hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.change(screen.getByLabelText('Context each side (s)'),{target:{value:'1'}});
    expect(screen.getByRole<HTMLInputElement>('checkbox').checked).toBe(false);
    fireEvent.click(screen.getByText('Preview interval'));
    expect(document.querySelector('video')?.currentTime).toBe(2);
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByText('Queue clip'));
    await waitFor(()=>expect(fetcher.mock.calls.some(([url])=>String(url).includes('kind=processing'))).toBe(true));
    expect(JSON.parse(String(fetcher.mock.calls.find(([,o])=>o?.method==='POST')?.[1]?.body))).toMatchObject({
      confirmed:true,version:'revision',selection:{first:1,last:1,context:1000}});
  });
  it('keeps archive permission failures visible and separate from empty results',async()=>{
    fetcher.mockImplementationOnce(()=>response({error:'inaccessible'},403))
      .mockImplementation(()=>response({total:0,states:[],rows:[]}));
    render(<VideoEvidence entry="testimonials"/>);
    expect((await screen.findByRole('alert')).textContent).toContain('Inaccessible');
    expect(fetcher.mock.calls[0][0]).toContain('kind=testimonials');
    fireEvent.click(screen.getByText('Existing Clips'));
    expect(await screen.findByText(/No matching evidence/)).toBeTruthy();
  });
  it('requires a reason and submits the render attempt for review',async()=>{
    const job={...detail,job:'job',state:'needs_review',attempt:'current',audit:[],canReview:true,canCut:false,cues:[]};
    fetcher.mockImplementation(async url=>String(url).includes('detail/')?response(job):response({total:1,rows:[job],states:[]}));
    render(<VideoEvidence entry="videos"/>);
    fireEvent.click(screen.getByText('Review'));
    fireEvent.click(await screen.findByText('Open'));
    expect((await screen.findByText('Reject')).hasAttribute('disabled')).toBe(true);
    fireEvent.change(screen.getByLabelText('Reason'),{target:{value:'Timing'}});
    fireEvent.click(screen.getByText('Reject'));
    await waitFor(()=>expect(fetcher.mock.calls.some(([u,o])=>String(u).includes('reject/')&&
      JSON.parse(String(o?.body)).attempt==='current')).toBe(true));
  });
});
