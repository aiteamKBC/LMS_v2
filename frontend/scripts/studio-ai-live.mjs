// Opt-in live browser verification; run backend/scripts/verify_studio_ai_live.py first.
// Only the AI endpoint reaches the loopback ASGI harness. Other LMS APIs are synthetic.
import assert from 'node:assert/strict';
import { readFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';

const build = resolve('frontend/.local/studio-ai-build-check');
const replay = process.argv.includes('--replay');
const evidence = resolve('docs/frontend-features/studio-ai/live-evidence');
const output = replay ? resolve(evidence, 'replay') : evidence;
mkdirSync(output, { recursive: true });
const { plan, points } = JSON.parse(readFileSync(resolve(evidence, 'fixture.json'), 'utf8'));
const origin = 'http://localhost:4179', endpoint = '/learner_api/studio/commercial/990071/ai/';
const types = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2', '.ttf': 'font/ttf' };
const results = { mode: replay ? 'recorded live responses replayed; no new provider requests' : 'live', viewport: { width: 1440, height: 1000 }, authentication: {}, turns: [], errors: [], unknown: [] };
const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: results.viewport, serviceWorkers: 'block' });
let mode = replay ? 'replay' : 'live';
const requests = [];
try {
  const api = context.request;
  const initialCount = (await (await api.get(origin + '/verification/metrics')).json()).requests.length;
  for (const [auth, expected] of [['none', 401], ['other', 404], ['employer', 403]]) {
    const r = await api.get(origin + endpoint, { headers: { 'X-Verification-Auth': auth } });
    assert.equal(r.status(), expected);
    results.authentication[auth] = r.status();
  }
  const csrf = await api.get(origin + endpoint);
  const { csrfToken } = await csrf.json();
  const payload = { selection: { moduleId: 'M1', weekId: 'slot:M1:2' }, messages: [{ role: 'user', content: 'Synthetic test' }] };
  const noCsrf = await api.post(origin + endpoint, { data: payload, headers: { 'X-Verification-Auth': 'learner' } });
  assert.equal(noCsrf.status(), 403); results.authentication.csrfRejected = 403;
  const invalid = await api.post(origin + endpoint, { data: { ...payload, selection: { moduleId: 'M1', weekId: 'slot:M1:99' } },
    headers: { 'X-CSRFToken': csrfToken, 'X-Verification-Auth': 'learner' } });
  assert.equal(invalid.status(), 404); results.authentication.unassignedWeek = 404;
  const missing = await api.post(origin + endpoint, { data: payload, headers: { 'X-CSRFToken': csrfToken, 'X-Verification-Mode': 'missing-config' } });
  assert.equal(missing.status(), 503); results.missingConfiguration = 503;
  assert.equal((await (await api.get(origin + '/verification/metrics')).json()).requests.length, initialCount);

  await context.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    if (url.origin !== origin) {
      if (!['https://fonts.googleapis.com', 'https://cdnjs.cloudflare.com'].includes(url.origin)) results.unknown.push(url.origin);
      return route.abort();
    }
    if (path.endsWith('/ai/')) return route.continue({ headers: { ...req.headers(), 'X-Verification-Mode': mode } });
    if (/^\/(?:[^/]+_api|api)\//.test(path)) {
      requests.push({ path, method: req.method() });
      let json;
      if (path === '/login_api/me/') json = { user: { id: 990071, subjectId: 990071, role: 'learner', learnerType: 'commercial',
        subjectType: 'learner', displayName: 'Synthetic Learner', email: 'synthetic@example.test', hasPassword: true, permissions: [] } };
      else if (path === '/login_api/learner-entry/') json = { classification: 'new', required: false, canAccess: true };
      else if (path === '/login_api/announcements/') json = { announcements: [] };
      else if (path === '/curriculum_api/activity/record/') json = { success: true };
      else if (path.endsWith('/first-session/')) json = { access: 'open' };
      else if (path.includes('/studio/') && path.endsWith('/home/')) json = plan;
      else if (path.includes('/web-points/')) json = points;
      else if (path.includes('/certificates/') && req.method() === 'GET') json = { configured: false, template: null, certificate: null };
      else if (path.includes('/studio-reading/')) json = req.method() === 'GET' ? { csrfToken: 'synthetic-only' }
        : { sessionId: 'synthetic-session', trackingToken: 'synthetic-only', timingProtocol: 1, activityKind: 'weekly_reading',
          activityId: 'week:M1:W2', learnerKind: 'commercial', learnerId: '990071', csrfToken: 'synthetic-only' };
      else if (path.includes('/time-tracking/ownership/')) json = { sessionId: 'synthetic-session', verifiedSeconds: 97, weeklySeconds: 97,
        elapsedMilliseconds: 0, leaseRemainingMilliseconds: 90000, activityName: 'Reading of Week 2' };
      else if (path.includes('/metrics/')) json = { programme: {}, ksb: {}, otjh: {} };
      else if (path.includes('/learner-detail/')) json = { id: '990071', modules: [], week: [], ksbs: [], quizAttempts: [], components: [] };
      else { results.unknown.push({ path, method: req.method() }); return route.fulfill({ status: 503, json: { error: 'Unconfigured synthetic request' } }); }
      return route.fulfill({ json });
    }
    const file = resolve(build, '.' + decodeURIComponent(path));
    assert(file.startsWith(build + sep));
    const asset = existsSync(file) && extname(file) ? file : resolve(build, 'index.html');
    return route.fulfill({ contentType: types[extname(asset)] || 'application/octet-stream', body: readFileSync(asset) });
  });
  const page = await context.newPage();
  page.on('pageerror', e => results.errors.push(e.message));
  await page.goto(origin + '/studio/week/M1/slot%3AM1%3A2');
  await page.locator('#studio-home-week-title').waitFor();
  await page.getByRole('button', { name: 'Ask Studio AI' }).click();
  const panel = page.getByRole('dialog', { name: 'Studio AI conversation' });
  const before = requests.filter(r => r.path.endsWith('/home/')).length;
  const prompts = [
    'Use your tools to confirm my selected week, find the weekly podcast, check its details and offer its open button. The calendar may be on Week 5: which week am I actually viewing? Keep the answer short.',
    'For that same selected week, which activity have I completed? Look up its Learning Points and offer a button to open Learning Point 2. Also find the assigned Tutor Conversation and tell me how it relates to the reading. Keep it short.'
  ];
  for (const [index, prompt] of prompts.entries()) {
    await page.evaluate(() => {
      window.liveSamples = [];
      window.liveObserver?.disconnect();
      window.liveObserver = new MutationObserver(() => {
        const articles = document.querySelectorAll('[aria-label="Studio AI response"]');
        const text = articles[articles.length - 1]?.textContent ?? '';
        if (document.querySelector('button') && text && window.liveSamples.at(-1)?.text !== text)
          window.liveSamples.push({ ms: performance.now(), text, pending: !!Array.from(document.querySelectorAll('button')).find(b => b.textContent === 'Stop') });
      });
      window.liveObserver.observe(document.querySelector('[aria-label="Conversation"]'), { childList: true, subtree: true, characterData: true });
    });
    await page.getByRole('textbox', { name: 'Message Studio AI' }).fill(prompt);
    const started = Date.now();
    await page.getByRole('button', { name: 'Send message' }).click();
    await page.getByRole('button', { name: 'Stop', exact: true }).waitFor();
    await page.getByRole('button', { name: 'Stop', exact: true }).waitFor({ state: 'hidden', timeout: 80000 });
    const samples = await page.evaluate(() => window.liveSamples);
    const text = await page.getByRole('article', { name: 'Studio AI response' }).last().innerText();
    const alert = await page.getByRole('alert').allTextContents();
    results.turns.push({ number: index + 1, browserTotalSeconds: (Date.now() - started) / 1000, text, samples, alert });
    await page.screenshot({ path: resolve(output, `desktop-live-turn-${index + 1}.png`) });
    writeFileSync(resolve(output, 'browser-results.json'), JSON.stringify(results, null, 2));
    assert.equal(alert.length, 0, 'Live answer failed; inspect sanitized provider results');
    assert(samples.filter(s => s.pending && !s.text.includes('Finding your learning context')).length > 1, 'No incremental text observed in browser');
    assert(!page.url().includes('activity=') && !page.url().includes('#'), 'Navigation occurred without click');
    if (!index) {
      assert.match(text, /week\s*(?:\*\*)?0?2/i);
      await page.getByRole('button', { name: 'Open Weekly podcast: making a plan that works', exact: true }).waitFor();
    } else {
      assert.match(text, /Understanding stakeholder needs/i);
      await page.getByRole('button', { name: 'Open Planning with purpose', exact: true }).waitFor();
    }
  }
  assert.equal(requests.filter(r => r.path.endsWith('/home/')).length, before);
  results.noTrainingPlanReload = true;
  await page.getByRole('button', { name: 'Open Planning with purpose', exact: true }).click();
  await page.waitForURL(/#P2$/);
  results.clickedPointDestination = page.url();
  await page.screenshot({ path: resolve(output, 'desktop-point-navigation.png') });
  await page.getByRole('button', { name: 'Ask Studio AI' }).click();
  await page.getByRole('button', { name: 'Clear conversation', exact: true }).click();
  mode = 'provider-error';
  await page.getByRole('button', { name: 'What should I study next?' }).click();
  await page.getByRole('alert').filter({ hasText: 'could not finish' }).waitFor();
  assert(!(await panel.innerText()).includes('SYNTHETIC_PRIVATE_PROVIDER_DETAIL'));
  assert.equal(await panel.getByRole('button', { name: /^Open / }).count(), 0);
  await page.getByRole('button', { name: 'Retry question' }).waitFor();
  results.providerErrorSanitized = true;
  await page.screenshot({ path: resolve(output, 'desktop-provider-error.png') });
  results.providerFailureMatrix = {};
  for (const failure of ['auth', 'rate', 'timeout', 'server']) {
    const r = await api.post(origin + endpoint, { data: payload, headers: { 'X-CSRFToken': csrfToken,
      'X-Verification-Mode': 'provider-error', 'X-Verification-Failure': failure } });
    assert.equal(r.status(), 200); // Headers already sent; error arrives inside NDJSON.
    const events = (await r.text()).trim().split('\n').map(line => JSON.parse(line));
    assert.equal(events.at(-1).type, 'error');
    assert.equal(events.at(-1).message, 'Studio AI could not finish this answer. Please retry.');
    assert(!JSON.stringify(events).includes('SYNTHETIC_PRIVATE_PROVIDER_DETAIL'));
    results.providerFailureMatrix[failure] = 'sanitized error event; zero provider calls';
  }
  results.responsive = [];
  for (const [name, width, height] of [['tablet', 820, 1180], ['mobile', 390, 844]]) {
    await page.setViewportSize({ width, height });
    const box = await panel.boundingBox();
    assert(box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height);
    await page.screenshot({ path: resolve(output, `${name}-provider-error.png`) });
    results.responsive.push({ name, width, height, box });
  }
  assert.equal(results.errors.length, 0);
  assert.equal(results.unknown.length, 0);
  const metrics = await (await api.get(origin + '/verification/metrics')).json();
  assert(metrics.requests.length <= 8);
  results.providerRequestCount = metrics.requests.length;
  results.status = 'PASS';
} catch (error) {
  results.status = 'FAIL';
  results.failure = error.message;
  throw error;
} finally {
  writeFileSync(resolve(output, 'browser-results.json'), JSON.stringify(results, null, 2));
  await browser.close();
  console.log(JSON.stringify({ status: results.status, turns: results.turns.length, requests: results.providerRequestCount, failure: results.failure }));
}
