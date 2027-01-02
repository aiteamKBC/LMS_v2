import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from '../home/weeklyResources';
import { pointTopicTitle, weeklyResourceRole } from './presentation';
import reviewed from './reviewedWeeklyResources.json';

const week: CanonicalWeek = { id:'M:1', moduleId:'M', weekId:'W', slotNumber:1, weekNumber:1, kind:'live-session', title:'Week', startDate:'', endDate:'', status:'current', progress:0, completedActivities:0, totalActivities:0, attendance:'unmarked', sessionState:'unscheduled', holidayNote:'', holidays:[] };
const activity = (id: string, extra = {}) => ({ id, title:id, type:'reading', isQuiz:false, status:'not-started' as const, expectedHours:null, actualHours:null, durationMinutes:null, quizDuration:null, quizTimeUnit:null, ksbCodes:[], contentAvailable:true, ...extra });
const selected = (activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek => ({ weekId:'M:1', activities, liveSession:null, summary:{ksbCount:0,achievedKsbCount:0,otjhHours:null,plannedOtjhHours:0,untimedActivities:0} });

describe('reviewed Studio presentation boundaries', () => {
  it('requires each exact module/week/component and its reviewed membership/source identity', () => {
    expect(new Set(reviewed.map(row => row.componentId)).size).toBe(reviewed.length);
    for (const row of reviewed) {
      const scoped = { ...week, moduleId:row.moduleId, weekId:row.weekId };
      const item = activity(row.componentId, { studio:{sourceMaterialId:row.sourceMaterialId,sourceSectionTitle:row.sourceSectionTitle} });
      const points = { weeks:{ [row.weekId]:{moduleId:row.moduleId,points:row.overviewGroupId ? [{id:row.overviewGroupId,title:'Live & Overview',componentIds:[row.componentId]}] : []} } };
      expect(weeklyResourceRole(scoped,item,points)).toBe(row.role);
      expect(weeklyResourceRole({...scoped,moduleId:'ANOTHER-COPY'},item,points)).toBeNull();
      expect(weeklyResourceRole({...scoped,weekId:'ANOTHER-WEEK'},item,points)).toBeNull();
      expect(weeklyResourceRole(scoped,{...item,id:'ANOTHER-COMPONENT'},points)).toBeNull();
      expect(weeklyResourceRole(scoped,{...item,sourceContentType:'point_narrated'},points)).toBeNull();
      if (row.overviewGroupId) expect(weeklyResourceRole(scoped,item,null)).toBeNull();
      if (row.sourceMaterialId) expect(weeklyResourceRole(scoped,activity(row.componentId),points)).toBeNull();
      expect(Object.values(partitionHomeResources(scoped,selected([{...item,pointNumber:1}]),points).resources).flat()).toEqual([]);
    }
  });

  it('never infers a weekly role from an MP3/video title or a narrated book section', () => {
    expect(weeklyResourceRole(week,activity('UNREVIEWED',{title:'Weekly Song.mp3',type:'video'}),null)).toBeNull();
    const row = reviewed.find(value => value.role==='podcast')!;
    expect(weeklyResourceRole({...week,moduleId:row.moduleId,weekId:row.weekId},activity(row.componentId,{sourceContentType:'point_narrated'}),null)).toBeNull();
  });

  it('uses only an unambiguous assigned Section Guide for the Point topic', () => {
    const plan={weeks:{W:{moduleId:'M',points:[{id:'P1',title:'Point 1',componentIds:['G','R']}]}}};
    const base=partitionHomeResources(week,selected([activity('G',{pointNumber:1,studio:{navigationOnly:true,guideTitle:'Week 11 | 01 - Decision-focused reviews'}}),activity('R')]),plan);
    expect(pointTopicTitle(base.groups[0])).toBe('Decision-focused reviews');
    const unrelated=partitionHomeResources(week,selected([activity('G',{pointNumber:1,studio:{navigationOnly:false,guideTitle:'Invented title'}})]),plan);
    expect(pointTopicTitle(unrelated.groups[0])).toBe('Point 1');
  });

  it('keeps every assigned ID once with Case Study and other containers separate from Points', () => {
    const activities=[activity('G'),activity('R'),activity('C'),activity('O'),activity('S',{sourceContentType:'song'})];
    const plan={weeks:{W:{moduleId:'M',points:[
      {id:'OV',title:'Live & Overview',componentIds:['G','S']},
      {id:'P',title:'Point 1',componentIds:['G','R']},
      {id:'CASE',title:"Week's Case Study",componentIds:['C']},
      {id:'OTHER',title:'Other Assigned Activities',componentIds:['O']},
    ]}}};
    const split=partitionHomeResources(week,selected(activities),plan);
    expect(split.groups.map(g=>g.point?.id)).toEqual(['P']);
    expect(split.caseStudies.map(g=>g.point?.id)).toEqual(['CASE']);
    expect(split.other.map(a=>a.id)).toEqual(['O']);
    const ids=[...Object.values(split.resources).flat(),...split.groups.flatMap(g=>g.activities),...split.caseStudies.flatMap(g=>g.activities),...split.other].map(a=>a.id);
    expect(ids.sort()).toEqual(activities.map(a=>a.id).sort());
  });

  it('shows explicitly authored weekly cases without inventing membership for generic quizzes', () => {
    const split=partitionHomeResources(week,selected([activity('CASE',{sourceContentType:'case_reading'}),
      activity('STUDY',{sourceContentType:'case_study'}),activity('QUIZ',{sourceContentType:'quiz',isQuiz:true})]),null);
    expect(split.caseStudies.flatMap(group=>group.activities.map(a=>a.id))).toEqual(['CASE','STUDY']);
    expect(split.groups).toEqual([]);
    expect(split.other.map(a=>a.id)).toEqual(['QUIZ']);
  });
});
