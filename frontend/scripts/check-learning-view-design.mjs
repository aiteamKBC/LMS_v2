/** Production-bundle visual/interaction check. No backend or external traffic. */
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, mkdir, stat, writeFile } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';

const build = resolve(process.argv[2] || 'out');
const output = resolve(process.argv[3] || '../docs/frontend-features/learning-view-reference/screenshots');
await stat(resolve(build, 'index.html'));
await mkdir(output, { recursive: true });
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.ttf': 'font/ttf' };
const server = createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    if (request.method !== 'GET' || /(?:_api|\/api)\//.test(pathname)) {
      response.writeHead(503).end('No backend is connected to this review server.');
      return;
    }
    const candidate = resolve(build, `.${pathname}`);
    if (!candidate.startsWith(build + sep)) { response.writeHead(403).end(); return; }
    const file = extname(candidate) ? candidate : resolve(build, 'index.html');
    response.writeHead(200, { 'Content-Type': mime[extname(file)] || 'application/octet-stream' });
    response.end(await readFile(file));
  } catch { response.writeHead(404).end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({ headless: true });
const account = { id: 900001, email: 'design-review@example.test', displayName: 'Design Review', role: 'learner', subjectType: 'learner', subjectId: 900001, learnerType: 'commercial', hasPassword: true, lastLoginAt: null, permissions: [], hasLegacyRecord: false };
const report = { rendering: 'Actual production application and router; synthetic API responses', database: 'None; all API requests intercepted', viewports: [], interactions: [], access: [] };

async function contextFor(user = account) {
  const context = await browser.newContext({ reducedMotion: 'reduce', serviceWorkers: 'block' });
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (url.pathname === '/login_api/me/') return user ? json({ user }) : json({ error: 'Not signed in' }, 401);
    if (url.pathname === '/login_api/announcements/') return json({ announcements: [] });
    if (url.pathname === '/login_api/learner-entry/') return json({ classification: 'new', required: false, canAccess: true });
    if (url.pathname.endsWith('/first-session/')) return json({ access: 'open' });
    if (/(?:_api|\/api)\//.test(url.pathname)) return json({ error: 'Out of scope for this isolated page review' }, 503);
    return route.continue();
  });
  return context;
}

try {
  const context = await contextFor();
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  for (const [width, height] of [[1920, 1080], [1920, 950], [1920, 900], [1440, 900], [1440, 760], [1536, 730], [1366, 650], [1024, 768], [768, 1024], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(`${origin}/learning-view`);
    await page.getByRole('heading', { name: 'Choose your learning experience' }).waitFor();
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.querySelectorAll('main img')].map(image => image.decode()));
    });
    const layout = await page.evaluate(() => {
      const rect = element => {
        const r = element.getBoundingClientRect();
        return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom };
      };
      return { width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight,
        cards: [...document.querySelectorAll('main article')].map(rect),
        buttons: [...document.querySelectorAll('main button')].map(rect),
        images: [...document.querySelectorAll('main img')].map(image => ({ loaded: image.complete && image.naturalWidth > 0 })),
        clippedLabels: [...document.querySelectorAll('main li')].filter(element => element.scrollWidth > element.clientWidth + 1).map(element => element.textContent) };
    });
    assert.equal(layout.scrollWidth, width, `${width}: horizontal overflow`);
    assert.equal(layout.cards.length, 2);
    assert.equal(layout.buttons.length, 2);
    assert.ok(layout.images.every(image => image.loaded));
    assert.deepEqual(layout.clippedLabels, []);
    if (width >= 768) {
      assert.ok(Math.abs(layout.cards[0].y - layout.cards[1].y) < 1);
      assert.ok(Math.abs(layout.cards[0].height - layout.cards[1].height) < 1);
      assert.ok(Math.abs(layout.buttons[0].bottom - layout.buttons[1].bottom) < 1);
      assert.ok(layout.scrollHeight <= height, `${width}: unnecessary vertical scroll`);
    } else {
      assert.ok(layout.cards[1].y > layout.cards[0].bottom);
      assert.ok(layout.buttons.every(button => button.width > 300));
    }
    await page.screenshot({ path: resolve(output, `learning-view-${width}x${height}.png`), fullPage: true });
    report.viewports.push(layout);
  }
  assert.deepEqual(errors, [], 'Chooser JavaScript errors');
  for (const [view, destination, key] of [['Tab', '/learner/home', 'Enter'], ['Studio', '/studio', 'Space']]) {
    await page.goto(`${origin}/learning-view`);
    const button = page.getByRole('button', { name: `Continue to ${view} View` });
    await button.waitFor();
    await page.keyboard.press('Tab');
    if (view === 'Studio') await page.keyboard.press('Tab');
    assert.equal(await button.evaluate(element => element === document.activeElement), true);
    await page.screenshot({ path: resolve(output, `learning-view-${view.toLowerCase()}-focus.png`), fullPage: true });
    await page.keyboard.press(key);
    await page.waitForURL(`${origin}${destination}`);
    const preference = await page.evaluate(() => JSON.parse(sessionStorage.getItem('kbc.learning-view')));
    assert.deepEqual(preference, { accountId: String(account.id), view: view.toLowerCase() });
    await page.goBack();
    await page.getByRole('heading', { name: 'Choose your learning experience' }).waitFor();
    await page.reload();
    await page.getByRole('heading', { name: 'Choose your learning experience' }).waitFor();
    assert.deepEqual(await page.evaluate(() => JSON.parse(sessionStorage.getItem('kbc.learning-view'))), preference);
    await page.goForward();
    await page.waitForURL(`${origin}${destination}`);
    report.interactions.push({ view, destination, key, preference, historyAndReload: 'PASS' });
  }
  await context.close();
  for (const role of ['staff', 'admin', 'signed-out']) {
    const restricted = await contextFor(role === 'signed-out' ? null : { ...account, role, subjectType: 'staff', access: '', accessHome: '/access-required' });
    const tab = await restricted.newPage();
    await tab.goto(`${origin}/learning-view`);
    await tab.waitForURL(url => url.pathname !== '/learning-view');
    assert.equal(await tab.getByRole('button', { name: 'Continue to Studio View' }).count(), 0);
    report.access.push({ role, destination: new URL(tab.url()).pathname, chooserDenied: true });
    await restricted.close();
  }
  await writeFile(resolve(output, 'checks.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
