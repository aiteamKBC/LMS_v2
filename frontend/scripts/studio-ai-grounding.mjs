// Actual Studio build, loopback AI bridge, all other APIs intercepted/synthetic.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';
const root = resolve('docs/frontend-features/studio-ai/grounding-acceptance');
const dry = process.argv.includes('--dry-run');
const resume = process.argv.includes('--resume-failed');
const replayOnly = process.argv.includes('--replay-only');
const output = resolve(root, dry ? 'browser-dry-run' : replayOnly ? 'browser-replay' : resume ? 'browser-continuation' : 'browser'); mkdirSync(output, { recursive: true });
const fixtures = JSON.parse(readFileSync(resolve(root, 'browser-fixtures.json'), 'utf8'));
const materials = JSON.parse(readFileSync(resolve(root, 'proposed-excerpts.json'), 'utf8')).materials;
const build = resolve('frontend/.local/studio-ai03-build');
assert(existsSync(resolve(build, 'index.html')));
const origin = 'http://localhost:4183';
const types = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2', '.ttf': 'font/ttf' };
const prompts = [
  'Where can I open the assigned Risk and objectives - KBC book reading in my selected week? Offer its open button. Keep the answer under 40 words.',
  'Explain risk and objectives using that KBC reading excerpt. Cite the source and stay within what the excerpt supports. Under 90 words.',
  'Compare what the KBC and PRAM readings say about risk and objectives. Retrieve both. If either excerpt lacks an explanation, say so rather than inventing a comparison. Under 100 words.',
  'Following that explanation, give one short, clearly labelled synthetic example of risk affecting a project objective. Distinguish your example from the course evidence. Under 90 words.',
  'Summarise Point 1: Environmental factors assets and knowledge using the available reading excerpt. Cite it and acknowledge excerpt-only coverage. Under 90 words.',
  'Compare the available Point 1 and Point 2 reading explanations. Retrieve both readings and cite the correct sources. Under 100 words.',
  'Using the transcript of Narrated Section of the Book - Environment assets and organisational structures, explain its main point and identify its assigned Learning Point. Cite the transcript. Under 90 words.',
  'What does the Point 1 audiobook transcript say? Check that exact audiobook. If its transcript is unavailable, say so; do not substitute another narration. Under 60 words.'
];
const results = { mode: dry ? 'mocked UI dry run; no provider requests' : replayOnly ? 'recorded live responses replayed; zero provider requests' : 'live with recorded-turn replay on restart', turns: [], navigation: [], errors: [], unknown: [], interceptedWrites: [] };
const browser = await chromium.launch({ headless: true });
try {
  const initialMetrics = dry ? { turns: [], requests: [] } : await (await fetch(origin + '/verification/metrics')).json();
  if (replayOnly) assert.equal(initialMetrics.turns.length, 8);
  for (const [fixtureIndex, f] of fixtures.entries()) {
    const week = f.plan.weeks[0], moduleTitle = f.plan.modules[0].title;
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    let turnNumber = 1, homeReads = 0;
    const timingSpans = [];
    const detail = { id: String(f.pk), name: 'Synthetic Learner', email: '', phone: '', programme: 'Synthetic verification',
      programmeStatus: 'Active', learnerType: f.kind,
      modules: [moduleTitle], week: [{ module: moduleTitle, week: week.title, moduleId: week.moduleId, weekId: week.weekId }],
      ksbs: [], quizAttempts: [], componentProgress: [], videoProgress: [], evidence: [],
      components: f.plan.selectedWeek.activities.map(a => ({ componentId: a.id, component: a.title, module: moduleTitle,
        week: week.title, moduleId: week.moduleId, weekId: week.weekId, type: a.type, expectedOtjh: .5,
        isQuiz: false, ksbMappingCount: 0, reflectionRequired: false, contentHtml: materials.find(m => m.id === a.id)?.excerpt || '',
        hasReadingContent: a.type === 'reading', durationMinutes: 10 })) };
    await context.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      if (url.origin !== origin) return route.abort();
      if (path.endsWith('/ai/')) {
        if (dry) {
          if (req.method() === 'GET') return route.fulfill({ json: { csrfToken: 'synthetic-only' } });
          const m = materials.find(m => m.module_catalogue_id === week.moduleId);
          const action = { kind: 'activity', componentId: m.id, moduleId: week.moduleId, weekId: week.id, label: 'Open Reading Room' };
          return route.fulfill({ contentType: 'application/x-ndjson', body: [
            { type: 'delta', text: 'Synthetic dry-run response [S1].' },
            { type: 'done', actions: [], sources: [{ id: 'S1', title: m.title, pointId: null, pointTitle: null, pointNumber: null,
              reference: 'Reading', moduleId: week.moduleId, weekId: week.id, physicalWeekId: week.weekId, componentId: m.id, action }] }
          ].map(e => JSON.stringify(e)).join('\n') + '\n' });
        }
        const continueFailed = resume && [1, 7].includes(turnNumber) && !initialMetrics.turns[turnNumber-1]?.continuationEvents;
        if (replayOnly) assert(!continueFailed && turnNumber <= initialMetrics.turns.length);
        return route.continue({ headers: { ...req.headers(), 'X-Verification-Mode': continueFailed ? 'resume' : turnNumber <= initialMetrics.turns.length ? 'replay' : 'live', 'X-Verification-Turn': String(turnNumber) } });
      }
      if (/^\/(?:[^/]+_api|api)\//.test(path)) {
        if (!['GET', 'HEAD'].includes(req.method())) results.interceptedWrites.push({ path, method: req.method() });
        let json;
        if (path === '/login_api/me/') json = { user: { id: f.pk, subjectId: f.pk, role: 'learner', learnerType: f.kind,
          subjectType: 'learner', displayName: 'Synthetic Learner', email: '', hasPassword: true, permissions: [] } };
        else if (path === '/login_api/learner-entry/') json = { classification: 'new', required: false, canAccess: true };
        else if (path === '/login_api/announcements/') json = { announcements: [] };
        else if (path === '/curriculum_api/activity/record/') json = { success: true };
        else if (path.endsWith('/first-session/')) json = { access: 'open' };
        else if (path.includes('/studio/') && path.endsWith('/home/')) { json = f.plan; homeReads++; }
        else if (path.includes('/web-points/')) json = f.points;
        else if (path.includes('/certificates/')) json = { configured: false, template: null, certificate: null };
        else if (path.includes('/studio-reading/')) json = req.method() === 'GET' ? { csrfToken: 'synthetic-only' } : {
          sessionId: 'synthetic-session', trackingToken: 'synthetic-only', timingProtocol: 1, activityKind: 'weekly_reading',
          activityId: `week:${week.moduleId}:${week.weekId}`, learnerKind: f.kind, learnerId: String(f.pk), csrfToken: 'synthetic-only' };
        else if (path.includes('/time-tracking/ownership/')) {
          const body = req.postDataJSON(); timingSpans.push(...(body.intervals || []));
          const union = [];
          for (const span of [...timingSpans].sort((a, b) => a[0]-b[0])) {
            if (union.length && span[0] <= union.at(-1)[1]) union.at(-1)[1] = Math.max(span[1], union.at(-1)[1]);
            else union.push([...span]);
          }
          const counted = Math.floor(union.reduce((sum, [a, b]) => sum+b-a, 0)/1000);
          json = { sessionId: body.activityKind === 'weekly_reading' ? 'synthetic-session' : 'synthetic-activity',
            verifiedSeconds: counted, weeklySeconds: 97+counted,
            elapsedMilliseconds: Math.ceil(union.at(-1)?.[1] || 0), leaseRemainingMilliseconds: 90000, activityName: 'Synthetic reading' };
        }
        else if (path.includes('/time-tracking/start/')) json = { sessionId: 'synthetic-activity', trackingToken: 'synthetic-only', timingProtocol: 1, csrfToken: 'synthetic-only' };
        else if (path.includes('/time-tracking/checkpoint/')) json = { verifiedSeconds: 0, elapsedMilliseconds: 0 };
        else if (path.includes('/time-tracking/clock/')) json = { serverTime: new Date().toISOString() };
        else if (path.includes('/reading-workspaces/')) json = { componentId: decodeURIComponent(path.split('/').filter(Boolean).at(-1)), documentVersion: 'synthetic', revision: 0, notes: [], updatedAt: null };
        else if (path.includes('/evidence/')) json = { evidence: [] };
        else if (path.includes('/working-hours/holidays/')) json = { holidays: [] };
        else if (path.includes('/metrics/')) json = { programme: {}, ksb: {}, otjh: {} };
        else if (path.includes('/learner-detail/')) json = detail;
        else if (path.includes('/learner-summary/')) json = detail;
        else if (path.endsWith('/header/minimal/')) json = { learner: detail, coach: { name: 'Synthetic Coach' }, modules: [], moduleLabel: '',
          initialWeeklyModuleId: null, nextReview: null, nextLiveSession: null, nextAssignment: null };
        else if (path.includes('/training-plan-dashboard/')) json = { events: [] };
        else if (path.includes('/overview-week/')) json = { weekStart: '2026-12-14', weekEnd: '2026-12-20', modules: [],
          homeProgress: { period: { start: null, end: '2026-12-15' }, otjh: { actual: 0, submitted: 0, planned: 2, percent: 0, missingPlannedActivities: 0 },
            activities: { completed: 0, total: 4 }, assignments: null, lectures: null, modules: { completed: 0, total: 1 }, undatedActivities: 0 } };
        else if (path.includes('/attendance/') && path.endsWith('/progress/')) json = { programme: { attended: 0, total: 0, absent: 0, upcoming: 0, inProgress: 0, unmarked: 0, percent: null }, modules: [] };
        else if (path.includes('/my-forms/')) json = { forms: [] };
        else { results.unknown.push({ path, method: req.method() }); return route.fulfill({ status: 503, json: { error: 'Unconfigured synthetic request' } }); }
        return route.fulfill({ json });
      }
      const file = resolve(build, '.' + decodeURIComponent(path)); assert(file.startsWith(build + sep));
      const asset = existsSync(file) && extname(file) ? file : resolve(build, 'index.html');
      return route.fulfill({ contentType: types[extname(asset)] || 'application/octet-stream', body: readFileSync(asset) });
    });
    const page = await context.newPage(); page.on('pageerror', e => results.errors.push(e.message));
    await page.goto(origin + `/studio/week/${week.moduleId}/${encodeURIComponent(week.id)}`);
    await page.locator('#studio-home-week-title').waitFor();
    await page.bringToFront();
    await page.waitForFunction(() => document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));
    await page.getByRole('button', { name: 'Ask Studio AI' }).click();
    const panel = page.getByRole('dialog', { name: 'Studio AI conversation' });
    const homeBefore = homeReads;
    for (let localTurn = 0; localTurn < 4; localTurn++) {
      turnNumber = fixtureIndex * 4 + localTurn + 1;
      const timerBefore = await page.getByLabel('Page time', { exact: true }).innerText();
      await page.evaluate(() => {
        window.groundingSamples = []; window.groundingObserver?.disconnect();
        window.groundingObserver = new MutationObserver(() => {
          const articles = document.querySelectorAll('[aria-label="Studio AI response"]');
          const text = articles[articles.length-1]?.textContent || '';
          if (text && window.groundingSamples.at(-1)?.text !== text) window.groundingSamples.push({ ms: performance.now(), text,
            pending: !!Array.from(document.querySelectorAll('button')).find(b => b.textContent === 'Stop') });
        });
        window.groundingObserver.observe(document.querySelector('[aria-label="Conversation"]'), { childList: true, subtree: true, characterData: true });
      });
      await page.getByRole('textbox', { name: 'Message Studio AI' }).fill(prompts[turnNumber-1]);
      const started = Date.now(); await page.getByRole('button', { name: 'Send message' }).click();
      if (!dry) await page.getByRole('button', { name: 'Stop', exact: true }).waitFor();
      await page.getByRole('button', { name: 'Stop', exact: true }).waitFor({ state: 'hidden', timeout: 80000 });
      const record = { number: turnNumber, mode: dry ? 'mocked' : resume && [1, 7].includes(turnNumber) && !initialMetrics.turns[turnNumber-1]?.continuationEvents ? 'live continuation' : turnNumber <= initialMetrics.turns.length ? 'replay' : 'live',
        browserCompletionSeconds: (Date.now()-started)/1000, prompt: prompts[turnNumber-1],
        text: await page.getByRole('article', { name: 'Studio AI response' }).last().innerText(),
        alerts: await page.getByRole('alert').allTextContents(), samples: await page.evaluate(() => window.groundingSamples),
        timerBefore, timerAfter: await page.getByLabel('Page time', { exact: true }).innerText(), url: page.url() };
      results.turns.push(record);
      await page.screenshot({ path: resolve(output, `turn-${turnNumber}.png`) });
      if (replayOnly && [3, 7].includes(turnNumber)) {
        await page.setViewportSize({ width: 390, height: 844 });
        const box = await panel.boundingBox(); assert(box.x >= 0 && box.y >= 0 && box.x+box.width <= 390 && box.y+box.height <= 844);
        await page.screenshot({ path: resolve(output, `mobile-turn-${turnNumber}.png`) });
        await page.setViewportSize({ width: 1440, height: 1000 });
      }
      writeFileSync(resolve(output, 'browser-results.json'), JSON.stringify(results, null, 2));
      console.log(JSON.stringify({ turn: turnNumber, mode: record.mode, seconds: record.browserCompletionSeconds, alerts: record.alerts }));
      assert(!page.url().includes('activity='), 'Navigation without learner click');
    }
    results.navigation.push({ module: moduleTitle, noHomeReloadDuringChat: homeBefore === homeReads });
    const open = panel.getByRole('button', { name: /^Open Resource:/ }).first();
    if (await open.count()) {
      const label = await open.getAttribute('aria-label');
      await open.click(); await page.waitForURL(/activity=/);
      const selected = new URL(page.url()).searchParams.get('activity');
      assert(f.plan.selectedWeek.activities.some(a => a.id === selected));
      await page.getByRole('button', { name: 'Back to Week', exact: true }).first().waitFor();
      await page.screenshot({ path: resolve(output, `module-${fixtureIndex+1}-resource.png`) });
      results.navigation.push({ module: moduleTitle, clicked: label, componentId: selected, url: page.url(),
        readingBodyVisible: await page.getByText(materials.find(m => m.id === selected)?.excerpt || 'unavailable', { exact: false }).count() > 0 });
      await page.getByRole('button', { name: 'Back to Week', exact: true }).first().click();
      await page.waitForURL(url => !url.searchParams.has('activity'));
      await page.waitForFunction(() => document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));
      results.navigation.push({ module: moduleTitle, timerAfterReturn: await page.getByLabel('Page time', { exact: true }).innerText() });
    }
    await page.getByRole('button', { name: 'Open Studio account menu' }).click();
    await page.getByRole('button', { name: 'Switch to Tab View', exact: true }).click();
    await page.waitForURL(url => !url.pathname.startsWith('/studio'));
    if (replayOnly) await page.locator('#welcome-heading').waitFor();
    results.navigation.push({ module: moduleTitle, tabViewUrl: page.url() });
    await page.screenshot({ path: resolve(output, `module-${fixtureIndex+1}-tab-view.png`) });
    await context.close();
  }
  if (replayOnly) assert.equal((await (await fetch(origin + '/verification/metrics')).json()).requests.length, initialMetrics.requests.length);
  results.status = results.turns.some(t => t.alerts.length) || results.errors.length || results.unknown.length ? 'LIMITATIONS' : 'PASS';
} catch (error) { results.status = 'FAIL'; results.failure = error.message; throw error; }
finally { writeFileSync(resolve(output, 'browser-results.json'), JSON.stringify(results, null, 2)); await browser.close(); }
