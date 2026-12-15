// Actual production app, synthetic API contracts, local assigned poster PDF.
// No backend is started. Every request is fulfilled locally or blocked.
// node frontend/scripts/studio-tablet-responsive.mjs before|after BUILD_DIR OUTPUT_DIR POSTER_PDF
import assert from 'node:assert/strict';
import { readFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';

const [phase, buildArg, outputArg, posterArg] = process.argv.slice(2);
assert(['before', 'after'].includes(phase) && buildArg && outputArg && posterArg, 'Supply phase, build, evidence directory and original poster PDF');
const build = resolve(buildArg), output = resolve(outputArg), poster = readFileSync(resolve(posterArg));
mkdirSync(output, { recursive: true });
const origin = 'http://localhost:4179';
const sizes = [[768, 1024], [810, 1080], [820, 1180], [834, 1194], [1024, 768], [1194, 834], [1440, 900], [1920, 1080], [390, 844], [375, 812]];
const types = { '.html': 'text/html', '.js': 'application/javascript', '.mjs': 'application/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2', '.ttf': 'font/ttf' };
const id = '990071';
function fixture(moduleId, cover = true, long = false) {
  const activity = (id, title, type, extra = {}) => ({ id, title, type, isQuiz: type === 'quiz', quizId: type === 'quiz' ? 991 : null,
    status: 'not-started', expectedHours: .5, actualHours: 0, durationMinutes: 15, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
  const activities = [
    ...(cover ? [activity('cover', 'Assigned weekly poster', 'reading', { expectedHours: null, studio: { weeklyRole: 'poster', poster: { url: '/curriculum_api/curriculum/uploads/tablet-fixture/poster.pdf', version: 'original' } } })] : []),
    activity('song', 'The rhythm of effective teamwork', 'song', { sourceContentType: 'song', studio: { weeklyRole: 'song' } }),
    activity('podcast', 'Making better decisions with evidence', 'podcast', { sourceContentType: 'podcast', studio: { weeklyRole: 'podcast' } }),
    activity('book', 'Monitoring performance and managing change', 'reading', { sourceContentType: 'chapter_reading', studio: { weeklyRole: 'chapter_reading' } }),
    activity('slides', 'Performance monitoring: weekly presentation', 'powerpoint', { studio: { weeklyRole: 'teaching_slides' } }),
    activity('read-one', 'Measures that support meaningful decisions', 'reading', { pointNumber: 1 }),
    activity('read-two', long ? 'Communicating performance information across organisational boundaries and geographically distributed stakeholder groups' : 'From evidence to an accountable next action', 'reading', { pointNumber: 1, status: 'completed' }),
    activity('video-one', 'Reading the signals of change', 'video', { pointNumber: 1 }),
    activity('video-two', 'Reviewing outcomes with stakeholders', 'video', { pointNumber: 1 }),
    activity('quiz-one', 'Check your understanding of performance monitoring', 'quiz', { pointNumber: 1 }),
    activity('case-read', 'Case study: responding to a changing delivery plan', 'reading', { sourceContentType: 'case_reading' }),
    activity('case-quiz', 'Case study: choose the next action', 'quiz'),
  ];
  const week = { id: `slot:${moduleId}:9`, moduleId, weekId: 'W9', slotNumber: 9, weekNumber: 9, kind: 'live-session',
    title: long ? 'Week 09 — Communicating performance and organisational change across geographically distributed stakeholder groups' : 'Week 09 — Performance Monitoring and Change',
    startDate: '2026-12-02', endDate: '2026-12-08', status: 'current', progress: 2.04, completedActivities: 1, totalActivities: activities.length,
    attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] };
  const plan = { modules: [{ id: moduleId, title: moduleId.startsWith('MOD-KBC') ? 'Stakeholder Management & Reporting' : 'Risk Management' }], weeks: [week],
    selectedWeek: { weekId: week.id, introduction: 'Your required commitment is 9–10 hours each week, including class attendance. Completing this weekly allocation is vital and sufficient for the planned learning. Additional study can improve your confidence and performance, but it is optional and is not expected.',
      learningOutcomes: [], liveSession: null, summary: { ksbCount: 4, achievedKsbCount: 0, otjhHours: .03, plannedOtjhHours: 8, untimedActivities: 0 }, activities } };
  const points = { weeks: { W9: { moduleId, points: [
    { id: 'point-one', title: 'Making performance information useful', componentIds: ['read-one', 'read-two', 'video-one', 'video-two', 'quiz-one'] },
    { id: 'case-study', title: "Week's case study", componentIds: ['case-read', 'case-quiz'] },
  ] } } };
  return { plan, points, week, activities };
}

async function install(context, data, kind = 'commercial') {
  const unknown = [], starts = [], reads = [];
  await context.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url()), p = url.pathname;
    if (url.origin !== origin) return route.abort('blockedbyclient');
    if (p.endsWith('/tablet-fixture/poster.pdf')) return route.fulfill({ contentType: 'application/pdf', body: poster });
    if (/^\/(?:[^/]+_api|api)\//.test(p)) {
      let json;
      if (p === '/login_api/me/') json = { user: { id: Number(id), subjectId: Number(id), role: 'learner', subjectType: 'learner', learnerType: kind, displayName: 'Alex Morgan', email: 'alex@example.test', permissions: [], hasPassword: true } };
      else if (p === '/login_api/learner-entry/') json = { classification: 'new', required: false, canAccess: true };
      else if (p === '/login_api/announcements/') json = { announcements: [] };
      else if (p === '/curriculum_api/activity/record/') json = { success: true };
      else if (p.endsWith('/first-session/')) json = { access: 'open' };
      else if (p.includes('/studio/') && p.endsWith('/home/')) json = data.plan;
      else if (p.includes('/web-points/')) json = data.points;
      else if (p.includes('/studio-reading/')) {
        if (req.method() === 'POST') starts.push(p); else reads.push(p);
        json = req.method() === 'GET' ? { csrfToken: 'synthetic-only' } : { sessionId: 'tablet-session', trackingToken: 'synthetic-only', timingProtocol: 1, activityKind: 'weekly_reading', activityId: `week:${data.week.moduleId}:W9`, learnerKind: kind, learnerId: id, csrfToken: 'synthetic-only' };
      }
      else if (p.includes('/time-tracking/ownership/')) json = { sessionId: 'tablet-session', verifiedSeconds: 97, weeklySeconds: 97, elapsedMilliseconds: 0, leaseRemainingMilliseconds: 90000, activityName: `Reading of ${data.week.title}` };
      else if (p.includes('/learner-detail/')) {
        const componentId = url.searchParams.get('component_id');
        json = { id, modules: [], week: [], ksbs: [], quizAttempts: [], components: componentId ? [{ componentId, component: 'Assigned quiz', quizMeta: { quizId: 991, questions: 5 }, reflectionRequired: true, ksbMappings: [] }] : [] };
      }
      else if (p.includes('/metrics/')) json = { programme: {}, ksb: {}, otjh: {} };
      else { unknown.push({ path: p, method: req.method() }); return route.fulfill({ status: 503, json: { error: 'Unconfigured isolated request' } }); }
      return route.fulfill({ json });
    }
    if (req.method() !== 'GET') return route.abort();
    const file = resolve(build, `.${decodeURIComponent(p)}`);
    assert(file.startsWith(build + sep), 'Static asset outside build');
    const asset = existsSync(file) && extname(file) ? file : resolve(build, 'index.html');
    return route.fulfill({ contentType: types[extname(asset)] || 'application/octet-stream', body: readFileSync(asset) });
  });
  return { unknown, starts, reads };
}

