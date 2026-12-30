"""Completed/total activity-plan counts for one learner, from the Overview facts."""
from learner_api.journal_sources import learner_journal_reads
from learner_api.dashboard_tabs import install_request_caches
from learner_api.review_activity_facts import dashboard_activity_facts


def plan_activity_counts(source, profile, *, as_of, include_record_counts=False):
    # Reuse Overview's assigned historical/native catalogue and identity rules.
    # Records without a catalogue card remain in the separate record count.
    install_request_caches(source)
    with learner_journal_reads():
        facts = dashboard_activity_facts(source, profile, as_of=as_of,
            **({'include_record_counts': True} if include_record_counts else {}))
    completed = total = 0
    for module in facts['modules']:
        done, planned = module['completed'], module['total']
        if (type(done) is not int or type(planned) is not int
                or not 0 <= done <= planned):
            raise ValueError('Inconsistent activity plan counts')
        completed += done
        total += planned
    result = {'completed': completed, 'total': total,
              'percent': round(completed / total * 100, 2) if total else None}
    if include_record_counts:
        result['completedRecords'] = facts['completedRecords']
    return result
