"""Who may see each conversation, decided from live LMS records.

``Directory`` remembers what it has looked up so one request can check many
conversations with a fixed number of queries. Create one per request, and a new
one inside a send transaction: it must never outlive the check it was made for.
"""
from dataclasses import dataclass

from django.conf import settings
from django.db import connections, router
from django.db.models.functions import Lower, Trim

from learner_api.models import EnrolmentUser, LearnerProfile, StaffUser
from login.identity import accesses_for_staff
from login.models import LoginAccount
from login.sessions import authenticate_request, session_unreadable

from .models import Thread

LEARNER, COACH = 'learner', 'coach'


class AccessError(Exception):
    def __init__(self, message='This conversation is not available.', status=403):
        super().__init__(message)
        self.message, self.status = message, status


@dataclass(frozen=True)
class Person:
    account_id: int
    subject_id: int
    kind: str
    name: str
    group_id: str = ''
    cohort_id: str = ''
    # A learner's assigned coach, or the coach's own address.
    coach_email: str = ''


def _clean(value):
    return str(value or '').strip()


def open_to(account):
    """Whether the chat is open to this sign-in yet. See MESSAGING_TESTERS."""
    return '*' in settings.MESSAGING_TESTERS or _clean(account.email).lower() in settings.MESSAGING_TESTERS


def _open_accounts(**filters):
    """Active accounts the chat is open to. During a trial nobody else is found by any lookup."""
    accounts = LoginAccount.objects.filter(is_active=True, **filters)
    if '*' in settings.MESSAGING_TESTERS:
        return accounts
    return accounts.annotate(email_key=Lower(Trim('email'))).filter(email_key__in=settings.MESSAGING_TESTERS)