async function load(page, data, cover = true) {
  await page.goto(`${origin}/studio/week/${data.week.moduleId}/${encodeURIComponent(data.week.id)}`);
  await page.locator('#studio-home-week-title').waitFor();
  await page.getByRole('timer').waitFor();
  if (cover) await page.locator('figure img').waitFor();
  await page.evaluate(() => document.fonts.ready);
  // Visit the complete weekly page, including lazy quiz histories and certificate.
  for (let y = 0; y < await page.evaluate(() => document.body.scrollHeight); y += 500) {
    await page.evaluate(top => window.scrollTo(0, top), y);
    await page.waitForTimeout(40);
  }
  await page.getByRole('button', { name: 'Request Certificate', exact: true }).waitFor();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.clock.pauseAt(new Date('2026-12-14T10:00:10Z'));
  await page.mouse.move(0, 0);
}

async function geometry(page) {
  return page.evaluate(() => {
    const rect = element => { const r = element.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right }; };
    const hero = document.querySelector('.studio-week-hero');
    const image = hero.querySelector('figure img');
    const cards = [...document.querySelectorAll('main[data-reference-week] article')];
    const overflow = [...document.querySelectorAll('main[data-reference-week] :is(h1,h2,h3,h4,p,dt,dd,button,article)')]
      .filter(el => el.getBoundingClientRect().width && !el.closest('nav') && (el.getBoundingClientRect().right > innerWidth + 1 || el.getBoundingClientRect().left < -1))
      .map(el => ({ tag: el.tagName, text: el.textContent.slice(0, 80), ...rect(el) }));
    const essentials = document.querySelector('[aria-labelledby="essentials"]');
    return { width: innerWidth, scrollWidth: document.documentElement.scrollWidth, hero: rect(hero), left: rect(hero.firstElementChild),
      right: hero.children[1] ? rect(hero.children[1]) : null, timer: rect(hero.querySelector('[aria-label="Page time"]')),
      poster: image ? { ...rect(image), naturalRatio: image.naturalWidth / image.naturalHeight } : null,
      figure: image ? rect(image.closest('figure')) : null, essentials: rect(essentials),
      headingSize: parseFloat(getComputedStyle(document.querySelector('h1')).fontSize),
      cards: cards.map(el => ({ id: el.dataset.componentId, ...rect(el) })), overflow };
  });
}

