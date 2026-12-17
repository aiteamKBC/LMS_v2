// Offline production-browser verification. Every API is synthetic; no provider or DB connection.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';
const build = resolve('frontend/.local/studio-ai-intelligence-build');
const output = resolve('docs/frontend-features/studio-ai/learner-intelligence/browser'); mkdirSync(output,{recursive:true});
const origin = 'http://localhost:4183';
const evidence = JSON.parse(readFileSync('docs/frontend-features/studio-ai/learner-intelligence/synthetic-evidence.json','utf8'));
const promptCases = evidence.cases;
const materials = [{id:'reading',excerpt:'Synthetic reading: a clear objective helps a team plan its work.'}];
const results = {mode:'offline production build, synthetic APIs, zero provider calls',turns:[],navigation:[],errors:[],unknown:[],interceptedWrites:[],reads:[],aiRequests:0};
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

activities.splice(0, activities.length,
  activity('reading', 'KBC Book Reading', 'reading', {pointNumber: 2, status: 'completed', expectedHours:1}),
  activity('podcast', 'Weekly podcast', 'audio'),
  activity('quiz', 'Knowledge check', 'quiz', {pointNumber:2, isQuiz:true, quizId:1, expectedHours:null}),
  activity('locked', 'Unavailable activity', 'reading', {contentAvailable:false}));
