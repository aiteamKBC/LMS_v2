"""Read-only presentations of canonical learner services. No model or KPI engine.

Only request-local state is retained. Dates, identities and destinations are code
owned; learner/coach text is never put into a provider prompt.
"""
import json
import math
import re
from contextlib import ExitStack
from datetime import timedelta
from functools import cached_property
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from django.core.exceptions import ObjectDoesNotExist
from django.db import connections
from django.utils import timezone
from old_otjh.service import ServiceError
from learner_api import canonical_learning as canonical
from .context import authorize, resolve
from .navigation import destination
from .recommendations import recommend
from .content_question import is_content_question

# Package the frontend's code-owned contract with the backend runtime as well.
REGISTRY = json.loads(Path(__file__).with_name('intelligence_intents.json').read_text(encoding='utf-8'))


def intents(text):
    text = text.lower().strip()
    if is_content_question(text):
        return []
    # Definitions and interface instructions remain in the existing routes.
    if re.search(r'^(?:please )?(?:what (?:is|are|does) (?:an? |the )?(?:otjh?|ksbs?|kpi)|define |explain (?:an? |the )?(?:otjh?|ksb|kpi))', text) and not re.search(r'\b(my|mine|achieved|completed)\b', text):
        return []
    if re.search(r'\b(?:how (?:do|can|to)|where (?:is|are|can|do)|what is (?:a|the) monthly)\b', text) and not re.search(r'\b(?:many|much|eligible|status|remaining|missing|achieved)\b', text):
        return []
    found = [row['id'] for row in REGISTRY if re.search(row['pattern'], text, re.I)]
    # A mere mention in an educational question is not learner intelligence.
    if not re.search(r'\b(?:my|me|i|have|am|current|this|last|next|status|eligible|achieved|completed|incomplete|remaining|outstanding|assigned|upcoming|target|targets|progress|variance|hours|how many|how much|recommend|monthly|\d{4})\b', text):
        return []
    if 'monthly' in found:
        found = [v for v in found if v != 'metrics']
    if 'module' in found:
        found = [v for v in found if v != 'week']
    if 'meetings' in found:
        found = [v for v in found if v != 'week']
    if 'certificate' in found:
        found = [v for v in found if v != 'week']
    if 'submission' in found:
        found = [v for v in found if v != 'week']
    if 'actions' in found:
        found = [v for v in found if v != 'week']
    return found


def question(messages):
    text = messages[-1]['content']
    found = intents(text)
    if not found and re.fullmatch(r'(?:and |what about )?(?:last month|this month|next month|\d{4}-\d{2})[?.! ]*', text, re.I):
        previous = next((m['content'] for m in reversed(messages[:-1]) if m['role'] == 'user' and intents(m['content'])), '')
        previous = re.sub(r'\b(?:\d{4}-\d{2}|(?:last|this|next) month)\b', '', previous, flags=re.I)
        text = previous + ' ' + text
        found = intents(text)
    return text, found


def value(number, suffix=''):
    if number is None or isinstance(number, bool):
        return 'unavailable'
    if isinstance(number, (float, int)):
        return f'{number:g}{suffix}'
    return str(number)[:80] + suffix


def label(raw):
    return str(raw or 'unavailable').replace('_', ' ').replace('-', ' ')[:240]


def numeric(raw):
    """Presentation preserves missing values; never derives a new KPI."""
    return raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) else None


def progress_block(title, completed, total, percent, **extra):
    return dict(kind='progress', title=title, completed=numeric(completed), total=numeric(total), percent=numeric(percent), **extra)


def metric_block(title, rows, **extra):
    return dict(kind='metrics', title=title, items=[dict(label=name, value=numeric(raw), unit=unit) for name, raw, unit in rows], **extra)


