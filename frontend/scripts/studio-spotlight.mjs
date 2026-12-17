// Offline browser verification of the actual presentation helper and stylesheet.
// No application server, database, learner records, provider or network requests.
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import ts from 'typescript';
import { chromium } from '@playwright/test';

const root = resolve('frontend/src/features/studio/ai');
const output = resolve('docs/frontend-features/studio-spotlight/browser');
mkdirSync(output, { recursive: true });
const compiled = ts.transpileModule(readFileSync(resolve(root, 'spotlight.ts'), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const css = readFileSync(resolve(root, 'studioAI.css'), 'utf8');
const browser = await chromium.launch({ headless: true });
const results = [];
try {
  for (const [name, viewport] of [['desktop', { width: 1440, height: 1000 }], ['tablet', { width: 820, height: 1180 }], ['mobile', { width: 390, height: 844 }]]) {
    for (const reducedMotion of ['no-preference', 'reduce']) {
      const context = await browser.newContext({ viewport, reducedMotion, isMobile: name !== 'desktop', hasTouch: name !== 'desktop', serviceWorkers: 'block' });
      const requests = [], errors = [];
      await context.route('**/*', route => { requests.push(route.request().url()); return route.abort(); });
      const page = await context.newPage();
      page.on('pageerror', error => errors.push(error.message));
      await page.setContent(`<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><style>
        :root { --studio-sage-ink: #245C46; } * { box-sizing: border-box; }
        body { margin: 0; background: #f8faf8; font: 16px system-ui; color: #1d3027; }
        header { padding: 24px; background: white; border-bottom: 1px solid #d7e0df; }
        main { padding: 24px; max-width: 780px; margin: auto; }
        .spacer { height: 110vh; } .clip { overflow: hidden; border-radius: 18px; background: white; border: 1px solid #d7e0df; }
        button, input, select { min-height: 48px; padding: 12px; border: 1px solid #c4dcca; border-radius: 12px; font: inherit; }
        button { background: #245c46; color: white; cursor: pointer; } input, select { width: 100%; background: white; }
        .controls { display: grid; gap: 26px; padding: 4px; } .card { border: 1px solid #c4dcca; border-radius: 16px; padding: 24px; background: #e9f3ed; }
        .nested { height: 180px; overflow: auto; margin-top: 28px; border: 1px solid #c4dcca; padding: 12px; }
        .nested-spacer { height: 300px; } dialog { border: 0; border-radius: 16px; padding: 28px; max-width: calc(100vw - 32px); }
        .studio-ai-guide { padding: 14px; background: white; border: 1px solid #c4dcca; border-radius: 12px; font-size: 14px; }
      </style></head><body><header>Studio · Guided learning</header><main>
        <div class="spacer"></div><h1>Your next learning step</h1><div class="clip"><div class="controls">
        <button id="button" data-studio-guide="button">Continue learning</button>
        <select id="dropdown" aria-label="Choose activity" data-studio-guide="dropdown"><option>Reading</option><option>Video</option></select>
        <input id="input" aria-label="Learning note" data-studio-guide="input" placeholder="Your own learning note">
        <article id="card" class="card" tabindex="0" data-studio-guide="card"><h2>Learning Point</h2><p>Explore the assigned learning materials.</p><button id="card-action">Open activity</button></article>
        </div></div><div class="nested"><div class="nested-spacer"></div><button id="nested">Nested control</button><div class="nested-spacer"></div></div>
        <div class="spacer"></div></main><div class="studio-ai-guide">Current step · You control every action</div>
        <dialog id="dialog"><h2>Choose a time</h2><button id="dialog-target">Confirm selection</button></dialog>
      </body></html>`);
      await page.addStyleTag({ content: css });
      await page.addScriptTag({ content: `(function(){const exports = {}; ${compiled}\nwindow.spotlight = exports.highlightGuidanceTarget;})();` });
      await page.evaluate(() => { window.clicks = 0; document.querySelector('#button').addEventListener('click', () => window.clicks++); });
      const show = async id => {
        const before = await page.locator(`#${id}`).evaluate(el => ({ width: el.offsetWidth, height: el.offsetHeight, tabindex: el.getAttribute('tabindex') }));
        await page.evaluate(id => { window.clearSpotlight = window.spotlight(document.getElementById(id)); }, id);
        await page.waitForFunction(id => {
          const el = document.getElementById(id), ring = document.querySelector('.studio-ai-spotlight');
          if (!ring) return false;
          const box = el.getBoundingClientRect(), frame = ring.getBoundingClientRect();
          const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
          return box.top >= 0 && box.bottom <= innerHeight && Math.abs(box.top - frame.top) < 1 && Math.abs(box.left - frame.left) < 1 && (hit === el || el.contains(hit));
        }, id);
        assert.deepEqual(await page.locator(`#${id}`).evaluate(el => ({ width: el.offsetWidth, height: el.offsetHeight, tabindex: el.getAttribute('tabindex') })), before);
        assert.equal(await page.locator('.studio-ai-target').count(), 1);
        assert.equal(await page.locator('.studio-ai-spotlight').count(), 1);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      };
      await show('button');
      assert.equal(await page.evaluate(() => window.clicks), 0);
      const visual = await page.locator('.studio-ai-spotlight').evaluate(el => ({
        pointerEvents: getComputedStyle(el).pointerEvents, shadow: getComputedStyle(el).boxShadow,
        animation: getComputedStyle(el, '::after').animationName, topLayer: el.matches(':popover-open'),
      }));
      assert.equal(visual.pointerEvents, 'none'); assert.notEqual(visual.shadow, 'none'); assert.equal(visual.topLayer, true);
      assert.equal(visual.animation, reducedMotion === 'reduce' ? 'none' : 'studio-ai-spotlight-pulse');
      await page.screenshot({ path: resolve(output, `${name}-${reducedMotion}.png`) });
      await page.locator('#button').click(); assert.equal(await page.evaluate(() => window.clicks), 1);
      await show('dropdown'); await page.locator('#dropdown').selectOption({ label: 'Video' });
      assert.equal(await page.locator('#dropdown').inputValue(), 'Video');
      await show('input'); await page.locator('#input').fill('My synthetic note');
      assert.equal(await page.locator('#input').inputValue(), 'My synthetic note');
      await show('card'); await page.locator('#card-action').click();
      // Geometry changes after lazy content arrives; the spotlight follows without scrolling again.
      await page.evaluate(() => { document.querySelector('h1').style.marginBottom = '65px'; });
      await page.waitForFunction(() => Math.abs(document.querySelector('#card').getBoundingClientRect().top - document.querySelector('.studio-ai-spotlight').getBoundingClientRect().top) < 1);
      await show('nested');
      await page.evaluate(() => { document.querySelector('.nested').scrollTop -= 20; });
      await page.waitForFunction(() => Math.abs(document.querySelector('#nested').getBoundingClientRect().top - document.querySelector('.studio-ai-spotlight').getBoundingClientRect().top) < 1);
      await page.evaluate(() => { window.clearSpotlight(); document.querySelector('#dialog').showModal(); });
      await show('dialog-target'); await page.locator('#dialog-target').click();
      await page.evaluate(() => document.querySelector('#dialog').close());
      await page.waitForFunction(() => !document.querySelector('.studio-ai-spotlight'));
      await show('input'); await page.evaluate(() => window.clearSpotlight());
      assert.equal(await page.locator('.studio-ai-spotlight').count(), 0);
      assert.equal(await page.locator('.studio-ai-target').count(), 0);
      assert.deepEqual(errors, []); assert.deepEqual(requests, []);
      results.push({ name, viewport, reducedMotion, status: 'PASS', controls: ['button', 'dropdown', 'input', 'activity card', 'nested scroller', 'modal dialog'], visual, networkRequests: requests.length });
      await context.close();
    }
  }
} finally {
  await browser.close();
  writeFileSync(resolve(output, 'results.json'), JSON.stringify(results, null, 2));
}
console.log(JSON.stringify({ cases: results.length, results }, null, 2));