points.weeks.W2.points=[{id:'P2',title:'Learning Point 2',componentIds:['reading','quiz']}];
const browser = await chromium.launch({headless:true});
let activePage;
try {
 for (const [kind,available] of [['commercial',true],['apprenticeship',false]]) {
  const f={pk:990071,kind,plan:structuredClone(plan),points};
  // Both programme identities use isolated fixtures.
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
      if(path.endsWith('/ai/')) {
        if(req.method()==='GET') return route.fulfill({json:{csrfToken:'synthetic-only'}});
        results.aiRequests++;
        const body=req.postDataJSON();
        const prompt=body.messages.at(-1).content;
        const recorded=promptCases.find(c=>c.kind===kind&&c.prompt===prompt);
        assert(recorded,'Unexpected AI request: '+prompt);
        assert(!body.messages.some(m=>m.role==='assistant'&&/Synthetic Coach|accepted.*hours/i.test(m.content)));
        return route.fulfill({contentType:'application/x-ndjson',body:recorded.events.map(e=>JSON.stringify(e)).join('\n')+'\n'});
      }
      if (/^\/(?:[^/]+_api|api)\//.test(path)) {
        if(req.method()==='GET') results.reads.push({kind,path});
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
        else if(path.includes('/monthly-submission/')&&path.endsWith('/dates/')) json={activity_dates:{}};
        else if(path.includes('/monthly-submission/')) json={learner:{id:String(f.pk),name:'Synthetic Learner'},components:[
          {componentId:'A1',component:'Synthetic reflection',type:'assignment',sessionDate:'2026-12-03',contentAvailable:true},
          {componentId:'A2',component:'Revised work',type:'assignment',sessionDate:'2026-12-04',contentAvailable:true}],
          componentMarkingStatus:{},videoProgress:[],componentProgress:[]};
        else if(path.includes('/reflection/submissions/')) json={statuses:[{activityType:'assignment',activityId:'A1',status:'submitted_for_tutor_review',submissionCount:1},
          {activityType:'assignment',activityId:'A2',status:'referred',submissionCount:1}]};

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
    const page = await context.newPage(); activePage=page; page.on('pageerror', e => results.errors.push(e.message));
    await page.goto(origin + `/studio/week/${week.moduleId}/${encodeURIComponent(week.id)}`);
    await page.locator('#studio-home-week-title').waitFor();
    await page.bringToFront();
    await page.waitForFunction(() => document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));

    const timerBefore=await page.getByLabel('Page time',{exact:true}).innerText();
    const homeBefore=homeReads;
    for(const item of promptCases.filter(c=>c.kind===kind)){
      await page.getByRole('button',{name:'Ask Studio AI'}).click();
      await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
      await page.getByRole('textbox',{name:'Message Studio AI'}).fill(item.prompt);
      const started=performance.now(); await page.getByRole('button',{name:'Send message'}).click();
      const answer=page.getByRole('article',{name:'Studio AI response'});
      await answer.getByText(item.events[0].text,{exact:true}).waitFor();
      assert(!page.url().includes('activity='));
      results.turns.push({kind,scenario:item.scenario,prompt:item.prompt,response:await answer.innerText(),browserCompletionMs:Math.round(performance.now()-started),providerRequests:0});
      if(['hours','monthly','certificate'].includes(item.scenario)) await page.screenshot({path:resolve(output,kind+'-'+item.scenario+'.png')});
      await page.getByRole('button',{name:'Minimize Studio AI'}).click();
    }
    assert.equal(homeReads,homeBefore);
    await page.getByRole('button',{name:'Ask Studio AI'}).click();
    await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
    const beforeAI=results.aiRequests; const beforeSubmissionReads=results.reads.length;
    await page.getByRole('textbox',{name:'Message Studio AI'}).fill('What is my monthly submission status in 2026-12?');
    const submissionStarted=performance.now();await page.getByRole('button',{name:'Send message'}).click();
    const monthlyAnswer=page.getByRole('article',{name:'Studio AI response'});
    await monthlyAnswer.getByText(/Synthetic reflection: Submitted for review/).waitFor();
    assert((await monthlyAnswer.innerText()).includes('Revised work: Changes requested'));
    assert.equal(results.aiRequests,beforeAI);
    results.turns.push({kind,scenario:'submission',response:await monthlyAnswer.innerText(),browserCompletionMs:Math.round(performance.now()-submissionStarted),providerRequests:0,httpReads:results.reads.slice(beforeSubmissionReads).filter(r=>/monthly-submission|reflection\/submissions/.test(r.path)).length});
    await page.screenshot({path:resolve(output,kind+'-submission.png')});
    await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
    await page.getByRole('textbox',{name:'Message Studio AI'}).fill('Which activities have I completed?');
    await page.getByRole('button',{name:'Send message'}).click();
    const reading=page.getByRole('button',{name:'Open Reading Room',exact:true});await reading.waitFor();
    assert(!page.url().includes('activity=')); await reading.click();
    await page.waitForURL(/activity=reading/);
    await page.getByRole('button',{name:'Back to Week',exact:true}).first().waitFor();
    await page.screenshot({path:resolve(output,kind+'-confirmed-navigation.png')});
    results.navigation.push({kind,confirmedResource:page.url()});
    await page.getByRole('button',{name:'Back to Week',exact:true}).first().click();
    await page.waitForURL(url=>!url.searchParams.has('activity'));
    await page.waitForFunction(()=>document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));
    results.navigation.push({kind,timerBefore,timerAfter:await page.getByLabel('Page time',{exact:true}).innerText()});
    assert(!results.interceptedWrites.some(r=>/booking|certificate|submission|complete/.test(r.path)));
    await page.getByRole('button',{name:'Open Studio account menu'}).click();
    await page.getByRole('button',{name:'Switch to Tab View',exact:true}).click();
    await page.waitForURL(url=>!url.pathname.startsWith('/studio'));
    await page.locator('#welcome-heading').waitFor();
    results.navigation.push({kind,tabView:page.url()});
    await page.screenshot({path:resolve(output,kind+'-tab-view.png')});
    await context.close();
 }
 assert.equal(results.aiRequests,22);assert.deepEqual(results.unknown,[]);assert.deepEqual(results.errors,[]);results.status='PASS';
} catch(error){results.status='FAIL';results.failure=error.message;if(activePage){results.failurePage=await activePage.locator('body').innerText();await activePage.screenshot({path:resolve(output,'failure.png')});}throw error;}
finally {writeFileSync(resolve(output,'browser-results.json'),JSON.stringify(results,null,2));await browser.close();}
console.log(JSON.stringify({status:results.status,questions:results.turns.length,aiRequests:results.aiRequests}));
