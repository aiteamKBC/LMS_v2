import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { coachFetch } from '@/lib/coachFetch';
import { VideoEvidence } from './VideoEvidence';
import { StreamLibrary } from './StreamLibrary';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));
const fetcher = vi.mocked(coachFetch);
const base = '/coach_api/qms/hub/video/studio/';
const item = {id: '11111111-1111-4111-8111-111111111111', state:'ready', category:'general',
  demo:true, duration:5000, offset:null, created:'2026-12-21T09:00:00Z', started:null, checkable:false};
const reply = (data:unknown, status=200) => Promise.resolve(new Response(JSON.stringify(data), {status}));
const list = {videos:[item], loginId:'80', player:true, upload:true};
const open = () => render(<VideoEvidence entry="video-library"/>);
const button = (name:RegExp) => screen.getByRole('button', {name});
afterEach(() => {cleanup(); fetcher.mockReset();});

describe('Quality Hub private library', () => {
  it('lists without uploading or loading the player, filters and keeps the existing workspace', async () => {
    fetcher.mockImplementationOnce(() => reply(list));
    render(<StreamLibrary archive={<p>Original workspace</p>}/>);
    expect(await screen.findByText('Stream test')).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0][0]).toEqual(base+'list/');
    expect(screen.queryByTitle('Stream test')).toBeNull();
    expect(screen.getByText('00:05')).toBeTruthy();
    for (const name of [/Positive Moments/, /Negative Moments/, /Live sessions/, /Coaching Sessions/]) {
      fireEvent.click(button(name));
      expect(screen.getByText('No videos in this collection')).toBeTruthy();
    }
    fireEvent.click(button(/General Videos/));
    expect(button(/^Play$/)).toBeTruthy();
    fireEvent.click(button(/Existing clips/));
    expect(screen.getByText('Original workspace')).toBeTruthy();
  });
  it('requires private configuration for playback', async () => {
    fetcher.mockImplementationOnce(() => reply({...list,player:false}));
    open();
    expect(await screen.findByText(/Private playback/)).toBeTruthy();
    expect(screen.queryByRole('button',{name:'Play'})).toBeNull();
  });
  it('requests a signed player only on play and removes it on close', async () => {
    const url='https://player.mediadelivery.net/embed/857938/'+item.id+'?token='+'a'.repeat(64)+'&expires=2000000000';
    fetcher.mockImplementationOnce(() => reply(list)).mockImplementationOnce(() => reply({url}));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Play'}));
    expect((await screen.findByTitle('Stream test')).getAttribute('src')).toBe(url);
    expect(fetcher.mock.calls[1][0]).toBe(base+'play/');
    expect(fetcher.mock.calls[1][1]?.body).toBe(JSON.stringify({id:item.id}));
    fireEvent.click(button(/Close player/));
    expect(screen.queryByTitle('Stream test')).toBeNull();
  });
  it('blocks other player hosts and discards stale cards', async () => {
    fetcher.mockImplementationOnce(() => reply(list)).mockImplementationOnce(() => reply({url:'https://example.org/'}));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Play'}));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByTitle('Stream test')).toBeNull();
  });
  it('does not send before confirmation or poll processing rows', async () => {
    fetcher.mockImplementationOnce(() => reply({...list,videos:[{...item,state:'approved'}]}))
      .mockImplementationOnce(() => reply({state:'processing'}))
      .mockImplementationOnce(() => reply({...list,videos:[{...item,state:'processing',checkable:true}]}))
      .mockImplementationOnce(() => reply({state:'ready'})).mockImplementationOnce(() => reply(list));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Upload'}));
    fireEvent.click(button(/Cancel/));
    expect(fetcher).toHaveBeenCalledTimes(1);
    fireEvent.click(button(/^Upload$/));
    fireEvent.click(button(/Confirm upload/));
    const check = await screen.findByRole('button',{name:'Check status'});
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls[1][0]).toBe(base+'upload/');
    fireEvent.click(check);
    await waitFor(() => expect(button(/^Play$/)).toBeTruthy());
    expect(fetcher.mock.calls[3][0]).toBe(base+'check/');
  });
  it('distinguishes access denial from an empty list', async () => {
    fetcher.mockImplementationOnce(() => reply({},403));
    open();
    expect((await screen.findByRole('alert')).textContent).toMatch(/authorised/);
    expect(screen.queryByText('No videos in this collection')).toBeNull();
  });
});

