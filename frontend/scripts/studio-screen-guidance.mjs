// Offline production-browser verification. Every API is synthetic; no provider or DB connection.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { resolve, extname, sep } from 'node:path';
import { chromium } from '@playwright/test';
const build = resolve('frontend/.local/studio-guidance-build');
const output = resolve('docs/frontend-features/studio-screen-guidance/browser'); mkdirSync(output,{recursive:true});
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
activities.push(activity('QUIZ','Synthetic practice quiz','quiz',{isQuiz:true,quizId:17,pointNumber:2}));
activities.push(activity('teams','Live Teams Session','live_session'));
const browser = await chromium.launch({headless:true});
let lastPage;
try {
 for (const [kind,available] of [['commercial',true],['apprenticeship',true]]) {
  const f={pk:990071,kind,plan:structuredClone(plan),points};
  f.plan.selectedWeek.activities.find(a=>a.id==='tutor').contentAvailable=available;
  const week=f.plan.weeks[0],moduleTitle=f.plan.modules[0].title;
  let draft = null, topicSelected = false, completed = false;
  let meeting={id:'mcm-1',eventKey:'mcm-1',title:'Monthly Coaching Meeting',source:'mcr',type:'coaching',sequence:1,status:'not-scheduled',date:'2026-12-16',targetDate:'2026-12-16',scheduledDate:null,scheduledTime:null,durationMinutes:60,coachName:'Synthetic Coach',coachEmail:'coach@example.test',meetingProvider:'',meetingLink:'',notes:''};
  let logMonth={month:'2026-11',source:'lms',is_open:false,status:'awaiting_signature',row_count:0,planned_hours:1,actual_hours:1,not_accepted_hours:0,training_plan_target:1,student_signature:null,coach_signature:null,pending_revisions:0,can_complete:false,source_finalization:null,rows:[],snapshot_digest:'synthetic-only'};
  const activitySessions=new Map();
  let activeSession, certificateEligible=false, certificateIssued=false;
  const certificateTemplate={id:2,version:3,title:'Weekly achievement',bodyText:'has completed the required learning for',layoutConfig:{showQr:true,showCertificateNumber:true,decorationStyle:'classic'}};
  const certificate={id:1,certificateNumber:'SYNTHETIC',verificationToken:'synthetic-token',issuedAt:'2026-12-15',progressPercent:100,snapshot:{certificateTitle:certificateTemplate.title,learner:{name:'Synthetic Learner'},moduleTitle:'Planning with purpose',layoutConfig:certificateTemplate.layoutConfig}};

  const reviewEvent={id:'review-1',eventKey:'review-1',title:'Progress review',source:'progress-review',type:'review',reviewTypeCode:'progress_review',sequence:1,status:'awaiting-signature',date:'2026-12-16',targetDate:'2026-12-16',scheduledDate:'2026-12-16',scheduledTime:'11:00',durationMinutes:60,coachName:'Synthetic Coach',coachEmail:'',meetingProvider:'',meetingLink:'',notes:'',reviewResponses:{},reviewTemplateId:'template-1',reviewInstanceId:'instance-1',learnerSigned:false};
  let review={manualOverride:null,instance:{id:'instance-1',reviewTemplateId:'template-1',learnerId:f.pk,programmeId:'programme-1',occurrenceNumber:1,targetDate:'2026-12-16',status:'awaiting-signature',startedAt:null,completedAt:null},template:{id:'template-1',name:'Progress review',reviewTypeCode:'progress_review',signatures:{advisor:true,participant:true,employer:false,referrer:false},visibleTo:{advisor:true,participant:true,employer:false,referrer:false},recurrence:{interval:12,unit:'weeks'},notifications:{},allowEditingPriorDays:0},sections:[],signatures:{advisor:{required:true,signed:true},participant:{required:true,signed:false},employer:{required:false,signed:false},referrer:{required:false,signed:false}}};


  const paragraph = 'I reviewed the synthetic project plan and identified practical improvements with the team while explaining how the evidence supports my learning and future development.';
  const seeded = { status:'draft', assignmentAnswer:'', whatYouLearned:paragraph, businessImpact:paragraph, actualTimeHours:'1',
    monthlyAssignment:{version:2,month:'2026-12',step:0,understood:paragraph,gainedSkills:paragraph,evidence:[],claims:[{code:'K1',explanation:paragraph,evidenceIds:[]}],
      plannedReviewed:true,newKnowledge:true,newSkills:true,sharingConsent:true,paidHours:true,timeEntries:[{topic:'Synthetic project',hours:'1',date:'2026-12-14'}],
      lmsReflection:paragraph,integratedReflection:paragraph,careerImpact:paragraph,jobImpact:paragraph,employerImpact:paragraph,employerBenefit:true,actionPlan:paragraph,epaPreparedness:paragraph,
      meetingKey:'synthetic-meeting',slides:[],presentationReviewed:true,presentationToken:'synthetic-only'} };
  const assignment = {componentId:'ASSIGN',component:'Monthly planning assignment',type:'assignment',monthlyAssignment:true,moduleId:'M1',module:moduleTitle,weekId:'W2',week:week.title,sessionDate:'2026-12-14',expectedOtjh:2,
    assignmentBrief:'Describe your own planning experience.',assignmentTopics:[{id:'1',name:'Planning task',question:'Describe your own planning experience.',instructions:'Review your work through all eight sections.',resources:[]}],ksbMappings:[{code:'K1',description:'Apply planning knowledge'}]};
  const session={sessionId:'synthetic-activity',trackingToken:'synthetic-only',timingProtocol:1,csrfToken:'synthetic-only',startedAt:'2026-12-15T12:00:00Z',countingMode:'visible_page',persistent:true,savedSeconds:0,learnerKind:kind,learnerId:String(f.pk),activityKind:'component',activityId:'ASSIGN'};
  activeSession=session;
  const context=await browser.newContext({viewport:{width:1440,height:1000},serviceWorkers:'block'});
  let homeReads=0;const timingSpans=[];
    const detail = { id: String(f.pk), name: 'Synthetic Learner', email: '', phone: '', programme: 'Synthetic verification',
      programmeStatus: 'Active', learnerType: f.kind,
      modules: [moduleTitle], week: [{ module: moduleTitle, week: week.title, moduleId: week.moduleId, weekId: week.weekId }],
      ksbs: [{code:'K1',description:'Apply planning knowledge'}], quizAttempts: [], componentProgress: [], videoProgress: [], evidence: [],
      components: f.plan.selectedWeek.activities.map(a => ({ componentId: a.id, component: a.title, module: moduleTitle,
        week: week.title, moduleId: week.moduleId, weekId: week.weekId, type: a.type, expectedOtjh: .5,
        isQuiz: false, ksbMappingCount: 0, reflectionRequired: false, contentHtml: materials.find(m => m.id === a.id)?.excerpt || '',
        hasReadingContent: a.type === 'reading', audioUrl: a.type === 'audio' ? origin + '/synthetic.wav' : undefined, durationMinutes: 10 })) };
    detail.components.push(assignment); Object.assign(detail.components.find(c=>c.componentId==='QUIZ'),{isQuiz:true,quizMeta:{quizId:17},reflectionRequired:true});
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
        else if (path.includes('/monthly-submission/') && path.endsWith('/dates/')) json={activity_dates:{ASSIGN:{date:'2026-12-14',date_source:'plan',date_needs_review:false,week_end:'2026-12-20'}}};
        else if (path.includes('/monthly-submission/') && path.includes('/assignments/')) json=assignment;
        else if (path.includes('/monthly-submission/')) json={learner:{id:String(f.pk),name:'Synthetic Learner'},components:[assignment],componentMarkingStatus:{},videoProgress:[],componentProgress:[]};
        else if (path === '/learner_api/reflection/submissions/') {
          if(req.method()==='POST') { const body=req.postDataJSON(); if(body.selectAssignmentTopic){topicSelected=true;draft=structuredClone(seeded);}else draft={...draft,...body,status:completed?'submitted_for_tutor_review':'draft'}; json={id:'synthetic-draft',status:draft.status}; }
          else if(url.searchParams.get('view')==='topics') json={topics:topicSelected?[{topicId:'1',status:completed?'submitted_for_tutor_review':'draft',elapsedSeconds:120}]:[]};
          else if(url.searchParams.has('activityId')) json={submission:draft};
          else json={statuses:[]};
        }
        else if(path==='/learner_api/reflection/assignment/check/') { const body=req.postDataJSON(); json={checks:['answer','learning','evidence','ksbs','planned','declarations','hours','reflection','benefit','impact','action','meeting','presentation'].map(key=>({key,label:'Synthetic check '+key,passed:key!=='answer'||body.assignmentAnswer.trim().split(/\s+/).length>=120}))}; }
        else if(path==='/learner_api/components/ASSIGN/complete/') { completed=true;draft.status='submitted_for_tutor_review'; json={record:{kind:'component',componentType:'assignment',componentId:'ASSIGN',attempt:1,submittedAt:'2026-12-15T12:00:00Z',timeTaken:'01:00:00',passed:true},componentTitle:assignment.component,componentType:'assignment',module:moduleTitle,week:week.title}; }
        else if(path.includes('/monthly-logs/')) { if(path.endsWith('/sign/')) logMonth={...logMonth,status:'student_signed',student_signature:{signed_at:'2026-12-15T12:00Z',signer_name:'Synthetic Learner',url:'/synthetic-signature.png'}};
          json=/\/2026-11\//.test(path)?logMonth:{learner:{id:f.pk,name:'Synthetic Learner',programme:'Synthetic programme',coach_name:'Synthetic Coach'},months:[logMonth],total_months:1,completed_months:0,read_only:false,csrf_token:'synthetic-only'}; }
        else if(/^\/learner_api\/components\/(reading-two|tutor)\/complete\/$/.test(path)) json={record:{componentId:path.split('/')[3],timeTaken:'00:00:02',countedSeconds:2}};
        else if(path.endsWith('/events/review-1/review/')) json=review;
        else if(path.endsWith('/events/review-1/sign/')) {review.signatures.participant={required:true,signed:true,signedName:'Synthetic Learner',signedAt:'2026-12-15T12:00:00Z',signature:req.postDataJSON().signature};json={event:{...reviewEvent,learnerSigned:true}};}
        else if(path.endsWith('/artifacts/')) json={recordings:[],transcripts:[],attendanceReports:[]};
        else if(path.includes('/calendar-connections/')) json={connections:[]};
        else if(path.endsWith('/coach-availability/')) json={times:['09:00','10:00']};
        else if(path.endsWith('/book/')) {meeting={...meeting,status:'scheduled',...req.postDataJSON()};json={event:meeting};}
        else if(path==='/login_api/me/signature/') json={signature:'',savedAt:''};
        else if(path==='/learner_api/quizzes/17/') json={id:17,title:'Synthetic practice quiz',duration:null,questions:[{id:1,text:'Synthetic test question',type:'single_choice',points:1,answers:[{id:10,text:'Synthetic option A'},{id:11,text:'Synthetic option B'}]}]};
        else if(path.includes('/meeting-attendance/')) json={sessions:[],today:'2026-12-15',timeZone:'Europe/London',csrfToken:'synthetic-only'};
        else if(path==='/learner_api/quizzes/17/reading/') json={completed:true,material:{title:'Synthetic saved revision',sections:[],keyTakeaways:[]}};
        else if(path==='/learner_api/quizzes/17/submit/') json={attempt:{quizId:17,attempt:1,grade:1,passed:true,achievedScore:1,totalScore:1,timeTaken:'00:05',verifiedSeconds:5},grade:1,passed:true,achievedScore:1,totalScore:1,earned:1,possible:1,breakdown:[]};
        else if(path.includes('/learner-detail/') && url.searchParams.get('content')==='studio-quiz') json={...detail,components:detail.components.filter(c=>c.componentId==='QUIZ')};
        else if(path.endsWith('/first-session/')) json={access:'open'};
        else if(path.includes('/calendar/') || path.includes('/review-sessions/')) json={learner:{id:f.pk,kind:f.kind},events:[meeting,reviewEvent],bookingCalendar:{today:'2026-12-15',coveredYears:[2026],bankHolidays:[]}};
        else if(path.includes('/extra-activities/')) json={activities:[]};
        else if(path.includes('/review-history/')) json={learnerId:f.pk,category:'monthly-coaching',reviews:[]};
        else if(path.includes('/assignment-hours/')) json={dailyTotals:{},entries:[],days:[]};
        else if (path === '/curriculum_api/activity/record/') json = { success: true };
        else if (path.endsWith('/first-session/')) json = { access: 'open' };
        else if (path.includes('/studio/') && path.endsWith('/home/')) { json = f.plan; homeReads++; }
        else if (path.includes('/web-points/')) json = f.points;
        else if (path.includes('/certificates/')) {
          if(path.includes('/verify/')) json={valid:true,certificate};
          else if(path.endsWith('/template/')) json={configured:true,template:certificateTemplate,csrfToken:'synthetic-only'};
          else {if(path.endsWith('/issue/'))certificateIssued=true;json={configured:true,template:certificateTemplate,certificate:certificateIssued?certificate:null,eligibility:{eligible:certificateEligible,progressPercent:100,trackableDone:6,trackableTotal:6,missing:[]}};}
        }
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
          json = { sessionId: body.activityKind === 'weekly_reading' ? 'synthetic-session' : activitySessions.get(body.activityId)?.sessionId,
            verifiedSeconds: counted, weeklySeconds: 97+counted,
            elapsedMilliseconds: Math.ceil(union.at(-1)?.[1] || 0), leaseRemainingMilliseconds: 90000, activityName: 'Synthetic reading' };
        }
        else if (path.includes('/time-tracking/start/')) {const body=req.postDataJSON();activeSession={...session,...body,sessionId:'synthetic-'+body.activityId,trackingToken:'synthetic-token-'+body.activityId};activitySessions.set(body.activityId,activeSession);json=activeSession;}
        else if (path.includes('/time-tracking/checkpoint/')) json = {...activitySessions.get(req.postDataJSON().activityId),savedSeconds:0,elapsedMilliseconds:0};
        else if (path.includes('/time-tracking/clock/')) json = { serverTime: new Date().toISOString() };
        else if (path.includes('/reading-workspaces/')) json = { componentId: decodeURIComponent(path.split('/').filter(Boolean).at(-1)), documentVersion: 'synthetic', revision: 0, notes: [], updatedAt: null };
        else if (path.includes('/evidence/')) json = { results: [] };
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
        const wav=Buffer.alloc(48044); wav.write('RIFF');wav.writeUInt32LE(48036,4);wav.write('WAVEfmt ',8);wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(8000,24);wav.writeUInt32LE(16000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write('data',36);wav.writeUInt32LE(48000,40);
        return route.fulfill({contentType:'audio/wav',body:wav});
      }
      const file = resolve(build, '.' + decodeURIComponent(path)); assert(file.startsWith(build + sep));
      const asset = existsSync(file) && extname(file) ? file : resolve(build, 'index.html');
      return route.fulfill({ contentType: types[extname(asset)] || 'application/octet-stream', body: readFileSync(asset) });
    });
    const page = await context.newPage(); lastPage=page; page.setDefaultTimeout(15000); page.on('pageerror', e => results.errors.push(e.message)); page.on('console', message => { if(message.type()==='error' && !message.text().startsWith('Failed to load resource: net::ERR_FAILED')) results.errors.push(message.text()); });
    await page.clock.setFixedTime(new Date('2026-12-15T12:00:00Z'));
    await page.goto(origin + `/studio/week/${week.moduleId}/${encodeURIComponent(week.id)}`);
    await page.locator('#studio-home-week-title').waitFor();
    await page.bringToFront();
    await page.waitForFunction(() => document.querySelector('[aria-label="Page time"]')?.textContent.includes('Running'));

    const guide=()=>page.getByRole('region',{name:'Current screen guidance'});
    const show=async(label)=>{const control=guide().getByRole('button',{name:'Show Me: '+label,exact:true});await control.waitFor();const before=results.interceptedWrites.filter(r=>/\/(?:complete|book|issue|submit|sign|upload)\//.test(r.path)).length;
      await control.click();
      assert.equal(results.interceptedWrites.filter(r=>/\/(?:complete|book|issue|submit|sign|upload)\//.test(r.path)).length,before);
      await page.waitForFunction(()=>{const target=document.querySelector('.studio-ai-target'); if(!target)return false;const box=target.getBoundingClientRect();const hit=document.elementFromPoint(box.left+box.width/2, Math.min(innerHeight-1,box.top+box.height/2));return box.top>=0 && box.top<innerHeight && (box.height>innerHeight || box.bottom<=innerHeight) && (hit===target || target.contains(hit));},{},{timeout:4000}).catch(async error=>{results.highlightDebug=await page.locator('[data-studio-guide]').evaluateAll(nodes=>nodes.map(n=>({target:n.getAttribute('data-studio-guide'),highlight:n.classList.contains('studio-ai-target'),rect:JSON.stringify(n.getBoundingClientRect())})));throw error;});};
    const shot=async(name)=>{await page.screenshot({path:resolve(output,kind+'-'+name+'.png')});results.navigation.push({kind,screen:name,guide:await guide().innerText()});};
    await page.getByRole('button',{name:'Ask Studio AI'}).click();
    await page.getByRole('textbox',{name:'Message Studio AI'}).fill('How do I submit my assignment?');
    await page.getByRole('button',{name:'Send message'}).click();
    await guide().getByRole('button',{name:'Show Me: Monthly Submission'}).waitFor();
    await shot('01-week-guide'); await show('Monthly Submission');
    await page.locator('[data-studio-guide="monthly-submission"]').click();
    await guide().getByRole('button',{name:'Show Me: Open assignment'}).waitFor();
    await shot('02-assignment-brief'); await show('Open assignment');
    await page.locator('[data-studio-guide="assignment-open"]').click();
    await guide().getByRole('button',{name:'Show Me: Next',exact:true}).waitFor();
    await shot('03-instructions'); await show('Next');
    assert.equal(topicSelected,false);
    await page.locator('[data-studio-guide="assignment-begin"]').click();
    await guide().getByRole('button',{name:'Show Me: Your answer',exact:true}).waitFor();
    await show('Your answer'); await shot('04-answer-highlight');
    await page.locator('[data-studio-guide="assignment-answer"]').fill(Array(6).fill(paragraph).join('\n'));
    // Every progression is a real learner click; the server test double supplies canonical verdicts.
    for (const [index,label] of ['Evidence & cross-referencing','KSBs & hours claimed','Full-month reflection','Impact & employer benefit','Action plan & EPA','Coaching & presentation','Quality checks'].entries()) {
      await guide().getByRole('button',{name:'Show Me: Next',exact:true}).waitFor(); await show('Next');
      await page.locator('[data-studio-guide="assignment-next"]').click();
      await page.waitForFunction(label=>document.querySelector('[aria-label="Current screen guidance"]')?.textContent.includes(label),label);
      if([0,1,5].includes(index)) await shot('step-'+(index+2));
      // Closing / reopening the chat must preserve the live guidance session.
      if(index===1){await page.getByRole('button',{name:'Ask Studio AI'}).click();await page.getByRole('button',{name:'Close Studio AI',exact:true}).click();assert(await guide().isVisible());}
    }
    await guide().getByRole('button',{name:'Show Me: Run quality checks',exact:true}).waitFor();
    await show('Run quality checks'); await page.locator('[data-studio-guide="assignment-check"]').click();
    await guide().getByRole('button',{name:'Show Me: Submit assignment',exact:true}).waitFor();
    await show('Submit assignment'); await shot('08-final-checks'); assert.equal(completed,false);
    await page.locator('[data-studio-guide="assignment-submit"]').click();
    await page.waitForFunction(()=>document.querySelector('[aria-label="Current screen guidance"]')?.textContent.includes('Submitted topic'));
    assert.equal(completed,true); await shot('09-submitted');
    assert.equal(results.aiRequests,0);
    // Independent reused workflows, always through real controls and synthetic services.
    const startGuide=async(text)=>{if(!await page.getByRole('textbox',{name:'Message Studio AI'}).isVisible())await page.getByRole('button',{name:'Ask Studio AI'}).click();await page.getByRole('textbox',{name:'Message Studio AI'}).fill(text);await page.getByRole('button',{name:'Send message'}).click();};
    const weekUrl=origin+`/studio/week/${week.moduleId}/${encodeURIComponent(week.id)}`;
    await page.goto(weekUrl);await page.locator('#studio-home-week-title').waitFor();await startGuide('How do I book MCM?');
    await show('Book MCM');await page.locator('[data-studio-guide="book-mcm"]').click();
    await guide().getByText(/Coaching & Reviews.*Meeting booking/).waitFor();
    await page.locator('[data-studio-guide="booking-time"]').selectOption('09:00');
    await show('Book session');await shot('10-mcm-confirmation');
    assert.equal(meeting.status,'not-scheduled');await page.locator('[data-studio-guide="booking-submit"]').click();
    await guide().getByText(/Booking updated.*complete/).waitFor();await shot('11-mcm-saved');
    await startGuide('How do I get my weekly certificate?');
    await show('Request Certificate');await page.locator('[data-studio-guide="certificate-request"]').click();
    await guide().getByText('Review the certificate eligibility or request error shown on the page.',{exact:true}).waitFor();await shot('12-certificate-blocked');
    await page.goto(weekUrl+'?activity=reading-two');await startGuide('How do I use the Reading Room?');
    await show('Finish reading');await shot('13-reading');
    await startGuide('How do I use Tutor Conversation?');
    const listening=page.locator('[data-studio-guide="reading-listen"]');if(await listening.isVisible()){await show('Listen as you read');await listening.click();}
    await show('Tutor conversation');await page.locator('[data-studio-guide="reading-conversation"]').click();
    await page.locator('[data-studio-guide="reading-play"]').waitFor();await show('Play recording');await shot('14-tutor-conversation');
    await page.locator('[data-studio-guide="reading-play"]').click();
    await guide().getByRole('button',{name:'Show Me: Finish listening',exact:true}).waitFor();await show('Finish listening');
    await page.locator('[data-studio-guide="conversation-finish"]').click();await show('Confirm');await shot('14b-listening-confirmation');
    await page.locator('[data-studio-guide="activity-confirm"]').click();await guide().getByText(/Conversation completed.*complete/).waitFor();await shot('14c-listening-complete');
    await startGuide('How do I finish the Reading Room?');await show('Finish reading');await page.locator('[data-studio-guide="reading-finish"]').click();
    await show('Confirm');await page.locator('[data-studio-guide="activity-confirm"]').click();await guide().getByText(/Reading completed.*complete/).waitFor();await shot('14d-reading-complete');
    await page.goto(weekUrl+'?activity=QUIZ');await startGuide('How do I complete my quiz?');
    await show('Start Quiz');await page.locator('[data-studio-guide="quiz-start"]').click();
    await page.getByText('Synthetic option A',{exact:true}).click();await show('Finish Quiz');await page.locator('[data-studio-guide="quiz-finish"]').click();
    await show('Add reflection');await shot('15-quiz-confirmation');
    await page.locator('[data-studio-guide="reflection-choice-finish"]').click();
    await guide().getByText(/Quiz results.*complete/).waitFor();await shot('16-quiz-result');
    await page.goto(weekUrl);await startGuide('How do I sign Monthly Logs?');
    await guide().getByRole('link',{name:'Open Monthly Logs',exact:true}).click();
    await show('View report');await page.locator('[data-studio-guide="log-month"]').first().click();
    await show('Sign as learner');await page.locator('[data-studio-guide="log-sign"]').click();
    await show('Your signature');await shot('17-monthly-log-signature');
    assert.equal(logMonth.student_signature,null);
    // A synthetic learner draws their own test mark; Show Me only highlighted the canvas.
    const canvas=page.locator('canvas[data-studio-guide="log-signature"]');const rect=await canvas.boundingBox();
    await page.mouse.move(rect.x+30,rect.y+60);await page.mouse.down();await page.mouse.move(rect.x+150,rect.y+80,{steps:12});await page.mouse.up();
    await show('Signature declaration');await page.locator('[data-studio-guide="log-confirm"]').check();
    await show('Confirm and save signature');await page.locator('[data-studio-guide="log-save-signature"]').click();
    await guide().getByText(/Learner signature saved.*complete/).waitFor();await shot('18-monthly-log-saved');
    await page.goto(weekUrl);await startGuide('How do I sign my Progress Review?');
    await guide().getByRole('link',{name:'Open Progress Reviews',exact:true}).click();
    await show('View review');await page.locator('[data-studio-guide="review-open"]').first().click();
    if(await guide().getByRole('button',{name:'Show Me: Go to signature',exact:true}).isVisible()){await show('Go to signature');await page.locator('[data-studio-guide="review-signatures"]').first().click();}
    await show('Your signature');await shot('19-progress-review-signature');
    const reviewCanvas=page.locator('canvas[data-studio-guide="review-signature-input"]');const box=await reviewCanvas.boundingBox();
    await page.mouse.move(box.x+25,box.y+55);await page.mouse.down();await page.mouse.move(box.x+145,box.y+75,{steps:12});await page.mouse.up();
    await show('Sign');assert.equal(review.signatures.participant.signed,false);await page.locator('[data-studio-guide="review-sign"]').click();
    await guide().getByText(/Your signature is saved.*complete/).waitFor();await shot('20-progress-review-saved');
    certificateEligible=true;await page.goto(weekUrl);await startGuide('How do I get my weekly certificate?');
    // Guidance reveals the existing lazy certificate section without issuing it.
    await page.getByRole('button',{name:'Request Certificate',exact:true}).scrollIntoViewIfNeeded();
    await show('Request Certificate');assert.equal(certificateIssued,false);await page.locator('[data-studio-guide="certificate-request"]').click();
    await show('View Certificate');assert.equal(certificateIssued,true);await shot('21-certificate-issued');await page.locator('[data-studio-guide="certificate-view"]').click();
    await show('Download Certificate');await shot('22-certificate-preview');
    assert.equal(results.aiRequests,0);
    await context.close();
 }
 assert.deepEqual(results.unknown,[]);assert.deepEqual(results.errors,[]);results.status='PASS';
} catch(error){results.status='FAIL';results.failure=error.message; if(lastPage && !lastPage.isClosed()){await lastPage.screenshot({path:resolve(output,'failure.png')});results.visibleFailure=await lastPage.locator('body').innerText();} throw error;}
finally {writeFileSync(resolve(output,'browser-results.json'),JSON.stringify(results,null,2));await browser.close();}
console.log(JSON.stringify({status:results.status,journeys:results.navigation.length,aiRequests:results.aiRequests}));
