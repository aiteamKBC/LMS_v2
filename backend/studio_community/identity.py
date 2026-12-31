"""Live canonical authorization. No email/name matching, repair or cached grants."""
from dataclasses import dataclass
from collections import Counter
from learner_api.models import EnrolmentUser, LearnerProfile
from login.models import LoginAccount
from login.sessions import authenticate_request, session_unreadable
from .models import Community, Membership, Profile


class AccessError(Exception):
    def __init__(self, message='This community is not available to your account.', status=403):
        self.message, self.status = message, status


@dataclass(frozen=True)
class Identity:
    learner_id: int
    name: str
    programme_id: str
    cohort_id: str
    group_id: str
    programme: str
    cohort: str
    group: str

    @property
    def placement(self):
        return dict(programme_id=self.programme_id, cohort_id=self.cohort_id, group_id=self.group_id)


def learner(learner_id):
    if not LoginAccount.objects.filter(subject_type='learner', subject_id=learner_id, role='learner', is_active=True).exists():
        raise AccessError()
    if not EnrolmentUser.all_learners.filter(pk=learner_id).exists():
        raise AccessError()
    rows = list(LearnerProfile.objects.filter(enrolment_id=learner_id, lifecycle_status='active').only(
        'id', 'enrolment_id', 'full_name', 'programme_id', 'cohort_id', 'group_id')[:2])
    if len(rows) != 1:
        raise AccessError('Your active learner placement needs to be confirmed.', 409)
    row = rows[0]
    from learner_api.canonical_learning import query
    placement = query('''SELECT p.name, c.cohort_name, g.group_name
        FROM curriculum.programmes p
        JOIN curriculum.cohorts c ON c.programme_id=p.programme_id
        JOIN curriculum.groups g ON g.programme_id=p.programme_id AND g.cohort_id=c.cohort_id
        WHERE p.programme_id=%s AND c.cohort_id=%s AND g.group_id=%s''',
        [row.programme_id, row.cohort_id, row.group_id])
    if len(placement) != 1:
        raise AccessError('No valid group assignment is available. Please contact your college team.', 409)
    names = placement[0]
    return Identity(learner_id, row.full_name or 'Learner', row.programme_id, row.cohort_id, row.group_id,
                    names['name'], names['cohort_name'], names['group_name'])



def authenticate(request):
    account = authenticate_request(request)
    if account is None:
        raise AccessError('Sign-in is temporarily unavailable.' if session_unreadable(request) else 'Please sign in.', 503 if session_unreadable(request) else 401)
    if account.subject_type != 'learner' or account.role != 'learner' or not account.is_active:
        raise AccessError('Community is available to signed-in learners only.')
    current = LoginAccount.objects.filter(pk=account.pk, subject_type='learner', subject_id=account.subject_id, role='learner', is_active=True).exists()
    if not current:
        raise AccessError()
    return learner(account.subject_id)


def community_for(person):
    return Community.objects.filter(**person.placement).first()


def member(person, community):
    if not community or person.placement != {key: getattr(community, key) for key in person.placement}:
        raise AccessError()
    profile = Profile.objects.filter(pk=person.learner_id, suspended=False).first()
    if not profile or not Membership.objects.filter(community=community, profile=profile, revoked=False).exists():
        raise AccessError('Join your assigned community to continue.')
    return profile


def roster(community):
    # Only joined profiles in this exact group are candidates. Recheck the live
    # canonical bridge for each; a persisted membership is not an access grant.
    memberships = list(Membership.objects.filter(community=community, revoked=False, profile__suspended=False).select_related('profile'))
    ids = [m.profile_id for m in memberships]
    # Four bounded set queries, not one identity query per member on every poll.
    profiles = list(LearnerProfile.objects.filter(enrolment_id__in=ids, lifecycle_status='active').values(
        'enrolment_id', 'programme_id', 'cohort_id', 'group_id'))
    counts = Counter(p['enrolment_id'] for p in profiles)
    placed = {p['enrolment_id'] for p in profiles if counts[p['enrolment_id']] == 1
              and (p['programme_id'], p['cohort_id'], p['group_id']) == (community.programme_id, community.cohort_id, community.group_id)}
    accounts = set(LoginAccount.objects.filter(subject_type='learner', role='learner', is_active=True, subject_id__in=placed).values_list('subject_id', flat=True))
    sources = set(EnrolmentUser.all_learners.filter(pk__in=placed).values_list('pk', flat=True))
    return [m.profile for m in memberships if m.profile_id in placed & accounts & sources]