describe('Reference-only videos', () => {
  const guid = 'f1111111-1111-4111-8111-111111111112';
  const source = {...item, demo:false, state:'linked', libraryId:'822010', library:'Coaches',
    videoId:guid, origin:'external', playable:true, category:'coaching', session:'Progress review', checkable:true};
  const gallery = {...list, videos:[source], mapReady:true, upload:false};
  it('shows the source including the exact video ID and filters it', async () => {
    fetcher.mockImplementationOnce(() => reply(gallery));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Source map'}));
    expect(screen.getByText('ID 822010')).toBeTruthy();
    expect(screen.getByText('External reference')).toBeTruthy();
    expect(screen.getByText('Open library').getAttribute('href')).toBe('https://dash.bunny.net/stream/822010');
    expect(screen.getAllByText(guid).length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText('Search video sources'),{target:{value:'unmatched'}});
    expect(screen.getByText(/No videos in this collection/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Search video sources'),{target:{value:guid}});
    expect(screen.getByText('ID 822010')).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('allows signed playback from the source only', async () => {
    const url='https://player.mediadelivery.net/embed/822010/'+guid+'?token='+'a'.repeat(64)+'&expires=2000000000';
    fetcher.mockImplementationOnce(() => reply(gallery)).mockImplementationOnce(() => reply({url}));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Play'}));
    expect((await screen.findByTitle(/Progress review/)).getAttribute('src')).toBe(url);
    expect(fetcher.mock.calls[1][1]?.body).toBe(JSON.stringify({id:item.id}));
  });
  it('rejects a signed URL for a different library', async () => {
    const url='https://player.mediadelivery.net/embed/857938/'+guid+'?token='+'b'.repeat(64)+'&expires=2000000000';
    fetcher.mockImplementationOnce(() => reply(gallery)).mockImplementationOnce(() => reply({url}));
    open();
    fireEvent.click(await screen.findByRole('button',{name:'Play'}));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByTitle(/Progress review/)).toBeNull();
  });
  it('shows the source subject and title, sorting a selected subject by explicit session number only', async () => {
    const live = {...source, libraryId:'798153', library:'Curriculum', category:'live',
      session:'Live session', collectionId:'risk-id', collectionName:'Risk Management'};
    const videos = [
      {...live, id:'video-a', videoTitle:'Risk workshop 1', sessionNumber:null},
      {...live, id:'video-b', videoTitle:'Controls', sessionNumber:12},
      {...live, id:'video-c', videoTitle:'Governance', sessionNumber:3},
      {...live, id:'video-d', videoTitle:'Planning', collectionName:'Scheduling', collectionId:'plan-id'},
    ];
    fetcher.mockImplementationOnce(() => reply({...gallery,videos}));
    open();
    fireEvent.change(await screen.findByLabelText('Filter by subject'),{target:{value:'risk-id'}});
    expect(screen.getAllByRole('heading',{level:2}).map(h => h.textContent)).toEqual(['Governance','Controls','Risk workshop 1']);
    expect(screen.queryByText('Session 1')).toBeNull();
    fireEvent.click(button(/Source map/));
    expect(screen.getAllByText('ID 798153')).toHaveLength(3);
    fireEvent.change(screen.getByLabelText('Search video sources'),{target:{value:'Session 2'}});
    expect(screen.getByText(/No videos in this collection/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Search video sources'),{target:{value:'risk Session 12 controls'}});
    expect(screen.getByText('Session 12')).toBeTruthy();
    expect(screen.getByText('Controls')).toBeTruthy();
    expect(screen.getAllByText('ID 798153')).toHaveLength(1);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('leaves unlabelled collections visible by ID without inventing a subject or session', async () => {
    fetcher.mockImplementationOnce(() => reply({...gallery,videos:[{...source, libraryId:'798153', library:'Curriculum',
      category:'live', session:'Live session', collectionId:'unlabelled-collection', sessionNumber:null}]}));
    open();
    expect(await screen.findByText('unlabelled-collection')).toBeTruthy();
    expect(screen.queryByLabelText('Filter by subject')).toBeNull();
    expect(screen.getByText(/Live session · 11111111/)).toBeTruthy();
  });
  it('offers only rechecking when a mapped source is missing', async () => {
    fetcher.mockImplementationOnce(() => reply({...gallery,videos:[{...source,state:'unavailable'}]}));
    open();
    expect(await screen.findByRole('button',{name:'Check status'})).toBeTruthy();
    expect(screen.queryByRole('button',{name:'Play'})).toBeNull();
    expect(screen.queryByRole('button',{name:'Upload'})).toBeNull();
  });
});
