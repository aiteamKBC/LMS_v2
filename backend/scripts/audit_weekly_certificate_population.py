"""Audit all exposed learner-weeks through actual canonical completion code.

Uses the pinned read-only Development bootstrap. Python's profiler observes
the real reader's completion_for_week return values for every week in its rail;
it does not replace completion, attendance, queries, ownership or eligibility.
Every selected payload is compared with the observed projection, and every
newly eligible candidate is verified through the actual certificate GET.
Only IDs and verdicts are saved, outside the repository, with resumable results.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_weekly_certificate_readonly as readonly


def audit(connections, args):
    from django.test import RequestFactory
    from learner_api import certificates, weekly_certificate
    from learner_api.module_hours import planned_hours
    from learner_api.activity_requirements import has_required_hours
    from learner_api.weekly_presentation import STAKEHOLDER_MODULES
    from learner_api.risk_studio import RISK_MODULES
    from curriculum_api.web_week_points import read_configurations
    from coach_api import weekly_learning

    def query(statement, params=()):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.fetchall()

    configs = read_configurations({row[0] for row in query(
        'SELECT week_id FROM curriculum.web_week_points WHERE module_id=ANY(%s)',
        [sorted(STAKEHOLDER_MODULES | RISK_MODULES)])})
    def alias(title):
        title = title.strip().lower().replace('\u2019', "'")
        return title == 'live & week overview' or title.startswith("week's case study:")
    configs = {wid: config for wid, config in configs.items()
               if any(alias(point['title']) for point in config['points'])}
    assignments = query('''SELECT DISTINCT l.id,l.enrolment_id,l.learner_type,
        pm.curriculum_module_id,pw.curriculum_week_id
        FROM "Learner".learners l
        JOIN "Learner".learner_training_plan_modules pm ON pm.learner_id=l.id
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        WHERE pw.curriculum_week_id=ANY(%s)
        ORDER BY l.id,pm.curriculum_module_id,pw.curriculum_week_id''', [sorted(configs)])
    groups = defaultdict(list)
    for owner, enrolment, kind, mid, wid in assignments:
        assert configs[wid]['moduleId'] == mid
        groups[(owner, enrolment, kind, mid)].append(wid)
    # The canonical plan can place an existing component in a different week.
    # Read metadata for owned IDs, not the component's original authored week.
    metadata = {cid: {'type': kind, 'expectedHours': planned_hours(hours)}
        for cid, kind, hours in query('''SELECT c.id,c.type,c.expected_otjh
            FROM curriculum.components c WHERE c.id IN (
                SELECT pc.curriculum_component_id FROM "Learner".learner_training_plan_components pc
                JOIN "Learner".learner_training_plan_weeks pw ON pw.id=pc.plan_week_id
                JOIN "Learner".learner_training_plan_modules pm ON pm.id=pw.plan_module_id
                WHERE pm.learner_id=ANY(%s))''', [sorted({row[0] for row in assignments})])}
    output = Path(tempfile.gettempdir()) / f'lms_weekly_certificate_population_{args.shard}.json'
    result = json.loads(output.read_text()) if args.resume and output.exists() else {
        'branch': 'br-raspy-sky-abvs8lq9', 'readOnly': True,
        'populationLearners': len({row[0] for row in assignments}),
        'populationWeeks': len(configs), 'populationLearnerWeeks': len(assignments),
        'populationLearnerModules': len(groups), 'groups': {}, 'errors': {}}
    if args.resume:
        # Allow bounded worker-count changes without repeating completed reads.
        # Only reuse this explicitly requested audit's attested same-population
        # checkpoints; each result retains its individual observation timestamp.
        for peer in output.parent.glob('lms_weekly_certificate_population_*.json'):
            prior = json.loads(peer.read_text())
            assert all(prior[key] == result[key] for key in (
                'branch','readOnly','populationLearners','populationWeeks',
                'populationLearnerWeeks','populationLearnerModules'))
            result['groups'].update(prior['groups'])
        result['errors'] = {key:value for key,value in result['errors'].items() if key not in result['groups']}
    print(json.dumps({key: value for key, value in result.items() if key not in ('groups', 'errors')}) , flush=True)
    original_reader = weekly_certificate.read_dashboard_weekly
    old_titles = {'live & overview', "week's case study", 'weekly case study', 'other assigned activities'}

    def evaluate(rows, config):
        selected = {'activities': rows, 'summary': {}}
        current = weekly_certificate.point_progress(selected, config)
        previous_members = {str(cid) for point in config['points']
            if point['title'].strip().lower().replace('\u2019', "'") not in old_titles
            for cid in point['componentIds']}
        previous = {row['id']: row for row in rows
            if row['id'] in previous_members and has_required_hours(row['expectedHours'])}
        blockers = [cid for cid, row in previous.items() if row['status'] != 'completed']
        current_eligible = bool(current['trackableTotal']) and current['trackableDone'] == current['trackableTotal']
        return {'beforeDone': len(previous) - len(blockers), 'beforeTotal': len(previous),
            'afterDone': current['trackableDone'], 'afterTotal': current['trackableTotal'],
            'afterEligible': current_eligible, 'confirmedAffected': bool(blockers) and current_eligible,
            'previousBlockers': sorted(blockers)}

    def inspect_group(key, week_ids):
        owner, enrolment, kind, mid = key
        observed, payloads = {}, []
        def profile(frame, event, value):
            if event == 'return' and frame.f_code.co_name == 'completion_for_week' and frame.f_code.co_filename == weekly_learning.__file__:
                component, week = frame.f_locals['component'], frame.f_locals['week']
                if week['moduleId'] == mid and week['weekId'] in configs:
                    assert isinstance(value, tuple) and len(value) == 2
                    observed[(week['weekId'], str(component['id']))] = value[1]
        def capture(*positional, **keywords):
            prior = sys.getprofile()
            sys.setprofile(profile)
            try:
                payload = original_reader(*positional, **keywords)
            finally:
                sys.setprofile(prior)
            payloads.append(payload)
            return payload
        def get(wid):
            request = RequestFactory().get('/learner_api/certificates/status/')
            request.login_account = SimpleNamespace(role='learner', subject_id=enrolment)
            response = certificates.learner_module_certificate_status(request, kind=kind,
                pk=enrolment, module_ref=f'week:{mid}:{wid}')
            data = json.loads(response.content)
            if response.status_code != 200 or not data.get('eligibility'):
                raise RuntimeError(f'Certificate GET HTTP {response.status_code}')
            return data
        with patch.object(weekly_certificate, 'read_dashboard_weekly', side_effect=capture):
            first = get(week_ids[0])
            payload = payloads[-1]
            navigation = {row['weekId']: row for row in payload['weeks']}
            actual_rows = payload['selectedWeek']['activities']
            traced_rows = [dict(id=cid, status=status, **metadata[cid])
                for (wid, cid), status in observed.items() if wid == week_ids[0]]
            assert sorted((r['id'],r['status'],r['expectedHours']) for r in actual_rows) == sorted(
                (r['id'],r['status'],r['expectedHours']) for r in traced_rows)
            checked = []
            for wid in week_ids:
                if wid not in navigation:
                    raise RuntimeError(f'Assigned week absent from actual navigation: {wid}')
                rows = [dict(id=cid,status=status,**metadata[cid])
                        for (week,cid),status in observed.items() if week == wid]
                verdict = evaluate(rows, configs[wid])
                if wid == week_ids[0] or verdict['confirmedAffected']:
                    endpoint = first if wid == week_ids[0] else get(wid)
                    eligibility = endpoint['eligibility']
                    assert (eligibility['trackableDone'], eligibility['trackableTotal'], eligibility['eligible']) == (
                        verdict['afterDone'], verdict['afterTotal'], verdict['afterEligible'])
                    verdict.update(endpointStatus=200, existingCertificate=bool(endpoint.get('certificate')))
                    # Re-evaluate the actual selected payload, not just its rail.
                    assert evaluate(payloads[-1]['selectedWeek']['activities'],configs[wid]) == {
                        k:v for k,v in verdict.items() if k not in ('endpointStatus','existingCertificate')}
                checked.append({'weekId':wid, **verdict})
            return {'learnerId':owner, 'enrolmentId':enrolment, 'kind':kind, 'moduleId':mid,
                'checkedAt':datetime.now(timezone.utc).isoformat(), 'weeks':checked}

    chosen = [(key,weeks) for index,(key,weeks) in enumerate(sorted(groups.items())) if index % args.shards == args.shard]
    if args.limit:
        chosen = chosen[:args.limit]
    for index,(key,weeks) in enumerate(chosen,1):
        label = f'{key[0]}:{key[3]}'
        if label in result['groups']:
            continue
        for attempt in range(3):
            try:
                item = inspect_group(key, weeks)
                result['groups'][label] = item
                result['errors'].pop(label, None)
                print(f'Checked {index}/{len(chosen)}: learner {key[0]}, {len(weeks)} weeks, affected {sum(row["confirmedAffected"] for row in item["weeks"])}', flush=True)
                break
            except Exception as error:
                connections.close_all()
                result['errors'][label] = {'type':type(error).__name__,'message':str(error).splitlines()[0]}
                print(f'Retry {attempt+1}/3: learner {key[0]}: {type(error).__name__}: {result["errors"][label]["message"]}', flush=True)
        output.write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps({'output':str(output),'completedGroups':len(result['groups']),'errors':result['errors']}), flush=True)
    return not result['errors']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shard', type=int, default=0)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    assert 0 <= args.shard < args.shards
    raise SystemExit(not readonly.main(lambda connections: audit(connections, args)))
