// Offline production-browser verification. Every API is synthetic; no provider or DB connection.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';
const build = resolve('frontend/.local/studio-ai-platform-build');
const output = resolve('docs/frontend-features/studio-ai/platform-correction/browser'); mkdirSync(output,{recursive:true});
const origin = 'http://localhost:4183';
const catalogue = JSON.parse(readFileSync('frontend/src/features/studio/ai/platformCapabilities.json','utf8'));
const materials = [{id:'reading-two',excerpt:'Synthetic reading: a clear objective helps a team plan its work.'}];
const results = {mode:'offline production build, synthetic APIs, zero provider calls',turns:[],navigation:[],errors:[],unknown:[],interceptedWrites:[],aiRequests:0};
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

activities[3] = activity('tutor','Assigned recorded conversation','audio',{pointNumber:2,sourceContentType:'point_narrated',sourceReadingComponentIds:['reading-two']});
activities.push(activity('teams','Live Teams Session','live_session'));
const browser = await chromium.launch({headless:true});
try {
 for (const [kind,available] of [['commercial',true],['apprenticeship',false]]) {
  const f={pk:990071,kind,plan:structuredClone(plan),points};
  f.plan.selectedWeek.activities.find(a=>a.id==='tutor').contentAvailable=available;
  const week=f.plan.weeks[0],moduleTitle=f.plan.modules[0].title;
  const context=await browser.newContext({viewport:{width:1440,height:1000},serviceWorkers:'block'});
  let homeReads=0;const timingSpans=[];
    const detail = { id: String(f.pk), name: 'Synthetic Learner', email: '', phone: '', programme: 'Synthetic verification',
      programmeStatus: 'Active', learnerType: f.kind,
      modules: [moduleTitle], week: [{ module: moduleTitle, week: week.title, moduleId: week.moduleId, weekId: week.weekId }],
      ksbs: [], quizAttempts: [], componentProgress: [], videoProgress: [], evidence: [],
      components: f.plan.selectedWeek.activities.map(a => ({ componentId: a.id, component: a.title, module: moduleTitle,
        week: week.title, moduleId: week.moduleId, weekId: week.weekId, type: a.type, expectedOtjh: .5,
        isQuiz: false, ksbMappingCount: 0, reflectionRequired: false, contentHtml: materials.find(m => m.id === a.id)?.excerpt || '',
        hasReadingContent: a.type === 'reading', audioUrl: a.type === 'audio' ? origin + '/synthetic.wav' : undefined, durationMinutes: 10 })) };
    await context.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      if (url.origin !== origin) return route.abort();
      if(path.endsWith('/ai/')) { results.aiRequests++; return route.fulfill({status:503,json:{error:'AI forbidden in platform verification'}}); }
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
      if (path === '/synthetic.wav') {
        const wav=Buffer.alloc(16044); wav.write('RIFF');wav.writeUInt32LE(16036,4);wav.write('WAVEfmt ',8);wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(8000,24);wav.writeUInt32LE(16000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write('data',36);wav.writeUInt32LE(16000,40);
        return route.fulfill({contentType:'audio/wav',body:wav});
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

    const timerBefore=await page.getByLabel('Page time',{exact:true}).innerText();
    const homeBefore=homeReads;
    for(const feature of catalogue){
      await page.getByRole('button',{name:'Ask Studio AI'}).click();
      const panel=page.getByRole('dialog',{name:'Studio AI conversation'});
      await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
      const prompt='How do I use '+feature.aliases[0]+'?';
      await page.getByRole('textbox',{name:'Message Studio AI'}).fill(prompt);
      const started=performance.now();await page.getByRole('button',{name:'Send message'}).click();
      await page.getByRole('article',{name:'Studio AI response'}).waitFor();
      const response=await page.getByRole('article',{name:'Studio AI response'}).innerText();
      assert(response.includes(feature.purpose));assert(!page.url().includes('activity='));
      results.turns.push({kind,feature:feature.id,prompt,response,browserCompletionMs:Math.round(performance.now()-started),providerRequests:0});
      if(feature.id==='tutor-conversation'){
        const actions=panel.getByRole('button',{name:/Open related Reading Room:/});
        assert.equal(await actions.count(),available?1:0);
        assert(!response.includes('Open: Live Teams'));
        await page.screenshot({path:resolve(output,kind+'-tutor-guidance.png')});
      }
      if(feature.id==='book-mcm'){
        await panel.getByRole('button',{name:'Show Book MCM'}).click();
        assert(await page.getByRole('button',{name:'Book MCM',exact:true}).evaluate(el=>el.classList.contains('studio-ai-target')));
        assert(!results.interceptedWrites.some(r=>/booking|certificate/.test(r.path)));
        await page.screenshot({path:resolve(output,kind+'-highlight.png')});
      } else await page.getByRole('button',{name:'Minimize Studio AI'}).click();
    }
    assert.equal(homeReads,homeBefore);
    await page.getByRole('button',{name:'Ask Studio AI'}).click();
    await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
    await page.getByRole('textbox',{name:'Message Studio AI'}).fill('How can I access Tutor Conversation?');
    await page.getByRole('button',{name:'Send message'}).click();
    if(available){
      await page.getByRole('button',{name:/Open related Reading Room:/}).click();
      await page.waitForURL(/activity=reading-two/);
      await page.getByRole('button',{name:'Listen as you read',exact:true}).click();
      await page.getByRole('tab',{name:'Tutor conversation',exact:true}).click();
      await page.getByRole('tabpanel').waitFor();
      await page.getByRole('tabpanel').locator('audio').waitFor({state:'attached'});
      await page.getByText('Loading your media', {exact:false}).waitFor({state:'hidden'});
      await page.screenshot({path:resolve(output,kind+'-tutor-location.png')});
      results.navigation.push({kind,readingRoom:page.url(),tutorTabSelected:await page.getByRole('tab',{name:'Tutor conversation',exact:true}).getAttribute('aria-selected')});
      await page.getByRole('button',{name:'Back to Week',exact:true}).first().click();
      await page.waitForURL(url=>!url.searchParams.has('activity'));
    }else{
      await page.setViewportSize({width:390,height:844});
      const box=await page.getByRole('dialog',{name:'Studio AI conversation'}).boundingBox();
      assert(box.x>=0&&box.y>=0&&box.x+box.width<=390&&box.y+box.height<=844);
      await page.screenshot({path:resolve(output,kind+'-mobile-unavailable.png')});
      await page.getByRole('button',{name:'Minimize Studio AI'}).click();
      await page.setViewportSize({width:1440,height:1000});
    }
    await page.waitForFunction(()=>document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));
    results.navigation.push({kind,timerBefore,timerAfter:await page.getByLabel('Page time',{exact:true}).innerText()});
    await page.getByRole('button',{name:'Open Studio account menu'}).click();
    await page.getByRole('button',{name:'Switch to Tab View',exact:true}).click();
    await page.waitForURL(url=>!url.pathname.startsWith('/studio'));
    await page.locator('#welcome-heading').waitFor();
    results.navigation.push({kind,tabView:page.url()});
    await page.screenshot({path:resolve(output,kind+'-tab-view.png')});
    await context.close();
 }
 assert.equal(results.aiRequests,0);assert.deepEqual(results.unknown,[]);assert.deepEqual(results.errors,[]);results.status='PASS';
} catch(error){results.status='FAIL';results.failure=error.message;throw error;}
finally {writeFileSync(resolve(output,'browser-results.json'),JSON.stringify(results,null,2));await browser.close();}
console.log(JSON.stringify({status:results.status,questions:results.turns.length,aiRequests:results.aiRequests}));
