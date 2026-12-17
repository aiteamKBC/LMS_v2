// Production app with entirely synthetic APIs. No backend, database or external traffic.
// node frontend/scripts/studio-ai-visual.mjs frontend/.local/studio-ai-build-check docs/frontend-features/studio-ai/evidence
import assert from 'node:assert/strict';
import { readFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';

const build = resolve(process.argv[2]), output = resolve(process.argv[3]);
const withSources = process.argv.includes('--sources');
assert(existsSync(resolve(build, 'index.html')), 'Build the frontend first');
mkdirSync(output, { recursive: true });
const origin = 'http://localhost:4179', learnerId = '990071';
const types = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2', '.ttf': 'font/ttf' };
const activity = (id, title, type, extra = {}) => ({ id, title, type, isQuiz: false, status: 'not-started', expectedHours: .5,
  actualHours: 0, durationMinutes: 10, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
const activities = [activity('reading-one', 'Understanding stakeholder needs', 'reading', { pointNumber: 1, status: 'completed' }),
  activity('reading-two', 'KBC Book Reading: planning with purpose', 'reading', { pointNumber: 2 }),
  activity('podcast', 'Weekly podcast: making a plan that works', 'audio', { sourceContentType: 'podcast' }),
  activity('tutor', 'Tutor Conversation: explain your approach', 'reading', { pointNumber: 2 })];
const week = { id: 'slot:M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2, weekNumber: 2, kind: 'live-session', title: 'Week 02 — Planning with purpose',
  startDate: '2026-12-14', endDate: '2026-12-20', status: 'current', progress: 25, completedActivities: 1, totalActivities: 4,
  attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] };
const plan = { modules: [{ id: 'M1', title: 'Project foundations' }], weeks: [week], selectedWeek: { weekId: week.id,
  introduction: 'Build your confidence in planning. Explore the Learning Points and apply what you learn to a practical example.',
  learningOutcomes: ['Explain how clear objectives support a useful plan.'], liveSession: null,
  summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: .5, plannedOtjhHours: 2, untimedActivities: 0 }, activities } };
const points = { weeks: { W2: { moduleId: 'M1', points: [
  { id: 'P1', title: 'Understanding the goal', componentIds: ['reading-one'] },
  { id: 'P2', title: 'Planning with purpose', componentIds: ['reading-two', 'tutor'] },
] } } };
const browser = await chromium.launch({ headless: true });
const results = [];
try {
  for (const [name, width, height, kind] of [['desktop', 1440, 1000, 'commercial'], ['tablet', 820, 1180, 'apprenticeship'], ['mobile', 390, 844, 'commercial']]) {
    const context = await browser.newContext({ viewport: { width, height }, serviceWorkers: 'block' });
    const unknown = [], blockedExternal = [], requests = [], errors = [];
    let failAI = false;
    await context.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      if (url.origin !== origin) {
        // Existing index.html fonts/CDN styles are deliberately blocked; Studio
        // ships its own local font assets. Unexpected external hosts still fail.
        blockedExternal.push(url.origin);
        if (!['https://fonts.googleapis.com', 'https://cdnjs.cloudflare.com'].includes(url.origin)) unknown.push(url.origin);
        return route.abort();
      }
      if (/^\/(?:[^/]+_api|api)\//.test(path)) {
        requests.push({ path, method: req.method() });
        let json;
        if (path === '/login_api/me/') json = { user: { id: 990071, subjectId: 990071, role: 'learner', learnerType: kind,
          subjectType: 'learner', displayName: 'Alex Morgan', email: 'alex@example.test', hasPassword: true, permissions: [] } };
        else if (path === '/login_api/learner-entry/') json = { classification: 'new', required: false, canAccess: true };
        else if (path === '/login_api/announcements/') json = { announcements: [] };
        else if (path === '/curriculum_api/activity/record/') json = { success: true };
        else if (path.endsWith('/first-session/')) json = { access: 'open' };
        else if (path.includes('/studio/') && path.endsWith('/home/')) json = plan;
        else if (path.includes('/web-points/')) json = points;
        else if (path.endsWith('/ai/')) {
          if (req.method() === 'GET') json = { csrfToken: 'synthetic-only' };
          else {
            const payload = req.postDataJSON(); assert.deepEqual(payload.selection, { moduleId: 'M1', weekId: 'slot:M1:2' });
            if (failAI) return route.fulfill({ status: 503, json: { error: 'Studio AI is temporarily unavailable. Please retry.' } });
            const events = [{ type: 'status', text: 'Checking your selected week…' },
              { type: 'delta', text: 'You are exploring Planning with purpose in Week 2. Your first reading is complete.\n\nNext, try your assigned KBC Book Reading in Learning Point 2, then use Tutor Conversation to reflect on your approach.' },
              { type: 'done', actions: [{ kind: 'activity', componentId: 'reading-two', moduleId: 'M1', weekId: 'slot:M1:2', label: 'Open Reading Room' }] }];
            if (withSources) {
              events[1].text = 'Inherent risk is assessed before controls; residual risk remains after controls [S1]. The weekly outcomes ask you to explain how planning supports decisions [S2].';
              events[2].sources = [
                { id: 'S1', title: 'KBC Book Reading: planning with purpose', pointId: 'P2', pointTitle: 'Planning with purpose', pointNumber: 2,
                  reference: 'PDF page 3', moduleId: 'M1', weekId: 'slot:M1:2', physicalWeekId: 'W2', componentId: 'reading-two', action: events[2].actions[0] },
                { id: 'S2', title: week.title, pointId: null, pointTitle: null, pointNumber: null,
                  reference: 'Learning outcomes', moduleId: 'M1', weekId: 'slot:M1:2', physicalWeekId: 'W2', componentId: null,
                  action: { kind: 'week', moduleId: 'M1', weekId: 'slot:M1:2', componentId: 'W2', label: 'Open selected week' } },
              ];
            }
            return route.fulfill({ contentType: 'application/x-ndjson', body: events.map(e => JSON.stringify(e)).join('\n') + '\n' });
          }
        } else if (path.includes('/studio-reading/')) json = req.method() === 'GET' ? { csrfToken: 'synthetic-only' }
          : { sessionId: 'synthetic-session', trackingToken: 'synthetic-only', timingProtocol: 1, activityKind: 'weekly_reading',
            activityId: 'week:M1:W2', learnerKind: kind, learnerId, csrfToken: 'synthetic-only' };
        else if (path.includes('/time-tracking/ownership/')) json = { sessionId: 'synthetic-session', verifiedSeconds: 97, weeklySeconds: 97,
          elapsedMilliseconds: 0, leaseRemainingMilliseconds: 90000, activityName: 'Reading of Week 2' };
        else if (path.includes('/metrics/')) json = { programme: {}, ksb: {}, otjh: {} };
        else if (path.includes('/learner-detail/')) json = { id: learnerId, modules: [], week: [], ksbs: [], quizAttempts: [], components: [] };
        else { unknown.push({ path, method: req.method() }); return route.fulfill({ status: 503, json: { error: 'Unconfigured isolated request' } }); }
        return route.fulfill({ json });
      }
      if (req.method() !== 'GET') return route.abort();
      const file = resolve(build, '.' + decodeURIComponent(path));
      assert(file.startsWith(build + sep));
      const asset = existsSync(file) && extname(file) ? file : resolve(build, 'index.html');
      return route.fulfill({ contentType: types[extname(asset)] || 'application/octet-stream', body: readFileSync(asset) });
    });
    const page = await context.newPage(); page.on('pageerror', e => errors.push(e.message));
    await page.goto(origin + '/studio/week/M1/slot%3AM1%3A2');
    await page.locator('#studio-home-week-title').waitFor();
    await page.getByRole('button', { name: 'Ask Studio AI' }).waitFor();
    await page.evaluate(() => document.fonts.ready);
    // Verify separate geometry when the existing Back to Top button appears.
    const maxScroll = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
    if (maxScroll > 900) {
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await page.getByRole('button', { name: 'Back to top' }).waitFor();
      const launcher = await page.getByRole('button', { name: 'Ask Studio AI' }).boundingBox();
      const top = await page.getByRole('button', { name: 'Back to top' }).boundingBox();
      assert(launcher.y + launcher.height <= top.y, 'Launcher overlaps Back to Top');
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.getByRole('button', { name: 'Ask Studio AI' }).click();
    const panel = page.getByRole('dialog', { name: 'Studio AI conversation' });
    await panel.waitFor();
    const box = await panel.boundingBox();
    assert(box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height, 'Panel escapes viewport');
    assert(await page.getByRole('textbox', { name: 'Message Studio AI' }).evaluate(el => el === document.activeElement));
    await page.screenshot({ path: resolve(output, name + '-welcome.png') });
    const before = requests.filter(r => r.path.endsWith('/home/')).length;
    await page.getByRole('button', { name: 'What should I study next?' }).click();
    await page.getByRole('button', { name: 'Open Reading Room' }).waitFor();
    if (withSources) {
      await page.getByRole('button', { name: 'Open Resource: KBC Book Reading: planning with purpose', exact: true }).waitFor();
      assert(await panel.getByText('Learning Point 2 · Planning with purpose · PDF page 3', { exact: true }).isVisible());
    }
    assert(!page.url().includes('activity='), 'Navigation happened without a click');
    assert.equal(requests.filter(r => r.path.endsWith('/home/')).length, before, 'AI reloaded Training Plan');
    await page.screenshot({ path: resolve(output, name + '-response.png') });
    await page.getByRole('button', { name: 'Minimize Studio AI' }).click();
    await page.getByRole('button', { name: 'Ask Studio AI' }).click();
    await page.getByRole('button', { name: 'Open Reading Room' }).waitFor();
    await page.getByRole('button', { name: 'Clear conversation', exact: true }).click(); failAI = true;
    await page.getByRole('button', { name: 'What should I study next?' }).click();
    await page.getByRole('alert').filter({ hasText: 'temporarily unavailable' }).waitFor();
    await page.screenshot({ path: resolve(output, name + '-error.png') });
    failAI = false; await page.getByRole('button', { name: 'Retry question' }).click();
    await page.getByRole('button', { name: 'Open Reading Room' }).waitFor();
    if (withSources) {
      await page.getByRole('button', { name: `Open Resource: ${week.title}`, exact: true }).click();
      assert(!page.url().includes('activity='), 'Week source opened an activity');
      await page.getByRole('button', { name: 'Ask Studio AI' }).click();
    }
    await page.keyboard.press('Escape');
    assert.equal(await panel.count(), 0);
    assert.equal(errors.length, 0, errors.join('\n'));
    results.push({ name, width, height, kind, panel: box, requests: requests.length, unknown, blockedExternal, errors, planFetchesDuringChat: 0, sourceCardsVerified: withSources });
    await context.close();
  }
} finally { await browser.close(); }
writeFileSync(resolve(output, 'visual-results.json'), JSON.stringify(results, null, 2));
assert(results.every(r => r.unknown.length === 0), 'Review unconfigured isolated requests in visual-results.json');
console.log(JSON.stringify(results, null, 2));
