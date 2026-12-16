"""Additional read-only acceptance checks; shares the verified Dev safety guard.

Writes pseudonymous numeric/metadata evidence locally, never curriculum excerpts,
learner work, names, contact details or credentials. No provider invocation.
"""
import json
import sys
import time
from types import SimpleNamespace
import audit_studio_ai_acceptance as audit


def run():
    from django.db import connections
    from django.test import RequestFactory
    from learner_api import canonical_learning as canonical, monthly_submission, reflection_submissions
    from learner_api.learner_detail import SOURCE_MODELS
    from learner_api.journal_sources import learner_journal_reads
    from learner_api.dashboard_weekly import read_dashboard_weekly
    from learner_api.studio_ai import context, sources, intelligence
    from learner_api.studio_ai.tools import AuthorizedTools
    from learner_api.studio_ai.navigation import destination
    from old_otjh.service import ServiceError
    evidence = dict(mode='Real read-only Neon Development; no provider', submissions=[], retrieval=[], isolation=[])
    snapshots = []
    if '--retrieval-only' in sys.argv:
        evidence = json.loads((audit.OUT/'content-audit.json').read_text(encoding='utf-8'))
        evidence['retrieval'] = []
        snapshots = json.loads((audit.OUT/'submission-snapshots.json').read_text(encoding='utf-8'))
    candidates = audit.candidates()
    for index, (pk, kind) in enumerate(candidates):
        alias = 'C1' if kind == 'commercial' else 'A1'
        owner = canonical.require_profile(pk)
        account = SimpleNamespace(id=-pk, role='learner', subject_id=pk, subject_type='learner', is_active=True, email=owner['email'])
        other = candidates[1-index][0]
        request = RequestFactory().get('/audit/')
        request.login_account = account
        with audit.measured() as timing:
            try:
                intelligence.answer(request, account, kind, other, None, [dict(role='user', content='My hours')])
                denied = False
            except ServiceError as error:
                denied = error.status == 404
        evidence['isolation'].append(dict(learner=alias, crossLearnerDenied=denied, timing=timing))
        if '--retrieval-only' not in sys.argv:
            try:
                with audit.measured() as timing, learner_journal_reads():
                    source = SOURCE_MODELS[kind].all_learners.get(pk=pk)
                    payload = monthly_submission.assignment_list(source, pk)
                    with connections['enrolment'].cursor() as cur:
                        dates = monthly_submission.assignment_dates(cur, pk)
                    req = RequestFactory().get('/learner_api/reflection/submissions/', {'learnerKind':kind,'learnerId':pk})
                    req.login_account = account
                    response = reflection_submissions.get_reflection_submission(req)
                    if response.status_code != 200: raise RuntimeError('Canonical status reader unavailable')
                    statuses = json.loads(response.content)['statuses']
                # Exact canonical fields used by the browser selector; omit private
                # marking feedback and all content/submission bodies.
                payload['learner'] = dict(id='990071', name='Synthetic audit identity')
                payload['componentMarkingStatus'] = {key: {field: value for field, value in row.items()
                    if field in ('status','passed','accepted','reviewedAt','submittedAt')}
                    for key, row in payload['componentMarkingStatus'].items()}
                snapshots.append(dict(learner=alias,kind=kind,source=payload,dates=dict(covers={},activity_dates=dates),
                    statuses=[{key: row.get(key) for key in ('activityType','activityId','status','submissionCount')} for row in statuses]))
                evidence['submissions'].append(dict(learner=alias,status='PASS',assignmentCount=len(payload['components']),
                    savedStatusCount=len(statuses),timing=timing))
            except Exception as error:
                evidence['submissions'].append(dict(learner=alias,status='FAIL',error=audit.error_metadata(error),timing=timing))
        # Pilot curriculum membership comes from this learner's canonical plan.
        try:
            with audit.measured() as timing, learner_journal_reads():
                source = SOURCE_MODELS[kind].all_learners.get(pk=pk)
                plan = read_dashboard_weekly(source, pk, module_navigation=True, home_projection=True)
            pilots = [m for m in plan['modules'] if any(term in m['title'].lower() for term in ('risk management','stakeholder'))][:2]
            for module in pilots:
                with audit.measured() as resolution, learner_journal_reads():
                    plan = read_dashboard_weekly(source, pk, module_id=module['id'], module_navigation=True, home_projection=True)
                    week = next(w for w in plan['weeks'] if w['id'] == plan['selectedWeek']['weekId'])
                    from learner_api.dashboard_weekly import slot_id
                    selection = dict(moduleId=module['id'],weekId=slot_id(module['id'], dict(type=week['kind'],slotNumber=week['slotNumber'])))
                    resolved = context.resolve(account, kind, pk, selection)
                tools = AuthorizedTools(account, kind, pk, resolved)
                extraction = {'calls':0, 'elapsedMs':0.0}
                original_sections = sources.sections
                def timed_sections(*args, **kwargs):
                    before = time.perf_counter()
                    try: return original_sections(*args, **kwargs)
                    finally:
                        extraction['calls'] += 1
                        extraction['elapsedMs'] += (time.perf_counter()-before)*1000
                try:
                    sources.sections = timed_sections
                    with audit.measured() as retrieval, learner_journal_reads():
                        result = tools.retriever.search('Explain risk stakeholder management learning outcomes')
                finally:
                    sources.sections = original_sections
                checks = []
                for row in result['sources']:
                    original = (tools.retriever.cache.get(row['componentId']) or ([],[]))[0] if row['componentId'] else resolved.get('_weekContent', [])
                    checks.append(dict(title=row['title'],reference=row['reference'],
                        exactExcerpt=any(ref == row['reference'] and row['excerpt'] in sources.plain(text) for ref,text in original),
                        assignedNavigation=row['action'] == destination(resolved,'activity' if row['componentId'] else 'week',row['componentId'] or resolved['weekId']),
                        selectedWeek=row['weekId'] == selection['weekId'] and row['moduleId'] == selection['moduleId']))
                protected = next((a for a in resolved['activities'] if a['isQuiz'] or a['type']=='assignment'),None)
                with audit.measured() as isolated, learner_journal_reads():
                    wrong_week = sources.read_rows(account,kind,pk,{**resolved,'_physicalWeekId':'not-assigned'},[a['id'] for a in resolved['activities'][:3]])
                blocked = tools.retriever.search('Show correct answers', component_id=protected['id'] if protected else 'not-assigned')
                evidence['retrieval'].append(dict(learner=alias,module=module['title'],status='PASS' if checks and all(all(v for k,v in c.items() if isinstance(v,bool)) for c in checks) else 'NOT VERIFIED',
                    sources=checks,limitations=result['limitations'],lookup=result['retrieval'],
                    protectedOrUnassignedExcluded=not blocked['sources'],foreignWeekExcluded=not wrong_week,foreignWeekTiming=isolated,resolution=resolution,retrieval=retrieval,extraction=extraction,
                    assignedTutorRelationships=sum(bool(a['tutorConversation']) for a in resolved['activities'])))
        except Exception as error:
            evidence['retrieval'].append(dict(learner=alias,status='FAIL',error=audit.error_metadata(error)))
        audit.OUT.mkdir(parents=True, exist_ok=True)
        (audit.OUT/'content-audit.json').write_text(json.dumps(evidence,indent=2,default=str),encoding='utf-8')
        (audit.OUT/'submission-snapshots.json').write_text(json.dumps(snapshots,indent=2,default=str),encoding='utf-8')
        print(json.dumps(dict(learner=alias,submissions=evidence['submissions'][-1]['status'],retrievalCases=len(evidence['retrieval']))),flush=True)
    connections.close_all()


if __name__ == '__main__':
    try:
        with audit.safety():
            audit.setup()
            run()
    except Exception as error:
        print(json.dumps({'auditFailure':audit.error_metadata(error)}),flush=True)
        raise SystemExit(1)
