// Offline production-browser verification. Every API is synthetic; no provider or DB connection.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';
const build = resolve('frontend/.local/studio-rich-build');
const output = resolve('docs/frontend-features/studio-ai-rich-responses/browser'); mkdirSync(output,{recursive:true});
const origin = 'http://localhost:4183';
const evidence = JSON.parse(readFileSync('docs/frontend-features/studio-ai/learner-intelligence/synthetic-evidence.json','utf8'));
const promptCases = evidence.cases;
for (const kind of ['commercial','apprenticeship']) promptCases.push({kind,scenario:'education',prompt:'Explain planning with a comparison table',events:[{type:'delta',text:'## Planning with purpose\n**Start with a clear objective.**\n1. Define the result.\n2. Review the evidence.\n\n| Approach | Benefit |\n| --- | --- |\n| Small milestones | Visible progress |\n| Regular reviews | Earlier feedback |\n\nUse the assigned resource to explore examples. [S1]'},{type:'done',actions:[],sources:[{id:'S1',title:'KBC Book Reading',pointId:'P2',pointTitle:'Learning Point 2',pointNumber:2,reference:'Assigned reading',moduleId:'M1',weekId:'slot:M1:2',physicalWeekId:'W2',componentId:'reading',action:{kind:'activity',componentId:'reading',moduleId:'M1',weekId:'slot:M1:2',label:'Open Reading Room'}}]}]});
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
          {componentId:'A1',component:'Reflection',module:'Project foundations',week:'Week 2',type:'assignment',sessionDate:'2026-12-03',contentAvailable:true},
          {componentId:'A2',component:'Reflection',module:'Marketing principles',week:'Week 4',type:'assignment',sessionDate:'2026-12-04',contentAvailable:true}],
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
        else if (path.includes('/free-courses/')) json = { freeCourses: [] };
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
    page.setDefaultTimeout(15000);
    await page.goto(origin + `/studio/week/${week.moduleId}/${encodeURIComponent(week.id)}`);
    await page.locator('#studio-home-week-title').waitFor();
    await page.bringToFront();
    await page.waitForFunction(() => document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));


    const panel=page.getByRole('dialog',{name:'Studio AI conversation'});
    const ask=async prompt=>{
      if(!await panel.isVisible()) await page.getByRole('button',{name:'Ask Studio AI',exact:true}).click();
      await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
      await page.getByRole('textbox',{name:'Message Studio AI'}).fill(prompt);
      await page.getByRole('button',{name:'Send message'}).click();
      const answer=page.getByRole('article',{name:'Studio AI response'});
      await answer.waitFor();
      await page.getByRole('button',{name:'Send message'}).waitFor();
      assert(!await panel.getByRole('alert').count(),await panel.innerText());
      return answer;
    };
    const capture=async name=>{
      await page.locator('.studio-ai-log').evaluate(el=>{
        const answer=el.querySelector('article[aria-label="Studio AI response"]');
        if(answer) el.scrollTop+=answer.getBoundingClientRect().top-el.getBoundingClientRect().top-12;
      });
      const box=await panel.boundingBox(), size=page.viewportSize();
      assert(box.x>=0&&box.y>=0&&box.x+box.width<=size.width+1&&box.y+box.height<=size.height+1);
      assert(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      await page.screenshot({path:resolve(output,`${kind}-${name}-${size.width}.png`)});
    };
    const timerBefore=await page.getByLabel('Page time',{exact:true}).innerText();
    for(const width of [1440,768,390]) {
      await page.setViewportSize({width,height:width===390?844:1000});
      for(const item of promptCases.filter(c=>c.kind===kind&&(['hours','meetings','certificate','education','monthly'].includes(c.scenario)))) {
        const answer=await ask(item.prompt);
        if(item.scenario==='hours') assert.equal(await answer.getByRole('progressbar').getAttribute('aria-valuenow'),'50');
        if(item.scenario==='education') {
          await answer.getByRole('table').waitFor();
          await answer.getByRole('button',{name:'Open Resource: KBC Book Reading'}).waitFor();
          assert(await answer.getByRole('table').evaluate(table=>getComputedStyle(table.querySelector('th')).backgroundColor===getComputedStyle(table.querySelector('thead')).backgroundColor));
        }
        await capture(item.scenario);
        results.turns.push({kind,width,scenario:item.scenario,response:await answer.innerText()});
      }
      const beforeAI=results.aiRequests;
      const monthly=await ask('What is my monthly submission status in 2026-12?');
      assert.equal(await monthly.getByText('Reflection',{exact:true}).count(),2);
      await monthly.getByText('Project foundations · Week 2').waitFor();
      await monthly.getByText('Marketing principles · Week 4').waitFor();
      assert.equal(results.aiRequests,beforeAI);
      await capture('assignments');
      const readsBefore=results.reads.length, beforeURL=page.url();
      await ask('Please open Monthly Submission');
      assert.equal(results.aiRequests,beforeAI);
      assert.equal(results.reads.slice(readsBefore).filter(r=>/monthly-submission|reflection\/submissions/.test(r.path)).length,0);
      assert.equal(page.url(),beforeURL);
      await capture('navigation');
      await ask('How do I use module navigation?');
      assert(await panel.getByRole('list').count()>0);
      await capture('steps');
      const show=panel.getByRole('button',{name:'Show Module and week navigation'});
      await show.click();
      assert(await page.getByRole('button',{name:'Open Studio navigation',exact:true}).evaluate(el=>el.classList.contains('studio-ai-target')));
      await page.screenshot({path:resolve(output,`${kind}-show-me-${width}.png`)});
      await page.getByRole('button',{name:'Ask Studio AI',exact:true}).click();
      assert((await page.getByRole('article',{name:'Studio AI response'}).innerText()).includes('Module and week navigation'));
    }
    await page.setViewportSize({width:1440,height:1000});
    const educational=await ask('Explain planning with a comparison table');
    await educational.getByRole('button',{name:'Open Resource: KBC Book Reading'}).click();
    await page.waitForURL(/activity=reading/);
    await page.getByRole('button',{name:'Back to Week',exact:true}).first().click();
    await page.waitForURL(url=>!url.searchParams.has('activity'));
    await page.waitForFunction(()=>document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));
    results.navigation.push({kind,sourceConfirmed:true,timerBefore,timerAfter:await page.getByLabel('Page time',{exact:true}).innerText()});
    await page.getByRole('button',{name:'Open Studio account menu'}).click();
    await page.getByRole('button',{name:'Switch to Tab View',exact:true}).click();
    await page.waitForURL(url=>!url.pathname.startsWith('/studio'));
    await page.locator('#welcome-heading').waitFor();
    results.navigation.push({kind,tabView:page.url()});
    assert(!results.interceptedWrites.some(r=>/booking|certificate|submission|complete/.test(r.path)));
    await context.close();
 }
 assert.deepEqual(results.unknown,[]);assert.deepEqual(results.errors,[]);results.status='PASS';
} catch(error){results.status='FAIL';results.failure=error.message;if(activePage&&!activePage.isClosed()){results.failurePage=await activePage.locator('body').innerText();await activePage.screenshot({path:resolve(output,'failure.png')});}throw error;}
finally {writeFileSync(resolve(output,'browser-results.json'),JSON.stringify(results,null,2));await browser.close();}
console.log(JSON.stringify({status:results.status,responses:results.turns.length,aiRequests:results.aiRequests,providerCalls:0}));