class Reader:
    def __init__(self, request, account, kind, pk, selection, text):
        authorize(account, kind, pk)
        self.account, self.kind, self.pk = account, kind, pk
        self.selection, self.text = selection, text
        self.owner = canonical.require_profile(pk)
        if self.owner['learner_type'] != kind:
            raise ServiceError('Learner not found.', 'not_found', 404)
        self.request = SimpleNamespace(method='GET', GET=request.GET.copy(), login_account=account,
            headers=request.headers, META=request.META, COOKIES=request.COOKIES)
        self.actions, self.destinations, self.controls = [], [], []
        self.blocks = []
        self.now = timezone.now()

    def go(self, destination_id):
        if destination_id not in self.destinations:
            self.destinations.append(destination_id)

    @cached_property
    def source(self):
        from learner_api.learner_detail import SOURCE_MODELS
        from learner_api.training_plan_dashboard import TRAINING_PLAN_SOURCE_FIELDS
        try:
            return SOURCE_MODELS[self.kind].all_learners.only(*TRAINING_PLAN_SOURCE_FIELDS).get(pk=self.pk)
        except ObjectDoesNotExist:
            raise ServiceError('Learner not found.', 'not_found', 404)

    @cached_property
    def profile(self):
        from learner_api.identity import learner_profile_for_source
        from learner_api.training_plan_dashboard import TRAINING_PLAN_PROFILE_FIELDS
        profile = learner_profile_for_source(self.source, self.pk, heal=False,
            fields=TRAINING_PLAN_PROFILE_FIELDS, related=('programme_record', 'cohort_record', 'group_record'))
        if profile is None or profile.pk != self.owner['id'] or profile.enrolment_id != self.pk:
            raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
        return profile

    @cached_property
    def month(self):
        from learner_api.dashboard_monthly import validate_month, shift_month
        from learner_api.training_plan_dashboard import UK
        current = self.now.astimezone(UK).strftime('%Y-%m')
        explicit = re.findall(r'\b\d{4}-\d{2}\b', self.text)
        if explicit:
            return validate_month(explicit[-1])
        # Named months need a year; do not silently answer for the current month.
        if re.search(r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b', self.text, re.I):
            raise ServiceError('Please specify the reporting month as YYYY-MM.', 'month_required', 400)
        return shift_month(current, -1 if 'last month' in self.text.lower() else 1 if 'next month' in self.text.lower() else 0)

    @cached_property
    def totals(self):
        return canonical.metrics(self.pk, owner=self.owner)

    @cached_property
    def week_context(self):
        if not self.selection:
            raise ServiceError('Choose an assigned week to check its activities or certificate.', 'week_required', 400)
        return resolve(self.account, self.kind, self.pk, self.selection)

    def metrics(self):
        self.go('learning-record')
        data = self.totals
        programme, hours = data.get('programme') or {}, data.get('otjh') or {}
        noun = 'OTJ' if self.kind == 'apprenticeship' else 'learning'
        self.blocks.extend([
            progress_block('Programme progress', programme.get('completed'), programme.get('total'), programme.get('percent')),
            metric_block(f'{noun.capitalize()} hours', [('Accepted actual', hours.get('completed_actual', hours.get('actual')), 'hours'),
                ('Planned programme', hours.get('planned'), 'hours')], note='Accepted hours exclude hours still awaiting review. Ask about monthly hours for the submitted and pending breakdown.'),
        ])
        lines = [f"Your programme activity progress is {value(programme.get('completed'))} of {value(programme.get('total'))} ({value(programme.get('percent'), '%')}).",
            f"Recorded actual {noun} hours (accepted): {value(hours.get('completed_actual', hours.get('actual')))}. Planned programme hours: {value(hours.get('planned'))}."]
        if re.search(r'\b(target|variance|kpi|behind|ahead|on track)\b', self.text, re.I):
            from coach_api.caseload.application.metrics import apply_otjh_to_date_metrics
            from learner_api.training_plan_dashboard import UK
            kpi = apply_otjh_to_date_metrics(dict(otjhCompleted=hours.get('actual'), otjhPlanned=hours.get('planned'),
                otjhProgrammeStartDate=self.owner.get('learner_start_date'), plannedEndDate=self.owner.get('learner_end_date')),
                today=self.now.astimezone(UK).date())
            lines.append(f"Target to date: {value(kpi.get('otjhTargetAsOfToday'))} hours. Progress against that target: {value(kpi.get('otjhProgressAsOfToday'), '%')}. Variance: {value(kpi.get('otjhDeltaHours'))} hours. Status: {label(kpi.get('otjhRagStatus'))}.")
            self.blocks.append(metric_block('Progress against target', [('Target to date', kpi.get('otjhTargetAsOfToday'), 'hours'),
                ('Against target', kpi.get('otjhProgressAsOfToday'), '%'), ('Variance', kpi.get('otjhDeltaHours'), 'hours')],
                note=f"Status: {label(kpi.get('otjhRagStatus'))}."))
        lines.append('Accepted hours exclude hours still awaiting review. Ask about monthly hours for the submitted and pending breakdown.')
        return '\n'.join(lines)

    def ksb(self):
        self.go('learning-record')
        data = self.totals.get('ksb') or {}
        self.blocks.append(progress_block('Accepted KSB evidence', data.get('completed'), data.get('total'), data.get('percent'),
            unit='evidence items', note='Recorded evidence, not a separate assessment of competence.'))
        lines = [f"Your accepted KSB evidence progress is {value(data.get('completed'))} of {value(data.get('total'))} ({value(data.get('percent'), '%')}). This measures recorded evidence, not a separate assessment of competence."]
        for code in (data.get('codes') or [])[:8]:
            lines.append(f"{str(code.get('code', 'KSB'))[:80]}: {value(code.get('completed'))}/{value(code.get('total'))} ({value(code.get('percent'), '%')}).")
        if len(lines) > 1:
            self.blocks.append(dict(kind='markdown', text='\n'.join('- ' + line for line in lines[1:])))
        if len(data.get('codes') or []) > 8:
            lines.append('Open Learning Record for the remaining KSB evidence.')
            self.blocks.append(dict(kind='markdown', text=lines[-1]))
        return '\n'.join(lines)

    def monthly(self):
        from learner_api.monthly_logs import scope, summary_data
        learner, _ = scope(self.request, self.pk)
        data = summary_data(learner, include_open=True, include_future=True, ensure_month=self.month)
        month = next((row for row in data.get('months', []) if row['month'] == self.month), None)
        self.go('monthly-logs')
        if month is None:
            return f'No Monthly Log data is available for {self.month}. No hours or target have been inferred.'
        noun = 'OTJ' if self.kind == 'apprenticeship' else 'learning'
        self.blocks.append(metric_block(f'{self.month} · {noun} hours', [
            ('Training Plan target', month.get('training_plan_target'), 'hours'), ('Planned activities', month.get('planned_hours'), 'hours'),
            ('Recorded actual', month.get('total_actual_hours'), 'hours'), ('Accepted', month.get('actual_hours'), 'hours'),
            ('Not accepted', month.get('not_accepted_hours'), 'hours'), ('Submitted for review', month.get('submitted_hours'), 'hours'),
            ('Awaiting verification', month.get('verification_hours'), 'hours')], note='Review states are separate from accepted hours.'))
        self.blocks.append(dict(kind='items', title='Monthly Log', variant='status', items=[dict(id=self.month, title=self.month,
            status=label(month.get('status')), detail=f"Month state: {label(month.get('month_status'))}. Learner signature: {'recorded' if month.get('student_signature') else 'not recorded'}; coach signature: {'recorded' if month.get('coach_signature') else 'not recorded'}.")],
            note='Open Monthly Logs to review its existing requirements; nothing has been signed or submitted.'))
        return (f"For {self.month}, your {noun} target is {value(month.get('training_plan_target'))} hours; planned activity hours: {value(month.get('planned_hours'))}.\n"
            f"Recorded actual hours: {value(month.get('total_actual_hours'))}; accepted: {value(month.get('actual_hours'))}; not accepted: {value(month.get('not_accepted_hours'))}.\n"
            f"Submitted for review: {value(month.get('submitted_hours'))}; awaiting verification: {value(month.get('verification_hours'))}. These review states are separate from accepted hours.\n"
            f"Monthly Log: {label(month.get('status'))}; month state: {label(month.get('month_status'))}. "
            f"Learner signature: {'recorded' if month.get('student_signature') else 'not recorded'}; coach signature: {'recorded' if month.get('coach_signature') else 'not recorded'}. "
            'Open Monthly Logs to review its existing requirements; nothing has been signed or submitted.')

    def coach(self):
        from learner_api.coach_assignment import learner_profile_coach
        data = learner_profile_coach(self.source, self.profile)
        self.go('calendar')
        return f"Your assigned coach is {str(data['coach_name'])[:180]}." if data.get('coach_name') else 'Your assigned coach name is unavailable. No coach has been inferred from other activities.'

    def meetings(self):
        from learner_api.training_plan_dashboard import plan_reviews, _active, _upcoming_review, UK
        wanted = ('progress-review',) if re.search(r'progress review', self.text, re.I) and not re.search(r'mcm|coaching', self.text, re.I) else ('mcr', 'progress-review')
        upcoming = bool(re.search(r'upcoming|next', self.text, re.I))
        data = plan_reviews(self.source, self.profile, wanted, header_only=True, **({} if upcoming else {'month': self.month}))
        self.go('calendar')
        if upcoming:
            start = self.now.astimezone(UK)
            dated = [(row, _upcoming_review(row, start, start + timedelta(days=3660))) for row in data if _active(row.get('status'))]
            data = [row for row, moment in sorted((v for v in dated if v[1]), key=lambda v: v[1][0])]
        if not data:
            return 'No upcoming coaching meeting or Progress Review was found.' if upcoming else f'No coaching meeting or Progress Review was found for {self.month}.'
        lines = ['Upcoming coaching and reviews:' if upcoming else f'Coaching and reviews for {self.month}:']
        items = []
        for row in data[:5]:
            date = row.get('scheduledDate') or row.get('targetDate') or row.get('date') or 'date unavailable'
            # Retained reviews can carry a date while still not scheduled.
            # Show the canonical status; a date alone is not booking proof.
            when = 'Recorded date' if row.get('scheduledDate') else 'Target'
            lines.append(f"{str(row.get('title') or 'Meeting')[:180]}: {label(row.get('status'))}. {when}: {str(date)[:40]} {str(row.get('scheduledTime') or '')[:12]} (UK time).")
            items.append(dict(id=str(row.get('eventKey') or row.get('id') or f'result-{len(items)}'), title=str(row.get('title') or 'Meeting')[:180],
                status=label(row.get('status')), detail=f"{when}: {str(date)[:40]} {str(row.get('scheduledTime') or '')[:12]} (UK time)."))
        lines.append('Open Calendar and select the meeting to see its current details or booking options. No booking has been made.')
        self.blocks.append(dict(kind='items', title=lines[0].rstrip(':'), variant='meeting', items=items, note=lines[-1]))
        return '\n'.join(lines)

    def module(self):
        from learner_api.dashboard_training import read_module_request
        if not self.selection:
            return 'Choose an assigned module to check its Training Plan progress.'
        # Imported modules can be displayed under their original course
        # identity. Reuse exact provenance and canonical membership gates;
        # never guess a course from its title or fetch the whole timeline.
        from learner_api.learning_plan import install_canonical_training_plan_module_ids
        from learner_api.subject_origins import read_imported_courses
        assigned = install_canonical_training_plan_module_ids(self.source, self.owner)
        mid = self.selection['moduleId']
        if not any(row.get('moduleId') == mid for row in assigned):
            raise ServiceError('Module not found on this learner training plan.', 'not_found', 404)
        with connections['enrolment'].cursor() as cursor:
            original = read_imported_courses(cursor, [{'id': mid}]).get('current:' + mid)
        response = read_module_request(self.request, self.kind, self.pk, original or 'current:' + mid)
        # Provenance alone never confers historical-course ownership. A learner
        # without that owned source course can still have a current assignment.
        if original and response.status_code == 404:
            response = read_module_request(self.request, self.kind, self.pk, 'current:' + mid)
        if response.status_code != 200:
            raise ServiceError('Your assigned module progress is unavailable. Please retry.', 'module_unavailable', response.status_code)
        data = json.loads(response.content)
        if data.get('moduleId') != mid:
            raise ServiceError('The assigned module identity needs review.', 'identity_review_required', 409)
        self.go('learning-record')
        self.blocks.extend([progress_block(str(data.get('title') or 'Selected module')[:180], data.get('done'), data.get('activityCount'), data.get('progress')),
            metric_block('Module learning hours', [('Accepted actual', data.get('actual'), 'hours')], note='Existing Training Plan module totals.')])
        return (f"{str(data.get('title') or 'Selected module')[:180]}: {value(data.get('done'))} of {value(data.get('activityCount'))} activities complete ({value(data.get('progress'), '%')}). "
                f"Accepted actual hours: {value(data.get('actual'))}. These are the existing Training Plan module totals.")

    def week(self):
        context = self.week_context
        rows = context['activities']
        next_question = bool(re.search(r'\b(next|recommend)\b', self.text, re.I))
        completed = bool(re.search(r'\bcompleted\b', self.text, re.I))
        incomplete = bool(re.search(r'incomplete|remaining|unfinished|outstanding', self.text, re.I))
        wanted = [row for row in rows if (row['status'] == 'completed') == completed] if completed != incomplete else rows
        if next_question:
            recommended, reason = recommend(context)
            wanted = [recommended] if recommended else []
        lines = [f"{context['weekTitle']} — {'suggested next activity' if next_question else 'completed activities' if completed and not incomplete else 'activity status'}:"]
        progress = context.get('_weekProgress') or {}
        self.blocks.append(progress_block(context['weekTitle'], progress.get('completedActivities'), progress.get('totalActivities'), progress.get('progress')))
        lines.insert(0, f"Selected week progress: {value(progress.get('completedActivities'))}/{value(progress.get('totalActivities'))} activities ({value(progress.get('progress'), '%')}).")
        if not wanted:
            empty = reason if next_question else 'No matching activities are currently available. This does not independently establish certificate eligibility.'
            self.blocks.append(dict(kind='markdown', text=empty))
            return '\n'.join(lines) + ' ' + empty
        for row in wanted[:8]:
            lines.append(f"{row['title']}: {label(row['status'])}{'' if row['available'] else ' (content unavailable)' }.")
        if len(wanted) > 8:
            lines.append('Showing the first eight. Open the week for all activity statuses.')
        action = next((action for row in wanted if row['available']
                       if (action := destination(context, 'activity', row['id']))), None)
        if action:
            self.actions.append(action)
        if next_question:
            lines.append(reason)
        self.blocks.append(dict(kind='items', title='Suggested next activity' if next_question else 'Activity status', variant='status',
            items=[dict(id=row['id'], title=row['title'], status=label(row['status']), detail='' if row['available'] else 'Content unavailable') for row in wanted[:8]],
            note=lines[-1] if next_question else 'Showing the first eight. Open the week for all activity statuses.' if len(wanted) > 8 else ''))
        return '\n'.join(lines)

    def certificate(self):
        from learner_api import certificates
        context = self.week_context
        if not context.get('_physicalWeekId'):
            return 'No authored learning week is available for a weekly certificate.'
        ref = f"week:{context['moduleId']}:{context['_physicalWeekId']}"
        with connections['enrolment'].cursor() as cursor:
            owner_id = certificates._canonical_certificate_owner(cursor, self.kind, self.pk)
            template = certificates._template_dict(certificates._published_template(cursor))
            if not template:
                return 'No published weekly certificate template is available. Eligibility has not been inferred.'
            issued = certificates._issued_certificate(cursor, self.kind, owner_id, module_ref=ref)
        data = certificates._module_eligibility(self.kind, self.pk, ref, template)
        self.controls.append('weekly-certificate')
        self.go('learning-record')
        self.blocks.append(dict(kind='certificate', title=context['weekTitle'], status='Eligible' if data.get('eligible') is True else 'Not yet eligible',
            completed=numeric(data.get('trackableDone')), total=numeric(data.get('trackableTotal')), percent=numeric(data.get('progressPercent')),
            missing=[str(v)[:240] for v in data.get('missing', [])], issued=bool(issued)))
        return (f"{context['weekTitle']}: {'eligible' if data.get('eligible') is True else 'not yet eligible'} for the weekly certificate. "
            f"Required Point activities: {value(data.get('trackableDone'))}/{value(data.get('trackableTotal'))}; progress: {value(data.get('progressPercent'), '%')}.\n"
            + ('Outstanding: ' + '; '.join(str(v)[:240] for v in data.get('missing', [])) + '.\n' if data.get('missing') else '')
            + ('A certificate is already issued for this week.' if issued else 'No certificate has been issued by this assistant. Use the existing certificate control when you are ready.'))

    def submission(self):
        # Exact submission decisions live in the existing frontend grouping
        # selector; its authorized read-only APIs are invoked by the client.
        self.go('assignments')
        return 'Open Monthly Submission to inspect your current assignment and its saved submission status.'

    def outstanding_actions(self):
        self.go('reminders')
        return 'Open Reminders to review outstanding actions from the existing learner dashboard.'


def answer(request, account, kind, pk, selection, messages):
    text, topics = question(messages)
    if not topics:
        return None
    started, queries, db_seconds = perf_counter(), 0, 0.0
    def measure(execute, sql, params, many, context):
        nonlocal queries, db_seconds
        before = perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            queries += 1
            db_seconds += perf_counter() - before
    with ExitStack() as stack:
        from learner_api.journal_sources import learner_journal_reads
        # Match the existing learner-workspace metrics/monthly endpoints. The
        # retained coach projection has different sources; do not mix totals.
        stack.enter_context(learner_journal_reads())
        for connection in connections.all():
            stack.enter_context(connection.execute_wrapper(measure))
        reader = Reader(request, account, kind, pk, selection, text)
        if len(topics) > 4:
            paragraphs = ['Please choose up to four areas to check together, such as hours, KSB evidence, monthly logs or coaching.']
        else:
            paragraphs = []
            for topic in topics:
                before = len(reader.blocks)
                paragraph = getattr(reader, 'outstanding_actions' if topic == 'actions' else topic)()
                paragraphs.append(paragraph)
                if len(reader.blocks) == before:
                    reader.blocks.append(dict(kind='markdown', text=paragraph))
    elapsed = round((perf_counter() - started) * 1000, 3)
    return [dict(type='delta', text='\n\n'.join(paragraphs)),
        dict(type='done', actions=reader.actions[:4], sources=[], privateFacts=True,
            destinations=reader.destinations, controls=reader.controls,
            blocks=reader.blocks,
            metrics=dict(providerRequests=0, inputTokens=0, outputTokens=0, databaseQueries=queries,
                databaseMs=round(db_seconds * 1000, 3), retrievalMs=elapsed, completionMs=elapsed,
                firstTextMs=elapsed))]
