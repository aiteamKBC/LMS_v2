"""Internal proof of the canonical assignment projection for one AI request.

Never deserialize this from a payload or cache it between requests. SQL retrieval
still rechecks current saved ownership, visibility and source revisions on every
search; this avoids rebuilding progress/attendance merely to obtain the same IDs.
"""
from dataclasses import dataclass


class ResolvedContext(dict):
    """Serializable public projection; the proof is not a dictionary field."""
    def __init__(self, values, assignment_scope):
        super().__init__(values)
        self.assignment_scope = assignment_scope


@dataclass(frozen=True)
class ResolvedAssignment:
    owner: int
    learner_type: str
    enrolment: int
    module: str
    week: str
    components: frozenset

    def matches(self, owner, profile, context):
        return (self.owner == owner and self.learner_type == profile['learner_type']
            and self.enrolment == profile['enrolment_id']
            and self.module == context['moduleId'] and self.week == context.get('_physicalWeekId'))
