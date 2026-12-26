"""One Case File request: the coach-owned learner profile, its enrolment source, attendance
and canonical identity read once, and the internal learner reads it delegates to.
"""

import json
from coach_api.auth import authenticated_coach_email
from coach_api.selectors.otjh import SOURCE_WINDOW_FIELDS
from coach_api.withdrawn_visibility import is_withdrawn_programme_status
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import copy
from threading import Lock

from django.db import close_old_connections, connections
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse, QueryDict
from django.urls import resolve
from learner_api import canonical_learning
from learner_api.models import EnrolmentUser, LearnerProfile
from learner_api.projection_performance import measure_projection


# Programme, cohort and group names are model properties resolved from these
# placement ids (learner_api.models._learner_placement_names), not columns, so
# a projection loads the ids. Reading .programme/.cohort/.group_name/.group is
# unchanged.
PROFILE_FIELDS = ('id', 'enrolment_id', 'learner_type', 'full_name', 'email', 'aptem_id',
                  'programme_id', 'programme_status', 'group_id')
PROFILE_SOURCE_FIELDS = ('id', 'aptem_id', 'learner_type', 'username', 'email', 'programme_id',
                         'programme_status', 'group_id', 'employer', 'learner_start_date', 'learner_end_date')


class CaseFileContext:
    def __init__(self, request, learner_id, *, profile_only=False):
        self.request = request
        self.coach = authenticated_coach_email(request)
        self.learner_id = learner_id
        self.profile_only = profile_only
        fields = PROFILE_FIELDS if profile_only else (
            *PROFILE_FIELDS, 'cohort_id', 'lifecycle_status',
            'coach_name', 'coach_email', 'start_date', 'end_date', 'gateway_review_date')
        self.profile = (LearnerProfile.objects
                        .annotate(coach_email_key=Lower(Trim('coach_email')))
                        .filter(id=learner_id, coach_email_key=self.coach)
                        .only(*fields).first())
        if self.profile and is_withdrawn_programme_status(self.profile.programme_status):
            self.profile = None
        if self.profile is not None:
            self.profile.coach_rag = None
        self.responses = {}
        self._source_loaded = False
        self._source = None
        self._attendance_contract = None
        self._attendance_contract_loaded = False
        self._attendance_register = None
        self._attendance_register_loaded = False
        self._attendance_lock = Lock()
        self._canonical_owner = None
        self._canonical_owner_loaded = False
        self._canonical_owner_lock = Lock()
        self.stage_measurements = []
        self._stage_lock = Lock()

    @property
    def source(self):
        if not self._source_loaded:
            if self.profile and self.profile.enrolment_id:
                fields = set(PROFILE_SOURCE_FIELDS) if self.profile_only else {'id', 'aptem_id', 'learner_type', 'username', 'email', 'programme_id',
                                      'programme_status', 'cohort_id', 'group_id', 'employer', 'coach_name', 'coach_email',
                                      'start_date', 'learner_start_date', 'learner_end_date', 'end_date',
                                      'apprenticeship_end_date', 'practical_period_end_date'}
                narrow_learning = '/learning-plan' in self.request.path and not self.request.GET.get('resource')
                if not self.profile_only and not narrow_learning and self.request.path.rstrip('/').split('/')[-1] in {'weekly-learning', 'learning-plan', 'assignments'}:
                    from learner_api.training_plan_dashboard import TRAINING_PLAN_SOURCE_FIELDS
                    fields.update(TRAINING_PLAN_SOURCE_FIELDS)
                if not self.profile_only and self.request.path.rstrip('/').split('/')[-1] == 'weekly-learning':
                    fields = {'id', 'aptem_id', 'learner_type', 'username', 'email', 'programme_id', 'cohort_id', 'group_id'}
                if not self.profile_only and self.request.path.rstrip('/').split('/')[-1] == 'overview':
                    fields = {'id', 'aptem_id', 'learner_type', 'email', 'username', *SOURCE_WINDOW_FIELDS}
                query = EnrolmentUser.all_learners.filter(pk=self.profile.enrolment_id).only(*sorted(fields))
                self._source = query.first()
                if self._source is not None:
                    self._source._case_file_profile = self.profile
                    self.profile.coach_rag = None
            self._source_loaded = True
        return self._source

    @property
    def kind(self):
        raw = getattr(self.source, 'learner_type', None) or self.profile.learner_type
        return 'commercial' if str(raw or '').strip().casefold() == 'commercial' else 'apprenticeship'

    def attendance_contract(self):
        """Canonical attendance once per Case-file request, through the bulk reader."""
        if not self._attendance_contract_loaded:
            with self._attendance_lock:
                if not self._attendance_contract_loaded:
                    if self.source is not None:
                        from coach_api.attendance_group import group_contracts
                        self.profile._caseload_source = self.source
                        self._attendance_contract = group_contracts([self.profile]).get(str(self.profile.id))
                    self._attendance_contract_loaded = True
        return self._attendance_contract

    def attendance_register(self):
        """Persisted normalized live-session rows for module completion reuse."""
        if not self._attendance_register_loaded:
            with self._attendance_lock:
                if not self._attendance_register_loaded:
                    if self.source is not None:
                        from coach_api.bulk_register import learner_rows
                        self._attendance_register = learner_rows(
                            self.source, learner_profile_id=self.profile.id,
                        )
                    else:
                        self._attendance_register = []
                    self._attendance_register_loaded = True
        return self._attendance_register

    def canonical_owner(self):
        """Validated normalized identity once per Case-file request."""
        if not self._canonical_owner_loaded:
            with self._canonical_owner_lock:
                if not self._canonical_owner_loaded:
                    if self.profile is not None and self.profile.enrolment_id:
                        self._canonical_owner = canonical_learning.require_profile(
                            self.profile.enrolment_id,
                        )
                    self._canonical_owner_loaded = True
        return self._canonical_owner

    def read(self, path, params=None):
        key = (path, tuple(sorted((params or {}).items())))
        if key not in self.responses:
            delegated = copy(self.request)
            delegated.path = delegated.path_info = path
            delegated._case_file_context = self
            delegated.GET = QueryDict('', mutable=True)
            delegated.GET.update(params or {})
            # Preserve server-authenticated view-as scope for legacy guards.
            selection = self.request.GET.get('viewAsCoach')
            if selection:
                delegated.GET['viewAsCoach'] = selection
            match = resolve(path)
            self.responses[key] = match.func(delegated, *match.args, **match.kwargs)
        return self.responses[key]

    def learner_read(self, resource):
        profile = self.profile
        if not profile.enrolment_id:
            return JsonResponse({'detail': 'Learner enrolment is unavailable.'}, status=404)
        identity = f'{self.kind}/{profile.enrolment_id}'
        routes = {
            'detail': (f'/learner_api/learner-detail/{identity}/', {'content': 'summary'}),
            'metrics': (f'/learner_api/metrics/{identity}/', {'view': 'learner-overview'}),
            'breakdown': (f'/learner_api/metrics/{identity}/', {'view': 'coach-ksb-breakdown'}),
            'activity': (f'/learner_api/student-activity/{identity}/', {}),
            'covers': (f'/learner_api/subject-covers/{profile.enrolment_id}/', {'refs': self.request.GET.get('refs', '')}),
            'week': (f'/learner_api/overview-week/{identity}/', {}),
            'schedule': (f'/learner_api/training-plan-dashboard/{identity}/', {'section': 'overview'}),
            'contract': (f'/learner_api/training-plan-dashboard/{identity}/', {'section': 'contract'}),
            'hours': (f'/learner_api/monthly-logs/{profile.enrolment_id}/', {'perspective': 'learner'}),
            'statuses': ('/learner_api/reflection/submissions/', {'learnerKind': self.kind, 'learnerId': str(profile.enrolment_id)}),
            'submission': ('/learner_api/reflection/submissions/', {'learnerKind': self.kind, 'learnerId': str(profile.enrolment_id), 'activityType': 'assignment', 'activityId': self.request.GET.get('activityId', '')}),
            'marking': ('/coach_api/coach/marking-queue', {'learner': str(profile.enrolment_id), 'page_size': '100'}),
            'summary': (f'/learner_api/attendance/{identity}/', {}),
            'history': (f'/learner_api/attendance/{identity}/', {}),
        }
        return self.read(*routes[resource])

    def payload(self, resource):
        response = self.learner_read(resource)
        if response.status_code != 200:
            raise ValueError(f'Unable to load {resource}.')
        return json.loads(response.content)

    def parallel(self, readers):
        # Resolve shared source identity before workers start. Each worker owns
        # its Django connections; ContextVars retain journal/source selection.
        self.source

        def run(name, read):
            close_old_connections()
            try:
                with measure_projection('case-file-stage', kind='coach', learner_id=self.learner_id,
                                        section=name) as measurement:
                    with measurement.stage(name):
                        return read()
            finally:
                with self._stage_lock:
                    self.stage_measurements.append(measurement)
                connections.close_all()

        with ThreadPoolExecutor(max_workers=min(4, len(readers))) as pool:
            pending = {name: pool.submit(copy_context().run, run, name, read) for name, read in readers.items()}
            return {name: future.result() for name, future in pending.items()}