const browser = await chromium.launch({ headless: true });
const results = [];
try {
  for (const [width, height] of sizes) {
    const context = await browser.newContext({ viewport: { width, height }, serviceWorkers: 'block', reducedMotion: 'reduce' });
    const data = fixture('MOD-KBC-PMP-M01-SMR');
    const network = await install(context, data);
    const page = await context.newPage();
    const errors = []; page.on('pageerror', e => errors.push(e.message));
    await page.clock.install({ time: new Date('2026-12-14T10:00:00Z') });
    await load(page, data);
    const layout = await geometry(page);
    writeFileSync(resolve(output, `${width}x${height}-layout.json`), JSON.stringify(layout, null, 2));
    await page.screenshot({ path: resolve(output, `${width}x${height}-hero.png`), animations: 'disabled' });
    if (phase === 'after' && width >= 768 && width < 1280) {
      assert(Math.abs(layout.left.y - layout.right.y) < 1, 'Hero columns must align at top');
      assert(layout.left.width / layout.right.width > 1.45 && layout.left.width / layout.right.width < 1.55, 'Hero must use 60/40 columns');
      assert(Math.abs(layout.timer.width - layout.figure.width) < 1, 'Timer must match poster card width');
      assert(layout.figure.y - layout.timer.bottom <= 17, 'Poster directly below timer');
      assert(layout.essentials.y - layout.hero.bottom <= 26, 'Essentials directly after hero');
      assert(layout.headingSize <= 50, 'Tablet heading too large');
      for (const card of layout.cards) assert(card.width >= 270, `Card too narrow: ${card.id}`);
    }
    assert(Math.abs(layout.poster.width / layout.poster.height - layout.poster.naturalRatio) < .002, 'Poster aspect ratio changed');
    assert(layout.scrollWidth <= width + 1, 'Page horizontal overflow');
    assert.deepEqual(layout.overflow, [], 'Content outside viewport');
    for (const activity of data.activities.filter(a => a.id !== 'cover')) {
      assert.equal(await page.locator(`main article[data-component-id="${activity.id}"]`).count(), 1, `Assigned card missing or duplicated: ${activity.id}`);
    }
    for (let i = 0; i < layout.cards.length; i++) for (const other of layout.cards.slice(i + 1)) {
      const card = layout.cards[i];
      const overlapX = Math.min(card.right, other.right) - Math.max(card.x, other.x);
      const overlapY = Math.min(card.bottom, other.bottom) - Math.max(card.y, other.y);
      assert(overlapX <= 1 || overlapY <= 1, `Overlapping cards: ${card.id}, ${other.id}`);
    }
    assert.deepEqual(await page.locator('main article :is(h3,h4,button)').evaluateAll(elements => elements
      .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
      .map(el => el.textContent)), [], 'Clipped card titles/actions');
    assert.deepEqual(network.unknown, [], 'Unexpected API request');
    assert.deepEqual(errors, [], 'Browser errors');
    await page.screenshot({ path: resolve(output, `${width}x${height}-hero.png`), animations: 'disabled' });
    await page.screenshot({ path: resolve(output, `${width}x${height}-full.png`), fullPage: true, animations: 'disabled' });
    results.push({ viewport: [width, height], ...layout, errors, unknown: network.unknown });
    console.log(`${phase}: ${width}x${height} full page captured and checked`);
    await context.close();
  }
  if (phase === 'after') {
    for (const [moduleId, cover, long, kind] of [['M-RISK', true, true, 'apprenticeship'], ['M-RISK', false, false, 'commercial']]) {
      const context = await browser.newContext({ viewport: { width: 768, height: 1024 }, serviceWorkers: 'block', reducedMotion: 'reduce' });
      const data = fixture(moduleId, cover, long), network = await install(context, data, kind), page = await context.newPage();
      await page.clock.install({ time: new Date('2026-12-14T10:00:00Z') });
      await load(page, data, cover);
      const timer = await page.getByRole('timer').elementHandle();
      const starts = network.starts.length, reads = network.reads.length;
      await page.getByRole('button', { name: 'Required only', exact: true }).click();
      for (const [width, height] of [[1024, 768], [820, 1180], [1194, 834], [768, 1024]]) {
        await page.setViewportSize({ width, height });
        await page.clock.runFor(1000);
        assert(await timer.evaluate(el => el === document.querySelector('[role="timer"]')), 'Orientation replaced the timer');
        assert.equal(await page.getByRole('button', { name: 'Required only', exact: true }).getAttribute('aria-pressed'), 'true');
        const layout = await geometry(page);
        assert(layout.scrollWidth <= width + 1); assert.deepEqual(layout.overflow, []);
      }
      assert.equal(network.starts.length, starts, 'Orientation restarted timing session');
      assert.equal(network.reads.length, reads, 'Orientation reconnected timing engine');
      assert.deepEqual(network.unknown, []);
      await page.getByRole('button', { name: 'All activities', exact: true }).click();
      if (cover) {
        await page.getByRole('button', { name: 'View poster', exact: true }).click();
        await page.getByRole('dialog').waitFor();
        assert.equal(await page.getByRole('link', { name: 'Open original poster' }).getAttribute('href'), '/curriculum_api/curriculum/uploads/tablet-fixture/poster.pdf');
        await page.screenshot({ path: resolve(output, 'poster-dialog.png'), animations: 'disabled' });
        await page.getByRole('button', { name: /^Close Weekly poster/ }).click();
        await page.getByRole('dialog').waitFor({ state: 'detached' });
      }
      await page.screenshot({ path: resolve(output, `risk-${cover ? 'long-content' : 'no-poster'}.png`), fullPage: true, animations: 'disabled' });
      results.push({ moduleId, cover, long, kind, orientationTimerIdentity: 'PASS', starts, reads, filterPreserved: true });
      await context.close();
    }
  }
  writeFileSync(resolve(output, 'results.json'), JSON.stringify(results, null, 2));
} finally { await browser.close(); }
