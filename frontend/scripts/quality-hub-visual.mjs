/** Isolated UI smoke check. No backend, proxy, real account, database or external requests. */
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium, expect } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { resolve, dirname } from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const output = resolve(root, 'node_modules/.cache/quality-hub-verification');
await mkdir(output, { recursive: true });
const entryId = '\0quality-hub-preview.js';
const server = await createServer({
  configFile: false, envDir: false, root, plugins: [react(), {
    name: 'isolated-quality-hub-preview',
    resolveId(id) { if (id === 'virtual:quality-hub-preview') return entryId; },
    load(id) {
      if (id !== entryId) return;
      return `import React from 'react';
        import { createRoot } from 'react-dom/client';
        import { BrowserRouter, Routes, Route } from 'react-router-dom';
        import { AuthContext } from '/src/hooks/useAuth.helpers.ts';
        import QualityHub from '/src/pages/quality/hub/page.tsx';
        import ChooseWorkspacePage from '/src/pages/choose-workspace/page.tsx';
        import { WorkspaceSwitcher } from '/src/components/feature/WorkspaceSwitcher.tsx';
        import '/src/index.css';
        const auth = { isInitialized: true, isAdmin: true, logout() {}, auth: { isAuthenticated: true, account: { id: -1, role: 'admin', access: 'super-admin', displayName: 'Sample Admin' } } };
        createRoot(document.getElementById('root')).render(React.createElement(AuthContext.Provider, { value: auth }, React.createElement(BrowserRouter, null,
          React.createElement(Routes, null,
            React.createElement(Route, { path: '/workspace/quality-hub', element: React.createElement(QualityHub, {preview: !location.search.includes('mockLive=1')}) }),
            React.createElement(Route, { path: '/choose-workspace', element: React.createElement(ChooseWorkspacePage) }),
            React.createElement(Route, { path: '/workspace/admin', element: React.createElement(WorkspaceSwitcher) })
          ))));`;
    },
    configureServer(instance) {
      instance.middlewares.use(async (request, response, next) => {
        if (!['/workspace/quality-hub', '/workspace/admin', '/choose-workspace'].some(path => request.url?.split('?')[0] === path)) return next();
        const html = await instance.transformIndexHtml(request.url, '<!doctype html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><div id="root"></div><script type="module" src="/@id/virtual:quality-hub-preview"></script></body></html>');
        response.setHeader('Content-Type', 'text/html'); response.end(html);
      });
    },
  }],
  resolve: { alias: { '@': resolve(root, 'src') } },
  cacheDir: resolve(output, 'vite'),
  server: { host: '127.0.0.1', port: 5197, strictPort: true, proxy: {}, watch: null },
});
let browser;
try {
  await server.listen();
  browser = await chromium.launch({ headless: true, channel: 'msedge' });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1050 } });
  const errors = []; const apiRequests = []; let inspected = 0;
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('_api/') || url.pathname.startsWith('/api/')) { apiRequests.push(url.pathname); return route.abort(); }
    if (url.origin !== 'http://127.0.0.1:5197') return route.abort();
    return route.continue();
  });
  const visit = async query => {
    await page.goto(`http://127.0.0.1:5197/workspace/quality-hub?${query}`);
    // A directly opened modal makes the background navigation inert.
    if (new URLSearchParams(query).has('record')) await page.getByRole('dialog').waitFor();
    else await page.getByRole('navigation', { name: 'Quality workspace', exact: true }).waitFor();
    await page.getByText('UI preview', { exact: true }).waitFor();
    await page.evaluate(() => document.fonts.ready);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true, `Page overflow: ${query}`);
    inspected++;
  };
  await visit('mode=executive');
  await page.getByRole('button', { name: 'Expand trend' }).click();
  const trend = page.getByRole('dialog', { name: 'Session quality trend' });
  await trend.locator('[data-trend-period]').first().focus();
  await expect(trend.getByRole('tooltip')).toBeVisible();
  await trend.getByRole('button', { name: 'Close trend', exact: true }).click();
  await visit('mode=executive&page=calls');
  const tracks = page.locator('[role=img]').filter({ has: page.locator('span[title]') });
  await expect(tracks).toHaveCount(4);
  const lengths = await tracks.evaluateAll(nodes => nodes.map(node =>
    [...node.children].reduce((sum, segment) => sum + segment.getBoundingClientRect().width, 0)));
  assert.ok(Math.max(...lengths) > Math.min(...lengths), 'Call bars use a common count scale');
  await visit('mode=executive&page=feedback');
  await expect(page.locator('ol > li')).toHaveCount(8);
  await page.getByLabel('Include (T) forms').click();
  await expect(page.getByLabel('Include (T) forms')).toBeChecked();
  await expect(page.locator('svg[aria-label] text').first()).toHaveText('39');
  await page.getByRole('button', { name: 'Workspaces', exact: true }).click();
  await expect(page.getByRole('menuitem', { name: /Quality Hub/ })).toHaveAttribute('aria-current', 'true');
  await page.screenshot({ path: resolve(output, 'workspace-switcher.png') });
  await page.getByRole('menuitem', { name: /Super Admin/ }).click();
  await expect(page).toHaveURL(/\/workspace\/admin$/);
  await page.getByRole('button', { name: 'Workspaces', exact: true }).click();
  await page.getByRole('menuitem', { name: /Quality Hub/ }).click();
  await expect(page).toHaveURL(/\/workspace\/quality-hub$/);
  await page.getByRole('link', { name: 'LMS workspaces' }).click();
  await page.getByRole('heading', { name: 'Choose your workspace' }).waitFor();
  await page.screenshot({ path: resolve(output, 'workspace-chooser.png'), fullPage: true });
  await page.getByRole('button', { name: /Quality Hub/ }).click();
  await expect(page).toHaveURL(/\/workspace\/quality-hub$/);
  const workspaces = {
    executive: ['overview', 'sessions', 'coverage', 'calls', 'feedback', 'actions'],
    manager: ['today', 'analytics', 'reports', 'calls', 'teaching', 'feedback', 'tickets', 'plans'],
    team: ['iqa', 'calls', 'tickets'],
  };
  for (const width of [390, 768, 1024, 1440, 1920, 2560, 1600]) {
    await page.setViewportSize({width, height: width === 390 ? 844 : 1050});
    for (const [mode, pages] of Object.entries(workspaces)) {
      for (const tab of pages) {
        const query = `mode=${mode}&page=${tab}`;
        await visit(query);
        const content = await page.locator('#quality-hub-content').boundingBox();
        const header = mode === 'manager' ? await page.locator('header').first().boundingBox()
          : await page.locator('header').first().locator(':scope > div').first().boundingBox();
        const gutter = Math.max(12, width * 0.015);
        if (mode === 'manager') {
          const sidebarWidth = width > 960 ? 244 : 0;
          assert.ok(Math.abs(content.x - sidebarWidth) < 1 && Math.abs(content.width - width + sidebarWidth) < 1,
            `Manager workspace width at ${width} on ${query}`);
        } else {
          assert.ok(Math.abs(content.x - gutter) < 1 && Math.abs(content.width - width + 2*gutter) < 1,
            `Workspace width at ${width} on ${query}`);
        }
        assert.ok(Math.abs(header.x - content.x) < 1 && Math.abs(header.width - content.width) < 1,
          `Header alignment at ${width} on ${query}`);
        if (width === 1600) {
          await page.screenshot({ path: resolve(output, `${mode}-${tab}.png`), fullPage: true });
        } else if (tab === 'overview' || (mode === 'manager' && tab === 'feedback') || (mode === 'team' && tab === 'calls')) {
          await page.screenshot({path: resolve(output, `${mode}-${tab}-${width}.png`)});
        }
      }
    }
  }
  await page.setViewportSize({ width: 1440, height: 960 });
  await visit('mode=manager');
  await expect(page.getByRole('heading', { name: 'Today', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Collapse sidebar' }).click();
  await expect(page.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
  assert.equal((await page.locator('#quality-hub-content').boundingBox()).x, 78);
  await page.screenshot({ path: resolve(output, 'manager-sidebar-collapsed.png') });
  await page.getByRole('link', { name: 'Tickets', exact: true }).first().click();
  await expect(page.getByRole('navigation', { name: 'Quality Hub pages' }).getByRole('link', { name: 'Tickets', exact: true }))
    .toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'Expand sidebar' }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await visit('mode=manager');
  const menu = page.getByRole('button', { name: 'Open navigation' });
  await menu.click();
  await expect(page.getByRole('navigation', { name: 'Quality Hub pages' })).toBeVisible();
  await page.screenshot({ path: resolve(output, 'manager-mobile-navigation.png'), fullPage: true });
  await page.getByRole('navigation', { name: 'Quality Hub pages' }).getByRole('link', { name: 'Feedback', exact: true }).click();
  await expect(page.getByRole('navigation', { name: 'Quality Hub pages' })).not.toBeVisible();
  await expect(page.getByRole('button', { name: 'Open navigation' })).toBeFocused();
  inspected += 3;
  for (const sub of ['coaches', 'reports', 'linked', 'team', 'outstanding', 'findings', 'tickets', 'plans']) await visit(`mode=manager&page=reports&sub=${sub}`);
  for (const query of ['mode=manager&page=analytics&tab=human', 'mode=manager&page=analytics&tab=calls', 'mode=manager&page=reports&tab=calls', 'mode=manager&page=feedback&tab=findings']) await visit(query);
  await visit('mode=team&page=iqa&sub=reports');
  await page.getByRole('link', { name: 'Sample Learner 02', exact: true }).click();
  await page.getByRole('dialog').waitFor();
  await page.getByRole('navigation', { name: 'Record details' }).getByRole('link', { name: 'Human review', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('combobox')).toHaveCount(15);
  await page.screenshot({ path: resolve(output, 'mcm-review.png') });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  for (const id of ['sample-call-2', 'sample-feedback-1', 'sample-teaching-1', 'sample-ticket-1', 'sample-plan-1']) {
    await visit(`mode=manager&page=reports&record=${id}`);
    await page.getByRole('dialog').waitFor();
    await page.getByRole('button', { name: 'Close record' }).click();
  }
  await page.setViewportSize({ width: 390, height: 844 });
  for (const query of ['mode=executive&page=overview', 'mode=manager&page=analytics', 'mode=manager&page=reports&sub=reports', 'mode=team&page=calls', 'mode=executive&page=feedback', 'mode=executive&page=sessions', 'mode=manager&page=reports']) {
    await visit(query);
    await page.screenshot({ path: resolve(output, `mobile-${new URLSearchParams(query).get('page')}.png`), fullPage: true });
  }
  assert.deepEqual(apiRequests, [], 'UI preview must not call any backend API');
  // Exercise the normal API path in isolation, without a real account or database.
  const defs = JSON.parse(await (await import('node:fs/promises')).readFile(resolve(root,'src/pages/quality/hub/definitions.json'),'utf8'));
  const sessions = ['PR','MCM'].map((kind,i)=>({
    id:'synthetic-'+kind, kind, date:'2026-10-05', learner:'Example '+kind, programme:'Example course',
    coach:'Coach '+i, matched:true, active:true, transcript:true, state:'Completed', version:defs[kind].version,
    answers:defs[kind].criteria.map((c,j)=>({id:c.id,score:j%2?3:5,rag:j%2?'amber':'green',status:'Example',explanation:'Example answer',limitations:[],evidence:[{id:'cue',sessionId:'synthetic-'+kind,timestamp:'00:02:01',speaker:'Example speaker',text:'Synthetic passage'}]})),
    detailAvailable: true, endedLms: true, nativeLms: true,
    detail: i ? undefined : {sessionId:'synthetic-PR',manager:'Example Manager',learnerEmail:'student@example.test',
      managerEmail:'manager@example.test',cohort:'Autumn',subject:'Example PR · Progress Review 2',reviewer:'Example reviewer',
      attendance:['Learner','Manager','Coach'].map((sessionRole,j)=>({sessionRole,meetingRole:j===2?'Organizer':'Presenter',
        name:['Example PR','Example Manager','Coach 0'][j],seconds:1800,status:'Synced'})),
      calls:[{id:'42',employee:'Example agent',answered:true,date:'3 Oct 2026',duration:'0:35',recordings:['0:31']}]},
    old:{rag:'green',score:4,version:'v1',metrics:[['Original criterion','red']]}
  }));
  const support=[{question:'Example question about coaching support',answer:'Example response'}];
  await page.route('**/coach_api/qms/hub/session/?id=synthetic-MCM', route=>route.fulfill({json:{
    sessionId:'synthetic-MCM',feedback:support,satisfaction:support,assigned:false,planned:'2026-10-05',
    completed:'2026-10-05',status:'completed',learnerEmail:'learner@example.test',cohort:'Example cohort',
    subject:'Example meeting',manager:'Example manager',managerEmail:'manager@example.test',
    actualStart:'2026-10-05T10:00:00Z',actualEnd:'2026-10-05T10:30:00Z',
    attendance:[{name:'Example MCM',sessionRole:'Learner',meetingRole:'Presenter',attended:true,status:'attended',seconds:1800}]
  }}));
  await page.route('**/coach_api/qms/hub/sessions/', route=>route.fulfill({json:{sessions,unmatched:[],start:'2026-10-01'}}));
  await page.route('**/coach_api/qms/hub/actions/', route=>route.fulfill({json:{tickets:[],findings:[],plans:[],signed:[]}}));
  await page.route('**/coach_api/qms/hub/history/', route=>route.fulfill({json:{history:[]}}));
  await page.route('**/coach_api/qms/hub/teaching/', route=>route.fulfill({json:{teaching:[]}}));
  await page.route('**/coach_api/qms/hub/calls/', route=>route.fulfill({json:{calls:[]}}));
  await page.route('**/coach_api/qms/hub/feedback/', route=>route.fulfill({json:{responses:[]}}));
  const timingEvidence = { id: 'actual', sessionId: 'synthetic-PR', sourceReference: 'attendance:example',
    text: '2026-12-09T09:59:08.833000+00:00 to 2026-12-09T10:56:56.634000+00:00' };
  const managerReport = { ...sessions[0], answers: sessions[0].answers.map((answer, index) => index === 0
    ? { ...answer, explanation: 'The review took place one day before the planned date.', evidence: [
      { id: 'planned', sessionId: 'synthetic-PR', sourceReference: 'booking:example', text: '2026-12-10' }, timingEvidence] }
    : index === 1 ? { ...answer, explanation: 'Verified actual duration: 57.7967 minutes.', evidence: [timingEvidence] }
    : answer) };
  const coachingQuotes = [
    'I will start with the monthly workplace project.',
    'We reviewed the customer journey and its main friction points.',
    'I used the previous month as a baseline for the comparison.',
    'What did the comparison tell you about the next step?',
    'The proposed improvement still needs to be evaluated.',
  ];
  const managerCoaching = { ...sessions[1], detail: { sessionId: 'synthetic-MCM' },
    answers: sessions[1].answers.map((answer, index) => index === 2 ? { ...answer, status: 'Yes',
      explanation: 'The learner presented the monthly project and described its workplace application. The coach asked questions about the performance comparison. Reflection on the final outcome remained limited.',
      limitations: ['No presentation slides were supplied.', 'The proposed improvement has not yet been evaluated.'],
      evidence: coachingQuotes.map((text,index) => ({id:'quote-'+index,sessionId:'synthetic-MCM',sourceReference:'transcript:example',
        text,timestamp:`00:0${index+1}:15`,speaker:index===3?'Example coach':'Example learner'})),
    } : answer) };
  const managerReportRoute = route => route.fulfill({json:{sessions:[managerReport,managerCoaching],unmatched:[],start:'2026-10-01'}});
  await page.route('**/coach_api/qms/hub/sessions/', managerReportRoute);
  for (const width of [390, 768, 1440, 1920]) {
    await page.setViewportSize({width, height: width === 390 ? 844 : 1050});
    await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager&page=reports&tab=session&record=synthetic-PR&detail=ai-report');
    const report = page.getByRole('dialog');
    await expect(report.getByRole('region',{name:'Report rating summary'})).toBeVisible();
    await expect(report.getByText('Planned review date')).toBeVisible();
    await expect(report.getByText('9 Dec 2026, 09:59:08 – 10:56:56').first()).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    assert.ok(await report.evaluate(el => el.scrollWidth <= el.clientWidth), 'Manager report overflow at ' + width);
    await report.screenshot({path:resolve(output,'manager-ai-report-'+width+'.png')});
    const target = report.locator('[data-criterion="pr.duration"]');
    if (width <= 1100) await report.getByLabel('Jump to a criterion').selectOption('pr.duration');
    else await report.getByRole('navigation',{name:'Report criteria'}).getByRole('link',{name:/Duration/}).click();
    await expect(target).toHaveAttribute('data-target','true');
    await expect(target.getByRole('heading',{name:'Duration (one Hour)'})).toBeInViewport();
    await expect(target).toContainText('Verified duration: 57 min 48 sec');
    await target.getByText('Evidence guidance',{exact:true}).click();
    await expect(target.getByText(defs.PR.criteria[1].evidenceInstructions,{exact:true})).toBeVisible();
    if (width === 1440) {
      await page.emulateMedia({media:'print'});
      await expect(report.getByRole('navigation',{name:'Report criteria'})).toBeHidden();
      await expect(report.getByText('Planned review date')).toBeVisible();
      await expect(report.locator('[data-criterion]')).toHaveCount(defs.PR.criteria.length);
      await page.pdf({path:resolve(output,'manager-ai-report.pdf'),format:'A4'});
      await page.emulateMedia({media:'screen'});
      await report.getByRole('link',{name:'IQA Review',exact:true}).click();
      const criterion = report.locator('fieldset').filter({has:page.locator('legend').filter({hasText:'Progress and KSB development'})});
      await criterion.getByText('Reference criteria · Evidence guidance',{exact:true}).click();
      const guidance = criterion.locator('details');
      for (const [rating, color] of Object.entries({gold:'rgb(138, 101, 5)',green:'rgb(15, 118, 110)',amber:'rgb(146, 85, 16)',red:'rgb(183, 45, 77)'})) {
        await expect(guidance.locator(`strong[data-rating="${rating}"]`)).toHaveCSS('color',color);
      }
      await guidance.screenshot({path:resolve(output,'manager-rating-guidance.png')});
      inspected++;
    }
    await page.keyboard.press('Escape');
    await expect(report).toHaveCount(0);
    inspected++;
  }
  for (const width of [390,1440]) {
    await page.setViewportSize({width,height:width===390?844:1050});
    await page.goto(`http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager&page=reports&kind=MCM&record=synthetic-MCM&detail=ai-report&criterion=${defs.MCM.criteria[2].id}`);
    const report = page.getByRole('dialog');
    const criterion = report.locator(`[data-criterion="${defs.MCM.criteria[2].id}"]`);
    await expect(criterion.getByRole('heading',{name:defs.MCM.criteria[2].label})).toBeInViewport();
    await expect(criterion.getByRole('region',{name:'Assessment findings'}).getByRole('listitem')).toHaveCount(3);
    await expect(criterion.getByText('No presentation slides were supplied.')).toBeVisible();
    for (const quote of coachingQuotes) await expect(criterion.getByText(quote,{exact:true})).toBeVisible();
    await expect(criterion.getByRole('button',{name:/View quote|Hide quote/})).toHaveCount(0);
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth),'Manager evidence layout overflow');
    await report.screenshot({path:resolve(output,`manager-criterion-findings-${width}.png`)});
    await criterion.locator('blockquote').first().scrollIntoViewIfNeeded();
    await report.screenshot({path:resolve(output,`manager-visible-evidence-${width}.png`)});
    if (width===1440) {
      await page.emulateMedia({media:'print'});
      for (const quote of coachingQuotes) await expect(criterion.getByText(quote,{exact:true})).toBeVisible();
      await page.pdf({path:resolve(output,'manager-criterion-evidence.pdf'),format:'A4'});
      await page.emulateMedia({media:'screen'});
      for (const quote of coachingQuotes) await expect(criterion.getByText(quote,{exact:true})).toBeVisible();
    }
    await report.getByRole('link',{name:'Transcript',exact:true}).click();
    await expect(report.getByText(coachingQuotes[0],{exact:true})).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(report).toHaveCount(0);
    inspected++;
  }
  await page.unroute('**/coach_api/qms/hub/sessions/', managerReportRoute);
  await page.setViewportSize({width:1600,height:1050});
  await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager');
  await expect(page.getByRole('heading',{name:'Today',exact:true})).toBeVisible();
  await expect(page.getByRole('article',{name:'Progress reviews (PR)'})).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.screenshot({path:resolve(output,'manager-live-today.png'),fullPage:true});
  inspected++;
  for(const width of [1600,390]) {
    await page.setViewportSize({width,height:width===390?844:1050});
    await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager&page=analytics');
    await expect(page.getByRole('heading',{name:'Completed AI reports'})).toBeVisible();
    await expect(page.getByRole('combobox',{name:'Coach',exact:true})).toBeHidden();
    await page.getByRole('button',{name:'More filters',exact:true}).click();
    await expect(page.getByRole('combobox',{name:'Coach',exact:true})).toBeVisible();
    await page.getByRole('button',{name:'Fewer filters',exact:true}).click();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),'Live manager analytics overflow');
    await page.screenshot({path:resolve(output,'manager-live-analytics-'+width+'.png'),fullPage:true});
    inspected++;
  }
  for(const width of [390,768,1024,1440,1920]) {
    await page.setViewportSize({width,height:960});
    await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager&page=reports&tab=session&kind=MCM');
    await expect(page.getByRole('heading',{name:'1 session'})).toBeVisible();
    await expect(page.getByText('Monthly quality trend')).toHaveCount(0);
    await expect(page.getByText('Criteria assessed')).toHaveCount(0);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await page.screenshot({path:resolve(output,'manager-list-'+width+'.png'),fullPage:true});
    inspected++;
  }
  await page.setViewportSize({width:2560,height:1440});
  await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=team&page=iqa&status=completed');
  await expect(page.getByRole('heading',{name:'1 session'})).toBeVisible();
  const bounds=await page.locator('#quality-hub-content').boundingBox();
  assert.ok(bounds.width>=2450 && bounds.x<55,'Wide IQA workspace uses the available width');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  await page.screenshot({path:resolve(output,'wide-iqa.png'),fullPage:true});
  await page.getByRole('button',{name:'Expand list'}).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  assert.ok((await page.getByRole('dialog').boundingBox()).width>=2450);
  await page.getByRole('link',{name:'Open PR report'}).click();
  await expect(page.getByRole('heading',{name:'New Criteria · AI suggestions'})).toBeVisible();
  assert.ok((await page.getByRole('dialog',{name:'Example PR'}).boundingBox()).width>=2450);
  inspected+=3;
  for (const width of [1600,390]) {
    await page.setViewportSize({width,height:960});
    await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=executive&page=sessions&coach=Other');
    await page.getByRole('link',{name:'View all completed reports (2)'}).click({timeout:8000});
    await expect(page.getByLabel('AI status')).toHaveValue('completed');
    await expect(page.getByRole('heading',{name:'1 session'})).toBeVisible();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
    await page.screenshot({path:resolve(output,'completed-'+width+'.png'),fullPage:true});
    await page.getByRole('button',{name:'Expand list'}).click();
    const list=page.getByRole('dialog',{name:'All coaches'});
    await list.getByRole('link',{name:'PR',exact:true}).click();
    await expect(list.locator('tbody tr')).toHaveCount(1);
    await expect(list.locator('thead th')).toHaveCount(20);
    await list.screenshot({path:resolve(output,'list-'+width+'.png')});
    const scroll = list.getByRole('region',{name:'Session criteria'});
    await scroll.evaluate(el=>{el.scrollLeft=540});
    await list.getByRole('link',{name:/Evidence for/}).nth(7).click();
    await expect(page.locator('[data-target="true"]')).toBeInViewport();
    await page.keyboard.press('Escape');
    await expect(list).toBeVisible();
    assert.ok(await scroll.evaluate(el=>el.scrollLeft)>0,'Scroll position retained');
    await expect(list.getByRole('link',{name:'All',exact:true})).toHaveCount(0);
    await list.getByRole('link',{name:'MCM',exact:true}).click();
    await expect(list.locator('thead th')).toHaveCount(17);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByRole('link',{name:'Open MCM report'})).toBeVisible();
    inspected+=2;
    for(const kind of ['PR','MCM']){
      await page.getByRole('navigation',{name:'Session list type'}).getByRole('link',{name:kind,exact:true}).click();
      await page.getByRole('link',{name:'Open '+kind+' report',exact:false}).click();
      await expect(page.getByRole('dialog').getByText('Synthetic passage')).toHaveCount(defs[kind].criteria.length);
      const modal=page.getByRole('dialog');
      if (kind === 'PR') {
        await modal.screenshot({path:resolve(output,'session-report-'+width+'.png')});
        for (const name of ['Summary','Calls','Recording & Moments','Transcript','Attendance','IQA Review','History']) {
          await modal.getByRole('navigation').getByRole('link',{name,exact:true}).click();
          await expect(modal.getByRole('navigation').getByRole('link',{name,exact:true})).toHaveAttribute('aria-current','page');
          assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth),name+' overflow');
          if (name==='Attendance') await expect(modal.getByText('Manager',{exact:true})).toBeVisible();
          if (name==='Transcript') await expect(modal.getByText('Synthetic passage')).toHaveCount(1);
          if (name==='Summary'||name==='Attendance') await modal.screenshot({path:resolve(output,'session-'+name+'-'+width+'.png')});
          if(name==='Summary' && width===1600) {
            await page.emulateMedia({media:'print'});
            await expect(page.getByText('1 session',{exact:true})).toBeHidden();
            await expect(modal.getByText('Learner & Contacts')).toBeVisible();
            await page.pdf({path:resolve(output,'summary.pdf'),format:'A4'});
            await page.emulateMedia({media:'screen'});
          }
          inspected++;
        }
      } else {
        await expect(modal.getByText('Learner satisfaction form')).toBeAttached();
        await expect(modal.getByText('Example response')).toBeAttached();
        await modal.getByRole('link',{name:'Summary',exact:true}).click();
        await expect(modal.getByText('Example cohort')).toBeVisible();
        await modal.getByText('View all form answers (1)').click();
        await expect(modal.locator('details').getByText('Example response')).toBeVisible();
        assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth),'LMS summary overflow');
        await modal.screenshot({path:resolve(output,'lms-summary-'+width+'.png')});
        inspected++;
      }
      await page.keyboard.press('Escape');
      inspected++;
    }
  }
  const extra = Array.from({length:6},(_,i)=>{
    const base=sessions[i%2];
    return {...base,id:'example-'+i,learner:'Sample learner '+(i+1),programme:i%2?'Digital Marketing · Level 6':'Project Management · Level 4',
      detail:undefined,coach:'Sample coach '+(i%3+1),date:'2026-10-0'+(4-Math.floor(i/2)),
      answers:i%3?[]:base.answers.map(a=>({...a,evidence:[]})),state:i%3?'Awaiting checks':'Completed'};
  });
  await page.route('**/coach_api/qms/hub/sessions/',route=>route.fulfill({json:{sessions:[...sessions,...extra],unmatched:[],start:'2026-10-01'}}));
  for(const width of [390,768,1024,1440,1920]){
    await page.setViewportSize({width,height:width===390?844:width===768?1024:width===1920?1080:900});
    await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=team&page=iqa');
    const nav=page.getByRole('navigation',{name:'Session list type'});
    await expect(nav).toBeVisible();
    await page.evaluate(()=>document.fonts.ready);
    const grid=page.getByRole('region',{name:'Session criteria'});
    const check=async(kind)=>{
      await expect(nav.getByRole('link',{name:kind,exact:true})).toHaveAttribute('aria-current','page');
      await expect(nav.getByRole('link')).toHaveCount(2);
      await expect(nav.getByRole('link',{name:'All',exact:true})).toHaveCount(0);
      await expect(grid.locator('thead th')).toHaveCount(defs[kind].criteria.length+2);
      await expect(grid.locator('tbody tr')).toHaveCount(4);
      await expect(grid.getByText('Example '+(kind==='PR'?'MCM':'PR'),{exact:true})).toHaveCount(0);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),'page overflow '+width);
      assert.ok(await grid.evaluate(el=>el.scrollWidth>el.clientWidth),'table scroll '+width);
      if(width>=768){
        assert.ok(await grid.evaluate(el=>{
          const cell=el.querySelector('td:nth-child(2)'),x=cell.getBoundingClientRect().x;
          el.scrollLeft=320;
          const sticky=el.scrollLeft>0 && Math.abs(cell.getBoundingClientRect().x-x)<1;
          el.scrollLeft=0;
          return sticky;
        }),'Fixed session details '+width);
      }
      inspected++;
    };
    await check('PR');
    await page.screenshot({path:resolve(output,'page-'+width+'.png'),fullPage:true});
    await nav.getByRole('link',{name:'MCM',exact:true}).click();
    await check('MCM');
    const checkHeaderTooltip = async expanded => {
      const labels = grid.locator('thead [tabindex="0"]');
      const index = await labels.evaluateAll(nodes => nodes.findIndex(node => node.scrollHeight > node.clientHeight + 1));
      assert.ok(index >= 0, 'Fixture contains a truncated column heading');
      const label = labels.nth(index);
      await label.scrollIntoViewIfNeeded();
      const geometry = () => grid.locator('thead th').evaluateAll(nodes => nodes.map(node => {
        const rect = node.getBoundingClientRect(); return [rect.width,rect.height,rect.y];
      }));
      const before = await geometry();
      await label.hover();
      const tooltip = page.getByRole('tooltip');
      await expect(tooltip).toBeVisible();
      await expect(tooltip).toHaveText(await label.textContent());
      assert.deepEqual(await geometry(), before, 'Hover must not move or resize table headings');
      await tooltip.hover();
      await expect(tooltip).toBeVisible();
      await page.screenshot({path:resolve(output,`criterion-tooltip-${expanded?'expanded':'inline'}.png`)});
      await page.keyboard.press('Escape');
      await expect(tooltip).toHaveCount(0);
      if (expanded) await expect(page.getByRole('dialog',{name:'All coaches'})).toBeVisible();
      await label.focus();
      await expect(tooltip).toBeVisible();
      assert.deepEqual(await geometry(), before, 'Keyboard focus must not resize table headings');
      await page.keyboard.press('Escape');
      await expect(tooltip).toHaveCount(0);
      await label.evaluate(node => node.blur());
      inspected++;
    };
    if (width === 1440) await checkHeaderTooltip(false);
    await page.getByRole('button',{name:'Expand list'}).click();
    const list=page.getByRole('dialog',{name:'All coaches'});
    await expect(list).toBeVisible();
    await check('MCM');
    if (width === 1440) await checkHeaderTooltip(true);
    assert.ok(await list.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'expanded overflow '+width);
    await page.screenshot({path:resolve(output,'sessions-'+width+'.png')});
    await nav.getByRole('link',{name:'PR',exact:true}).click();
    await check('PR');
    await list.getByLabel('Search session list').fill('Example PR');
    await expect(grid.locator('tbody tr')).toHaveCount(1);
    await list.getByRole('link',{name:/Evidence for/}).first().click();
    const report=page.getByRole('dialog',{name:'Example PR'});
    await expect(report.locator('[data-target=true]')).toBeInViewport();
    await expect(report.locator('[data-target=true]')).toContainText('00:02:01');
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'report overflow '+width);
    const content=report.getByRole('region',{name:'Session content'});
    const closeButton=report.getByRole('button',{name:'Close record'});
    const detailsNav=report.getByRole('navigation',{name:'Session details'});
    await content.evaluate(el=>el.scrollTop=0);
    await page.screenshot({path:resolve(output,'report-'+width+'.png')});
    const pinned=[report.locator(':scope > header'),closeButton,detailsNav];
    const positions=()=>Promise.all(pinned.map(async el=>(await el.boundingBox()).y));
    const initial=await positions();
    await content.evaluate(el=>el.scrollTop=el.scrollHeight);
    assert.ok(await content.evaluate(el=>el.scrollTop>0),'scrollable report '+width);
    await expect(report.locator('[data-criterion]').last()).toBeInViewport();
    for(const el of pinned) await expect(el).toBeInViewport({ratio:1});
    assert.deepEqual(await positions(),initial,'fixed report controls '+width);
    await page.screenshot({path:resolve(output,'report-bottom-'+width+'.png')});
    await closeButton.click();
    await expect(report).toHaveCount(0);
    await expect(list.getByLabel('Search session list')).toHaveValue('Example PR');
    await list.getByRole('button',{name:'Close session list'}).click();
    await expect(list).toHaveCount(0);
    await expect(grid.locator('tbody tr')).toHaveCount(1);
    inspected++;
  }
  // The list may predate an assessment saved while its report is open.
  const mcm = sessions.find(s => s.kind === 'MCM');
  let revised = false;
  await page.route('**/coach_api/qms/hub/session/?id=synthetic-MCM', route => {
    const answers = mcm.answers.map(a => a.id !== 'mcm.satisfaction' ? a : {
      ...a, score: revised ? 5 : 1, status: revised ? 'Yes' : 'No', rag: revised ? 'green' : 'red',
      evidence: revised ? [{id:'F1', sessionId:mcm.id, sourceReference:'lms-review:curriculum:test:5',
        text:'Example support question. Answer: Agree'}] : [],
    });
    return route.fulfill({json:{sessionId:mcm.id, satisfaction:support,
      assessment:{state:mcm.state, version:mcm.version, answers}}});
  });
  await page.setViewportSize({width:1440,height:960});
  await page.goto('http://127.0.0.1:5197/workspace/quality-hub?mockLive=1&mode=manager&page=reports&tab=session&kind=MCM&record=synthetic-MCM&detail=ai-report&criterion=mcm.satisfaction');
  const item = page.getByRole('dialog').locator('[data-criterion="mcm.satisfaction"]');
  await expect(item).toBeInViewport();
  await expect(item).toContainText('1 / 5 · No');
  revised = true;
  await page.getByRole('button',{name:'Refresh report'}).click();
  await expect(item).toContainText('5 / 5 · Yes');
  await expect(item).toContainText('Reviewed in this assessment');
  await expect(item).not.toContainText('1 / 5 · No');
  await item.screenshot({path:resolve(output,'refreshed-satisfaction.png')});
  await page.getByRole('button',{name:'Close record'}).click();
  await expect(page.getByRole('link',{name:'Satisfaction (Aptem) · Met'}).first()).toBeVisible();
  inspected++;
  assert.deepEqual(apiRequests, [], 'No unmocked backend requests permitted');
  assert.deepEqual(errors, [], 'Browser must not report runtime errors');
  const result = { inspected, runtimeErrors: errors, backendRequests: apiRequests, screenshots: output };
  await writeFile(resolve(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally { await browser?.close(); await server.close(); }