class Directory:
    def __init__(self):
        self._learners, self._coaches, self._groups, self._names = {}, {}, {}, {}

    def learners(self, ids):
        """Active learners by enrolment id. An ambiguous or inactive record is left out."""
        ids = {value for value in ids if value is not None}
        missing = ids - self._learners.keys()
        if missing:
            profiles = {}
            for row in LearnerProfile.objects.filter(enrolment_id__in=missing, lifecycle_status='active').values(
                    'enrolment_id', 'full_name', 'group_id', 'cohort_id', 'coach_email'):
                profiles.setdefault(row['enrolment_id'], []).append(row)
            sources = set(EnrolmentUser.all_learners.filter(pk__in=missing).values_list('pk', flat=True))
            accounts = dict(_open_accounts(
                subject_type='learner', role='learner', subject_id__in=missing,
            ).values_list('subject_id', 'pk'))
            for value in missing:
                rows = profiles.get(value, [])
                self._learners[value] = Person(
                    accounts[value], value, LEARNER, _clean(rows[0]['full_name'])[:200] or 'Learner',
                    group_id=_clean(rows[0]['group_id']), cohort_id=_clean(rows[0]['cohort_id']),
                    coach_email=_clean(rows[0]['coach_email']).lower(),
                ) if len(rows) == 1 and value in sources and value in accounts else None
        return {value: self._learners[value] for value in ids if self._learners[value]}

    def learner(self, value):
        person = self.learners([value]).get(value)
        if person is None:
            raise AccessError()
        return person

    def coaches(self, emails):
        """Coaches by email. Two matching staff accounts give no coach, not a guess."""
        emails = {value for value in emails if value}
        missing = emails - self._coaches.keys()
        if missing:
            staff = [row for row in StaffUser.objects.annotate(email_key=Lower(Trim('email')))
                     .filter(email_key__in=missing).only('pk', 'email', 'access', 'access_extra')
                     if COACH in accesses_for_staff(row)]
            accounts = {row['subject_id']: row for row in _open_accounts(
                subject_type='staff', subject_id__in=[row.pk for row in staff],
            ).values('pk', 'subject_id', 'display_name')} if staff else {}
            found = {}
            for row in staff:
                if row.pk in accounts:
                    found.setdefault(row.email_key, []).append(Person(
                        accounts[row.pk]['pk'], row.pk, COACH,
                        _clean(accounts[row.pk]['display_name'])[:200] or 'Coach', coach_email=row.email_key))
            for value in missing:
                matches = found.get(value, [])
                self._coaches[value] = matches[0] if len(matches) == 1 else None
        return {value: self._coaches[value] for value in emails if self._coaches[value]}

    def coach_for(self, learner):
        coach = self.coaches([learner.coach_email]).get(learner.coach_email)
        if coach is None:
            raise AccessError('Your coach assignment needs to be confirmed.', 409)
        return coach

    def groups(self, ids):
        """Members of each group: its active learners and their assigned coaches.

        Matching is by group id only. Names repeat across cohorts, and a learner
        whose move has no confirmed new group deliberately stays where they were.
        """
        ids = {value for value in ids if value}
        missing = ids - self._groups.keys()
        if missing:
            candidates = LearnerProfile.objects.filter(lifecycle_status='active').annotate(
                group_key=Trim('group_id')).filter(group_key__in=missing).values_list('enrolment_id', flat=True)
            people = [person for person in self.learners(list(candidates)).values() if person.group_id in missing]
            coaches = self.coaches({person.coach_email for person in people})
            members = {value: {} for value in missing}
            for person in people:
                members[person.group_id][person.account_id] = person
                if person.coach_email in coaches:
                    coach = coaches[person.coach_email]
                    members[person.group_id][coach.account_id] = coach
            self._groups.update({value: list(found.values()) for value, found in members.items()})
        return {value: self._groups[value] for value in ids}

    def group_names(self, ids):
        """The group's own name. A learner's group label can change before their group does."""
        ids = {value for value in ids if value}
        missing = ids - self._names.keys()
        if missing:
            with connections[router.db_for_read(LearnerProfile)].cursor() as cursor:
                cursor.execute('SELECT group_id, group_name FROM curriculum.groups WHERE group_id = ANY(%s)',
                               [sorted(missing)])
                found = dict(cursor.fetchall())
            self._names.update({value: _clean(found.get(value))[:200] or 'Group chat' for value in missing})
        return {value: self._names[value] for value in ids}

    def assigned(self, coach):
        """Learners this coach is currently responsible for."""
        ids = LearnerProfile.objects.filter(lifecycle_status='active').annotate(
            coach_key=Lower(Trim('coach_email'))).filter(coach_key=coach.coach_email).values_list('enrolment_id', flat=True)
        current = self.coaches([coach.coach_email]).get(coach.coach_email)
        if current is None or current.account_id != coach.account_id:
            return []
        return [person for person in self.learners(list(ids)).values() if person.coach_email == coach.coach_email]

    def group_ids(self, person):
        if person.kind == LEARNER:
            return {person.group_id} - {''}
        return {learner.group_id for learner in self.assigned(person)} - {''}

    def peers(self, person):
        """The people a learner or coach can start a private conversation with."""
        if person.kind == COACH:
            people = self.assigned(person)
        else:
            people = [member for member in self.groups([person.group_id]).get(person.group_id, [])
                      if member.kind == LEARNER and member.subject_id != person.subject_id]
        return sorted(people, key=lambda member: (member.name.casefold(), member.subject_id))

    def participants(self, thread, viewer):
        """Everyone in the conversation, or AccessError when the viewer is not one of them."""
        if thread.kind == Thread.GROUP:
            members = self.groups([thread.group_id]).get(thread.group_id, [])
        elif thread.kind == Thread.PEER:
            members = [self.learner(thread.learner_a), self.learner(thread.learner_b)]
            if not thread.group_id or any(person.group_id != thread.group_id for person in members):
                raise AccessError()
        elif thread.kind == Thread.COACH:
            learner = self.learner(thread.learner_a)
            coach = self.coach_for(learner)
            if coach.subject_id != thread.coach_id:
                raise AccessError()
            members = [learner, coach]
        else:
            raise AccessError()
        if viewer.account_id not in {person.account_id for person in members}:
            raise AccessError()
        return members

    def preload(self, threads):
        """Fetch what ``participants`` needs for all of these conversations at once."""
        learners = self.learners({value for thread in threads for value in (thread.learner_a, thread.learner_b)})
        self.coaches({learners[thread.learner_a].coach_email for thread in threads
                      if thread.kind == Thread.COACH and thread.learner_a in learners})
        groups = {thread.group_id for thread in threads if thread.kind == Thread.GROUP}
        self.groups(groups)
        self.group_names(groups)


def signed_in(request):
    account = authenticate_request(request)
    if account is None and session_unreadable(request):
        raise AccessError('Sign-in is temporarily unavailable.', 503)
    if account is None or not account.is_active:
        raise AccessError('Please sign in.', 401)
    return account


def authenticate(request, directory):
    """The signed-in learner or coach. Identity comes only from the login session."""
    account = signed_in(request)
    if not open_to(account):
        raise AccessError('Messaging is not enabled yet.', 503)
    if account.subject_type == 'learner' and account.role == 'learner':
        person = directory.learner(account.subject_id)
        if person.account_id == account.pk:
            return person
    elif account.subject_type == 'staff':
        staff = StaffUser.objects.filter(pk=account.subject_id).only('pk', 'email', 'access', 'access_extra').first()
        if staff and COACH in accesses_for_staff(staff) and _clean(staff.email):
            return Person(account.pk, staff.pk, COACH, _clean(account.display_name)[:200] or 'Coach',
                          coach_email=_clean(staff.email).lower())
    raise AccessError()


def is_reviewer(account):
    """Named staff only. Being an administrator is not enough to read reports."""
    return account.subject_type == 'staff' and _clean(account.email).lower() in settings.MESSAGING_REPORT_REVIEWERS


def authenticate_reviewer(request, directory):
    account = signed_in(request)
    if not is_reviewer(account):
        raise AccessError('You are not a reviewer of reported messages.')
    return account
